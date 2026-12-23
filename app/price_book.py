"""Bảng giá chung toàn công ty (TUẤN duyệt 14/11/2026, đợt 1 quy trình báo giá sửa chữa).

Một trang cho mọi giá:
- 3 tab hàng hóa (Máy in, Mực & hộp mực, Linh kiện & VPP) đọc thẳng products.sale_price, không nhập lại.
- Dịch vụ & phụ phí (PHI): một giá, ví dụ phí kiểm tra, phụ phí tận nơi. Từ 0099 (TUẤN duyệt 15/11): mỗi dòng là Dịch vụ
  hoặc Phụ phí (is_fee); dịch vụ có thể tính giá theo nhóm máy/model (by_model, repair_prices cấp 1, model ghi đè nhóm).
- Gói sửa chữa (GOI): giá trọn gói theo nhóm máy × dịch vụ × loại giá, model khác nhóm thì ghi đè. Từ 0137 (TUẤN duyệt
  23/12/2026) bỏ 3 cấp Nhẹ/TB/Nặng, còn 2 loại: 1 Tại cửa hàng (khách mang máy tới), 2 Tận nơi (gồm công thợ, nhận/trả
  máy, bảo hành tận nơi). Gõ giá cửa hàng thì app gợi ý giá tận nơi +50%/40%/30% theo mức giá (tan_noi), sửa được.
- Hiện tượng: khách tả lỗi → dịch vụ gói có thể cần (Báo giá nhanh).

Quy tắc: giá lưu chưa VAT; chỉ giám đốc sửa giá; mọi lần đổi ghi audit_log (Lịch sử đổi giá); giá vốn, lãi chỉ
giám đốc và kế toán thấy; tra giá theo thứ tự model ghi đè → giá nhóm của model → không có thì "Cần xác minh",
không bao giờ đoán. Phiếu đã lập giữ giá đã ghi trên phiếu (bảng này không sửa phiếu cũ).
"""
import csv
import io
import unicodedata
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from . import audit
from .config import DEFAULT_VAT_RATE
from .errors import BusinessError
from .models import (AuditLog, PriceService, Product, RepairGroup, RepairModel, RepairOption, RepairPrice,
                     RepairSymptom, StockBalance, User, Warehouse)
from .security import has_role
from .text import fold

TABS = {'may-in': 'Máy in', 'muc': 'Mực & hộp mực', 'linh-kien': 'Linh kiện & VPP',
        'dich-vu': 'Dịch vụ & phụ phí', 'goi': 'Gói sửa chữa', 'hien-tuong': 'Hiện tượng'}
PRODUCT_TABS = ('may-in', 'muc', 'linh-kien')
LEVELS = {1: 'Tại cửa hàng', 2: 'Tận nơi'}
LEVEL_NOTE = {1: 'Khách mang máy tới cửa hàng', 2: 'Gồm công thợ, nhận máy, trả máy, bảo hành tận nơi'}
VIEWERS = ('sales', 'dispatcher', 'reception', 'finance', 'warehouse', 'technician')
MAX_PRICE = 1_000_000_000
PRICE_ACTIONS = ('price_service.create', 'price_service.update', 'price_service.delete', 'repair_price.save', 'repair_model.create', 'repair_group.save',
                 'repair_model.update', 'repair_symptom.save', 'repair_symptom.delete', 'product.price')
INK_WORDS = ('muc', 'drum', 'trong', 'toner', 'ribbon', 'ruy bang', 'cartridge')
PRINTER_WORDS = ('may in', 'may photo', 'may scan', 'may da nang')


# ---------- quyền ----------

def can_view(user: User) -> bool:
    return bool(user and user.active and has_role(user, *VIEWERS))


def can_edit(user: User) -> bool:
    return bool(user and user.active and has_role(user, 'director'))


def can_cost(user: User) -> bool:
    """Giá vốn và % lãi: giám đốc và kế toán."""
    return bool(user and user.active and has_role(user, 'finance'))


def require_view(user):
    if not can_view(user):
        raise BusinessError('FORBIDDEN', 'Tài khoản không xem được bảng giá.', status=403)


def require_edit(user):
    if not can_edit(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được sửa bảng giá.', status=403)


# ---------- số ----------

def with_vat(price: int | None) -> int:
    return (int(price or 0) * (100 + DEFAULT_VAT_RATE) + 50) // 100


def tan_noi_pct(price: int) -> int:
    """Tỷ lệ cộng cho giá tận nơi theo giá tại cửa hàng (TUẤN chọn 23/12/2026): dưới 300.000 +50%, đến 1.000.000 +40%, trên +30%."""
    return 50 if price < 300_000 else 40 if price <= 1_000_000 else 30


def tan_noi(price: int | None, base: int | None = None) -> int | None:
    """Giá tận nơi gợi ý từ giá cửa hàng (chưa VAT), làm tròn 10.000. base: giá cửa hàng thường để lấy tỷ lệ (cho giá chính hãng)."""
    if not price:
        return None
    pct = tan_noi_pct(int(base or price))
    return (int(price) * (100 + pct) + 500_000) // 1_000_000 * 10_000


def level_label(level) -> str:
    """Tên loại giá; 3 chỉ còn ở phiếu kiểm tra cũ trước 0137."""
    try:
        return LEVELS.get(int(level)) or 'Cấp 3 (cũ)'
    except (TypeError, ValueError):
        return ''


def parse_money(raw, label: str, required=False) -> int | None:
    text = str(raw if raw is not None else '').strip()
    if not text:
        if required:
            raise BusinessError('BAD_PRICE', f'{label}: chưa nhập giá.')
        return None
    digits = text.replace('.', '').replace(',', '').replace(' ', '').replace('đ', '')
    if not digits.isdigit():
        raise BusinessError('BAD_PRICE', f'{label}: giá chỉ gồm số (ví dụ 450.000).')
    value = int(digits)
    if value > MAX_PRICE:
        raise BusinessError('BAD_PRICE', f'{label}: giá quá lớn.')
    return value


def parse_months(raw, label: str) -> int:
    text = str(raw if raw is not None else '').strip() or '0'
    if not text.isdigit() or int(text) > 60:
        raise BusinessError('BAD_WARRANTY', f'{label}: bảo hành nhập số tháng từ 0 đến 60.')
    return int(text)


def parse_hours(raw, label: str) -> Decimal:
    text = str(raw if raw is not None else '').strip().replace(',', '.') or '0'
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise BusinessError('BAD_HOURS', f'{label}: giờ chuẩn nhập số, ví dụ 1,5.')
    if value < 0 or value > 99:
        raise BusinessError('BAD_HOURS', f'{label}: giờ chuẩn từ 0 đến 99.')
    return value.quantize(Decimal('0.1'))


def _text(raw, limit: int) -> str:
    return ' '.join(str(raw or '').split())[:limit]


def _note(raw, limit: int = 2000) -> str:
    return str(raw or '').strip()[:limit]


# ---------- hàng hóa ----------

def product_tab(p: Product) -> str:
    group = fold(p.group_name)
    if p.track_serial or any(w in group for w in PRINTER_WORDS):
        return 'may-in'
    probe = group or fold(p.name)
    if any(w in probe for w in INK_WORDS):
        return 'muc'
    return 'linh-kien'


def _last_price_changes(session) -> dict:
    """Mã hàng → (lúc, user_id) lần đổi giá bán gần nhất (tạo mã, sửa ở Hàng hóa, hoặc nhập Excel ở Bảng giá)."""
    rows = session.execute(select(AuditLog.entity_id, AuditLog.at, AuditLog.user_id)
                           .where(AuditLog.entity == 'product', AuditLog.action.in_(('product.create', 'product.update', 'product.price')),
                                  (AuditLog.before.is_(None)) | (AuditLog.before['sale_price'] != AuditLog.after['sale_price']))
                           .order_by(AuditLog.entity_id, AuditLog.at.desc()).distinct(AuditLog.entity_id))
    return {code: (at, uid) for code, at, uid in rows}


def product_rows(session, tab: str, q: str = '', nhom: str = '', chip: str = '', with_cost: bool = False) -> dict:
    products = list(session.scalars(select(Product).where(Product.active.is_(True), Product.is_test.is_(False),
                                                          Product.code != 'MAY-CU-CARE').order_by(Product.code)))
    counts = {t: 0 for t in PRODUCT_TABS}
    for p in products:
        counts[product_tab(p)] += 1
    mine = [p for p in products if product_tab(p) == tab]
    stock, cost = {}, {}
    for code, qty, value, avg in session.execute(
            select(StockBalance.product_code, func.sum(StockBalance.qty), func.sum(StockBalance.value), func.max(StockBalance.avg_cost))
            .join(Warehouse, Warehouse.code == StockBalance.warehouse_code).where(Warehouse.kind == 'KHO')
            .group_by(StockBalance.product_code)):
        stock[code] = qty or Decimal(0)
        cost[code] = int(value / qty) if qty else int(avg or 0)
    changes = _last_price_changes(session)
    names = dict(session.execute(select(User.id, User.full_name)).all()) if changes else {}
    since = datetime.now(UTC) - timedelta(days=30)
    rows = []
    for p in mine:
        c = cost.get(p.code) if with_cost else None
        margin = round((p.sale_price - c) * 100 / p.sale_price) if c and p.sale_price else None
        at, uid = changes.get(p.code, (p.created_at, None))
        rows.append(dict(code=p.code, name=p.name, group=p.group_name, unit=p.unit, warranty=p.warranty_months,
                         price=p.sale_price, vat=with_vat(p.sale_price), stock=stock.get(p.code), cost=c, margin=margin,
                         below=bool(c and p.sale_price < c), changed_at=at, changed_by=names.get(uid, ''),
                         recent=bool(at and at >= since), search=fold(f'{p.code} {p.name} {p.group_name}')))
    groups = sorted({r['group'] for r in rows if r['group']})
    chips = dict(duoi_von=sum(1 for r in rows if r['below']), doi_gia=sum(1 for r in rows if r['recent']))
    needle = fold(q)
    shown = [r for r in rows if (not nhom or r['group'] == nhom) and all(w in r['search'] for w in needle.split())
             and (chip != 'duoi-von' or r['below']) and (chip != 'doi-gia' or r['recent'])]
    return dict(rows=shown, counts=counts, groups=groups, chips=chips)


# ---------- nhóm máy, model ----------

def groups(session, active_only=True) -> list[RepairGroup]:
    stmt = select(RepairGroup).order_by(RepairGroup.sort, RepairGroup.id)
    if active_only:
        stmt = stmt.where(RepairGroup.active.is_(True))
    return list(session.scalars(stmt))


def load_group(session, group_id) -> RepairGroup:
    try:
        g = session.get(RepairGroup, int(group_id))
    except (TypeError, ValueError):
        g = None
    if not g:
        raise BusinessError('GROUP_REQUIRED', 'Chọn nhóm máy.')
    return g


def save_group(session, user, name: str, group_id=None, active: bool = True) -> RepairGroup:
    """Thêm / đổi tên / ngừng nhóm máy (TUẤN 15/11). Ngừng thì không chọn được cho model mới; giá cũ của nhóm giữ nguyên."""
    require_edit(user)
    name = _text(name, 100)
    if len(name) < 3:
        raise BusinessError('GROUP_NAME', 'Tên nhóm máy cần ít nhất 3 ký tự, ví dụ Máy in Laser màu A3.')
    other = session.scalar(select(RepairGroup).where(func.lower(RepairGroup.name) == name.lower()))
    g = load_group(session, group_id) if group_id else None
    if other and (g is None or other.id != g.id):
        raise BusinessError('DUPLICATE_GROUP', f'Đã có nhóm máy "{other.name}".', status=409)
    if g is not None and not active and g.active:
        used = session.scalar(select(func.count()).select_from(RepairModel).where(RepairModel.group_id == g.id,
                                                                                  RepairModel.active.is_(True))) or 0
        if used:
            raise BusinessError('GROUP_IN_USE', f'Nhóm "{g.name}" còn {used} model đang dùng. Chuyển các model sang nhóm khác trước khi ngừng.',
                                status=409)
    before = dict(name=g.name, active=g.active) if g else None
    if g is None:
        n = (session.scalar(select(func.max(RepairGroup.id))) or 0) + 1
        code = f'NHOM_{n}'
        while session.scalar(select(RepairGroup).where(RepairGroup.code == code)):
            n += 1
            code = f'NHOM_{n}'
        g = RepairGroup(code=code, name=name, sort=(session.scalar(select(func.max(RepairGroup.sort))) or 0) + 1, active=True)
        session.add(g)
    else:
        g.name, g.active = name, bool(active)
    session.flush()
    audit.record(session, user, 'repair_group.save', 'repair_group', str(g.id), before, dict(name=g.name, active=g.active))
    session.commit()
    return g


def models(session, q: str = '', group_id: int | None = None) -> list[RepairModel]:
    stmt = select(RepairModel).order_by(RepairModel.name)
    if group_id:
        stmt = stmt.where(RepairModel.group_id == group_id)
    rows = list(session.scalars(stmt))
    needle = fold(q).split()
    return [m for m in rows if all(w in m.search_text for w in needle)]


def find_model(session, name: str) -> RepairModel | None:
    name = _text(name, 160)
    if not name:
        return None
    return session.scalar(select(RepairModel).where(func.lower(RepairModel.name) == name.lower()))


def save_model(session, user, name: str, group_id, note: str = '', model_id: int | None = None, active: bool = True) -> RepairModel:
    require_edit(user)
    name = _text(name, 160)
    if len(name) < 2:
        raise BusinessError('MODEL_NAME', 'Tên model cần ít nhất 2 ký tự, ví dụ Canon LBP 2900.')
    group = load_group(session, group_id)
    other = find_model(session, name)
    if other and other.id != model_id:
        raise BusinessError('DUPLICATE_MODEL', f'Đã có model "{other.name}".', status=409)
    if model_id:
        m = session.get(RepairModel, model_id)
        if not m:
            raise BusinessError('NOT_FOUND', 'Không tìm thấy model.', status=404)
        before = dict(name=m.name, group=m.group_id, note=m.note, active=m.active)
        m.name, m.group_id, m.note, m.active = name, group.id, _note(note, 500), bool(active)
        action = 'repair_model.update'
    else:
        before = None
        m = RepairModel(name=name, group_id=group.id, note=_note(note, 500), active=True, created_by=user.id)
        session.add(m)
        action = 'repair_model.create'
    m.search_text = fold(f'{name} {group.name}')
    session.flush()
    audit.record(session, user, action, 'repair_model', str(m.id), before, dict(name=m.name, group=m.group_id, note=m.note, active=m.active))
    session.commit()
    return m


def known_model_names(session) -> list[str]:
    """Gợi ý tên model khi thêm: máy đang bán (theo dõi serial) và tên máy khách đã ghi trên Thiết bị."""
    from .models import Equipment
    names = set(session.scalars(select(Product.name).where(Product.track_serial.is_(True), Product.active.is_(True))))
    names |= set(session.scalars(select(Equipment.model_name).where(Equipment.model_name != '').distinct()))
    taken = {n.lower() for n in session.scalars(select(RepairModel.name))}
    return sorted(n for n in names if n and n.lower() not in taken)[:500]


# ---------- dịch vụ ----------

def services(session, kind: str, active_only: bool = False) -> list[PriceService]:
    stmt = select(PriceService).where(PriceService.kind == kind).order_by(PriceService.sort, PriceService.name)
    if active_only:
        stmt = stmt.where(PriceService.active.is_(True))
    return list(session.scalars(stmt))


FEE_PREFIXES = ('phu phi', 'phi ')


def looks_like_fee(name: str) -> bool:
    """Tên bắt đầu "Phụ phí" / "Phí …" thì mặc định là phụ phí (như migration 0099); giám đốc đổi được ở ô Loại."""
    return fold(name).strip().startswith(FEE_PREFIXES)


def fee_services(session) -> list[PriceService]:
    """Phụ phí đang dùng (ô "Chọn phụ phí" màn thợ)."""
    return [s for s in services(session, 'PHI', active_only=True) if s.is_fee]


def service_price(session, s: PriceService, m: RepairModel | None) -> dict | None:
    """Giá dịch vụ PHI cho model: một giá → cột price; theo model → giá riêng model, rồi giá nhóm của model (cấp 1).
    Không có giá thì None (không đoán). Trả dict(price, price_vat, warranty, source)."""
    if not s.by_model:
        return dict(price=s.price, price_vat=with_vat(s.price), warranty=s.warranty_months, source='chung')
    if m is None:
        return None
    for source, cond in (('model', RepairPrice.model_id == m.id), ('nhom', RepairPrice.group_id == m.group_id)):
        row = session.scalar(select(RepairPrice).where(RepairPrice.service_id == s.id, cond, RepairPrice.level == 1))
        if row is not None:
            return dict(price=row.price, price_vat=with_vat(row.price), warranty=row.warranty_months, source=source)
    return None


def load_service(session, service_id) -> PriceService:
    try:
        s = session.get(PriceService, int(service_id))
    except (TypeError, ValueError):
        s = None
    if not s:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy dịch vụ.', status=404)
    return s


def customer_name(service: PriceService, model: str = '') -> str:
    """Tên in cho khách. Gói sửa: mặc định "<tên dịch vụ> máy <model>"; {model} trong mẫu được thay bằng model."""
    template = service.customer_name or (service.name + (' máy {model}' if service.kind == 'GOI' else ''))
    text = template.replace('{model}', model.strip()) if model.strip() else template.replace(' máy {model}', '').replace('{model}', '')
    return ' '.join(text.split())


def _service_snapshot(s: PriceService) -> dict:
    return dict(kind=s.kind, name=s.name, customer_name=s.customer_name, description=s.description, unit=s.unit, price=s.price,
                warranty_months=s.warranty_months, scope=[s.scope_1, s.scope_2, s.scope_3],
                hours=[str(s.hours_1), str(s.hours_2), str(s.hours_3)], active=s.active, is_fee=bool(s.is_fee),
                by_model=bool(s.by_model))


def _price_snapshot(rows) -> dict:
    return {str(r.level): dict(price=r.price, genuine=r.price_genuine, warranty=r.warranty_months) for r in rows}


def save_service(session, user, form: dict) -> PriceService:
    """Lưu dịch vụ (mới hoặc sửa). Gói sửa: kèm phạm vi/giờ chuẩn từng cấp, phương án kỹ thuật và giá các nhóm máy."""
    require_edit(user)
    kind = str(form.get('kind', '')).upper()
    sid = str(form.get('id', '')).strip()
    if sid:
        s = load_service(session, sid)
        kind = s.kind
        if str(form.get('version', '')) != str(s.version):
            raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa dịch vụ này, hãy tải lại trang.', status=409)
        before = _service_snapshot(s)
    elif kind in ('GOI', 'PHI'):
        s, before = PriceService(kind=kind), None
    else:
        raise BusinessError('BAD_KIND', 'Loại dịch vụ không hợp lệ.')
    name = _text(form.get('name'), 160)
    if len(name) < 2:
        raise BusinessError('SERVICE_NAME', 'Tên dịch vụ cần ít nhất 2 ký tự.')
    s.name = name
    s.customer_name = _text(form.get('customer_name'), 200)
    s.description = _note(form.get('description'))
    s.technical_note = _note(form.get('technical_note'))
    s.active = str(form.get('active', '1')) == '1'
    s.sort = int(str(form.get('sort', '0')).strip() or 0) if str(form.get('sort', '0')).strip().lstrip('-').isdigit() else 0
    if kind == 'PHI':
        # 0099: Loại Dịch vụ / Phụ phí; dịch vụ tính giá Một giá hoặc Theo nhóm máy / model (phụ phí luôn một giá).
        default = ('PHI' if s.is_fee else 'DV') if s.id else ('PHI' if looks_like_fee(name) else 'DV')
        s.is_fee = str(form.get('loai') or default).upper() == 'PHI'
        s.by_model = not s.is_fee and str(form.get('cach', 'MODEL' if s.by_model else 'MOT')).upper() == 'MODEL'
        s.unit = _text(form.get('unit'), 32) or 'lần'
        s.price = parse_money(form.get('price'), 'Giá chung' if s.by_model else 'Giá', required=not s.by_model) or 0
        s.warranty_months = parse_months(form.get('warranty_months'), 'Bảo hành')
    else:
        for lv in LEVELS:
            setattr(s, f'scope_{lv}', _note(form.get(f'scope_{lv}'), 500))
            setattr(s, f'hours_{lv}', parse_hours(form.get(f'hours_{lv}'), LEVELS[lv]))
    s.search_text = fold(f'{s.name} {s.customer_name}')
    s.updated_by, s.updated_at = user.id, datetime.now(UTC)
    if before is None:
        session.add(s)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise BusinessError('DUPLICATE_SERVICE', f'Đã có dịch vụ "{name}".', status=409)
    except StaleDataError:
        session.rollback()
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa dịch vụ này, hãy tải lại trang.', status=409)
    if kind == 'GOI':
        _save_options(session, s, form)
        _save_group_prices(session, user, s, _with_level_warranty(session, form))
    elif s.by_model:
        _save_flat_group_prices(session, user, s, form)
    audit.record(session, user, 'price_service.update' if before else 'price_service.create', 'price_service', str(s.id),
                 before, _service_snapshot(s))
    session.commit()
    return s


def delete_service(session, user, service_id) -> str:
    """Xóa gói sửa / dịch vụ / phụ phí (TUẤN 15/11). Xóa luôn giá nhóm, giá model, phương án, hiện tượng gắn với nó.
    Đã dùng trên phiếu kiểm tra máy thì không xóa được (giữ lịch sử phiếu), chỉ bỏ "Đang dùng".
    Báo giá, phiếu đã lập giữ bản chụp tên và giá nên không bị ảnh hưởng."""
    from .models import RepairInspectionItem
    require_edit(user)
    s = load_service(session, service_id)
    used = session.scalar(select(func.count()).select_from(RepairInspectionItem).where(RepairInspectionItem.service_id == s.id)) or 0
    if used:
        raise BusinessError('SERVICE_IN_USE', f'"{s.name}" đã dùng trên {used} phiếu kiểm tra máy nên không xóa được. '
                                              'Bỏ tick "Đang dùng" rồi Lưu để ngừng (ẩn khỏi bảng giá và màn thợ).', status=409)
    name, kind = s.name, s.kind
    audit.record(session, user, 'price_service.delete', 'price_service', str(s.id), _service_snapshot(s), None)
    session.delete(s)
    session.commit()
    return kind


def _save_options(session, s: PriceService, form: dict):
    rows = []
    for i in range(int(form.get('option_rows', 0) or 0) if str(form.get('option_rows', '0')).isdigit() else 0):
        name = _text(form.get(f'opt_name_{i}'), 160)
        if name:
            rows.append(RepairOption(service_id=s.id, name=name, part_hint=_text(form.get(f'opt_hint_{i}'), 200),
                                     is_main=str(form.get(f'opt_main_{i}', '')) == '1', sort=len(rows)))
    for old in session.scalars(select(RepairOption).where(RepairOption.service_id == s.id)):
        session.delete(old)
    session.flush()
    session.add_all(rows)


def _level_inputs(form: dict, prefix: str, label: str) -> dict:
    """Đọc 2 loại giá từ form: {loại: (giá, giá chính hãng, bảo hành)}; giá trống = không làm loại đó."""
    out = {}
    for lv in LEVELS:
        name = f'{label} {LEVELS[lv].lower()}'
        price = parse_money(form.get(f'{prefix}_p{lv}'), name)
        genuine = parse_money(form.get(f'{prefix}_ch{lv}'), f'{name} chính hãng')
        months = parse_months(form.get(f'{prefix}_bh{lv}'), name)
        if price:
            if genuine is not None and genuine and genuine < price:
                raise BusinessError('BAD_PRICE', f'{name}: giá chính hãng không thấp hơn giá thường.')
            out[lv] = (price, genuine or None, months)
        elif genuine:
            raise BusinessError('BAD_PRICE', f'{name}: có giá chính hãng thì cần giá thường.')
    prices = [out[lv][0] for lv in sorted(out)]
    if prices != sorted(prices):
        raise BusinessError('BAD_PRICE', f'{label}: giá tận nơi không thấp hơn giá tại cửa hàng.')
    return out


def _apply_levels(session, user, s: PriceService, levels: dict, group_id=None, model_id=None, label=''):
    where = (RepairPrice.service_id == s.id, RepairPrice.group_id == group_id) if group_id else \
        (RepairPrice.service_id == s.id, RepairPrice.model_id == model_id)
    current = list(session.scalars(select(RepairPrice).where(*where)))
    before = _price_snapshot(current)
    by_level = {r.level: r for r in current}
    now = datetime.now(UTC)
    for lv, row in by_level.items():
        if lv not in levels:
            session.delete(row)
    for lv, (price, genuine, months) in levels.items():
        row = by_level.get(lv)
        if row is None:
            session.add(RepairPrice(service_id=s.id, group_id=group_id, model_id=model_id, level=lv, price=price,
                                    price_genuine=genuine, warranty_months=months, updated_by=user.id, updated_at=now))
        elif (row.price, row.price_genuine, row.warranty_months) != (price, genuine, months):
            row.price, row.price_genuine, row.warranty_months, row.updated_by, row.updated_at = price, genuine, months, user.id, now
    session.flush()
    after = {str(lv): dict(price=p, genuine=g, warranty=m) for lv, (p, g, m) in sorted(levels.items())}
    if before != after:
        target = f'nhom:{group_id}' if group_id else f'model:{model_id}'
        audit.record(session, user, 'repair_price.save', 'price_service', str(s.id), dict(target=target, label=label, levels=before),
                     dict(target=target, label=label, levels=after))


def level_warranties(session, service_id) -> dict[int, set[int]]:
    """Bảo hành đang có của từng loại giá trên các nhóm máy: {loại: {số tháng}} (mẫu gọn 15/11: nhập một lần mỗi loại)."""
    out = {}
    for lv, months in session.execute(select(RepairPrice.level, RepairPrice.warranty_months)
                                      .where(RepairPrice.service_id == service_id, RepairPrice.group_id.is_not(None))):
        out.setdefault(lv, set()).add(months)
    return out


def _with_level_warranty(session, form: dict) -> dict:
    """Form gọn gửi bh_<cấp> một lần: chép xuống mọi nhóm máy (g<id>_bh<cấp>) để lưu như trước. Form cũ không có bh_ thì giữ nguyên."""
    if not any(f'bh_{lv}' in form for lv in LEVELS):
        return form
    form = dict(form)
    for g in groups(session, active_only=False):
        for lv in LEVELS:
            form[f'g{g.id}_bh{lv}'] = form.get(f'bh_{lv}', '')
            if str(form.get('co_ch', '')) != '1':  # bỏ tick "Có giá linh kiện chính hãng" = bỏ giá chính hãng
                form[f'g{g.id}_ch{lv}'] = ''
    return form


def _save_group_prices(session, user, s: PriceService, form: dict):
    for g in groups(session, active_only=False):
        if not any(f'g{g.id}_p{lv}' in form for lv in LEVELS):
            continue
        _apply_levels(session, user, s, _level_inputs(form, f'g{g.id}', g.name), group_id=g.id, label=g.name)


def _save_flat_group_prices(session, user, s: PriceService, form: dict):
    """Dịch vụ theo nhóm máy (0099): một giá mỗi nhóm (cấp 1), để trống = nhóm đó không làm; bảo hành theo dịch vụ."""
    for g in groups(session, active_only=False):
        if f'g{g.id}_p1' not in form:
            continue
        price = parse_money(form.get(f'g{g.id}_p1'), g.name)
        _apply_levels(session, user, s, {1: (price, None, s.warranty_months)} if price else {}, group_id=g.id, label=g.name)


def save_model_price(session, user, service_id, model_name: str, form: dict) -> RepairModel:
    require_edit(user)
    s = load_service(session, service_id)
    if s.kind != 'GOI' and not (s.kind == 'PHI' and s.by_model):
        raise BusinessError('BAD_KIND', 'Giá riêng theo model chỉ dùng cho gói sửa chữa và dịch vụ tính giá theo model.')
    m = find_model(session, model_name)
    if not m:
        raise BusinessError('MODEL_NOT_FOUND', f'Model "{_text(model_name, 160)}" chưa có trong danh mục Model máy, thêm model trước.')
    if s.kind == 'PHI':
        price = parse_money(form.get('m_p1'), m.name)
        levels = {1: (price, None, s.warranty_months)} if price else {}
    else:
        if not any(f'm_bh{lv}' in form for lv in LEVELS):  # mẫu gọn: bảo hành model theo bảo hành từng cấp của gói
            known = level_warranties(session, s.id)
            form = {**form, **{f'm_bh{lv}': str(max(known[lv])) for lv in LEVELS if known.get(lv)}}
        levels = _level_inputs(form, 'm', m.name)
    if not levels:
        raise BusinessError('BAD_PRICE', 'Nhập giá tại cửa hàng hoặc tận nơi cho model.')
    _apply_levels(session, user, s, levels, model_id=m.id, label=m.name)
    session.commit()
    return m


def delete_model_price(session, user, service_id, model_id) -> None:
    require_edit(user)
    s = load_service(session, service_id)
    _apply_levels(session, user, s, {}, model_id=int(model_id), label=getattr(session.get(RepairModel, int(model_id)), 'name', ''))
    session.commit()


# ---------- giá theo model (TUẤN duyệt mẫu 16/11/2026: chọn model trước, sửa mọi gói một trang) ----------

SHEET_FILTERS = {'rieng': 'Giá riêng', 'nhom': 'Theo nhóm', 'chua': 'Chưa có giá'}


def load_model(session, model_id) -> RepairModel:
    try:
        m = session.get(RepairModel, int(model_id))
    except (TypeError, ValueError):
        m = None
    if not m:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy model.', status=404)
    return m


def model_sheet(session, m: RepairModel) -> dict:
    """Mọi gói sửa đang dùng + dịch vụ theo model của một model: giá nhóm, giá riêng từng cấp, trạng thái.

    Trả dict(packages=[row], services=[row], counts={tat-ca, rieng, nhom, chua}); row = dict(service, group={cấp: RepairPrice},
    own={cấp: RepairPrice}, status 'rieng'|'nhom'|'chua', warranty={cấp: tháng}).
    """
    pkgs = services(session, 'GOI', active_only=True)
    dvs = [s for s in services(session, 'PHI', active_only=True) if s.by_model and not s.is_fee]
    ids = [s.id for s in pkgs + dvs]
    group, own = {}, {}
    if ids:
        for r in session.scalars(select(RepairPrice).where(RepairPrice.service_id.in_(ids),
                                                           (RepairPrice.group_id == m.group_id) | (RepairPrice.model_id == m.id))):
            (own if r.model_id else group).setdefault(r.service_id, {})[r.level] = r
    warranties = {}
    if pkgs:
        for sid, lv, months in session.execute(select(RepairPrice.service_id, RepairPrice.level, func.max(RepairPrice.warranty_months))
                                               .where(RepairPrice.service_id.in_([s.id for s in pkgs]), RepairPrice.group_id.is_not(None))
                                               .group_by(RepairPrice.service_id, RepairPrice.level)):
            warranties.setdefault(sid, {})[lv] = months

    def row(s, warranty):
        g, o = group.get(s.id, {}), own.get(s.id, {})
        return dict(service=s, group=g, own=o, status='rieng' if o else 'nhom' if g else 'chua', warranty=warranty)

    packages = [row(s, {lv: (warranties.get(s.id, {}).get(lv)) for lv in LEVELS}) for s in pkgs]
    svc_rows = [row(s, {1: s.warranty_months}) for s in dvs]
    counts = {'tat-ca': len(packages) + len(svc_rows)}
    for key in SHEET_FILTERS:
        counts[key] = sum(1 for r in packages + svc_rows if r['status'] == key)
    return dict(packages=packages, services=svc_rows, counts=counts)


def _sheet_levels(form: dict, prefix: str, label: str, group: dict, genuine_on: bool) -> dict:
    """Ô giá riêng một gói: {loại: (giá, chính hãng)}; ô giá trống = dùng giá nhóm (bỏ giá riêng loại đó, kể cả chính hãng)."""
    out = {}
    for lv in LEVELS:
        name = f'{label} {LEVELS[lv].lower()}'
        price = parse_money(form.get(f'{prefix}_p{lv}'), name)
        genuine = parse_money(form.get(f'{prefix}_ch{lv}'), f'{name} chính hãng') if genuine_on else None
        if not price:
            continue
        if genuine and genuine < price:
            raise BusinessError('BAD_PRICE', f'{name}: giá chính hãng không thấp hơn giá thường.')
        out[lv] = (price, genuine or None)
    effective = [out[lv][0] if lv in out else group[lv].price for lv in LEVELS if lv in out or lv in group]
    if effective != sorted(effective):
        raise BusinessError('BAD_PRICE', f'{label}: giá tận nơi không thấp hơn giá tại cửa hàng (tính cả giá nhóm).')
    return out


def save_model_sheet(session, user, model_id, form: dict) -> int:
    """Lưu cả trang Giá theo model: chỉ dòng có trên form (s<id>_p<cấp>); ô có giá = giá riêng, ô trống = về giá nhóm.
    Trả số gói/dịch vụ đã đổi. Lỗi ở một dòng thì không lưu dòng nào."""
    require_edit(user)
    m = load_model(session, model_id)
    sheet = model_sheet(session, m)
    genuine_on = str(form.get('co_ch', '')) == '1'
    changed = 0
    for r in sheet['packages'] + sheet['services']:
        s = r['service']
        prefix = f's{s.id}'
        if not any(f'{prefix}_p{lv}' in form for lv in LEVELS):
            continue
        label = f'{s.name} ({m.name})'
        if s.kind == 'PHI':
            price = parse_money(form.get(f'{prefix}_p1'), label)
            levels = {1: (price, None, s.warranty_months)} if price else {}
        else:
            # Không mở ô chính hãng thì giữ nguyên giá chính hãng riêng đang có.
            keep = {lv: x.price_genuine for lv, x in r['own'].items()}
            raw = _sheet_levels(form, prefix, label, r['group'], genuine_on)
            levels = {}
            for lv, (price, genuine) in raw.items():
                months = r['own'][lv].warranty_months if lv in r['own'] else (r['warranty'].get(lv) or 0)
                genuine = genuine if genuine_on else keep.get(lv)
                if genuine and genuine < price:
                    raise BusinessError('BAD_PRICE', f'{label} {LEVELS[lv].lower()}: giá chính hãng riêng {genuine:,} thấp hơn giá thường, '
                                        'tick "Hiện giá chính hãng" để sửa.'.replace(',', '.'))
                levels[lv] = (price, genuine, months)
        current = {lv: (x.price, x.price_genuine, x.warranty_months) for lv, x in r['own'].items()}
        if current == levels:
            continue
        _apply_levels(session, user, s, levels, model_id=m.id, label=m.name)
        changed += 1
    session.commit()
    return changed


def options(session, service_id) -> list[RepairOption]:
    return list(session.scalars(select(RepairOption).where(RepairOption.service_id == service_id).order_by(RepairOption.sort, RepairOption.id)))


def price_table(session, service_id) -> dict:
    """{'group': {group_id: {cấp: RepairPrice}}, 'model': {model_id: {cấp: RepairPrice}}}"""
    out = {'group': {}, 'model': {}}
    for r in session.scalars(select(RepairPrice).where(RepairPrice.service_id == service_id)):
        key, ref = ('group', r.group_id) if r.group_id else ('model', r.model_id)
        out[key].setdefault(ref, {})[r.level] = r
    return out


def package_rows(session, group_id: int, q: str = '') -> list[dict]:
    """Tab Gói sửa chữa: dịch vụ có giá cho nhóm máy đang chọn (và dịch vụ chưa có giá nhóm nào, để giám đốc điền)."""
    svcs = services(session, 'GOI')
    prices = {}
    overrides = {}
    for r in session.scalars(select(RepairPrice).where(RepairPrice.service_id.in_([s.id for s in svcs]) if svcs else False)):
        if r.group_id:
            prices.setdefault(r.service_id, {}).setdefault(r.group_id, {})[r.level] = r
        else:
            overrides.setdefault(r.service_id, set()).add(r.model_id)
    model_names = dict(session.execute(select(RepairModel.id, RepairModel.name).where(RepairModel.group_id == group_id)).all())
    needle = fold(q).split()
    rows = []
    for s in svcs:
        if not all(w in s.search_text for w in needle):
            continue
        by_group = prices.get(s.id, {})
        if by_group and group_id not in by_group:
            continue
        mine = by_group.get(group_id, {})
        rows.append(dict(service=s, levels=mine, overrides=[model_names[m] for m in overrides.get(s.id, ()) if m in model_names],
                         empty=not by_group))
    return rows


# ---------- gói theo từng nhóm máy (TUẤN 06/12/2026: Thêm / Sửa / Xóa riêng cho từng nhóm) ----------
# Gói thuộc nhóm nào là do có giá cho nhóm đó (repair_prices.group_id). Thêm = đặt giá cho nhóm; Xóa khỏi nhóm = bỏ giá
# nhóm đó (và giá riêng các model của nhóm), nhóm khác giữ nguyên. Đổi tên chỉ nhóm này = tách thành gói riêng.

def package_groups(session, service_id) -> set[int]:
    return set(session.scalars(select(RepairPrice.group_id).where(RepairPrice.service_id == service_id, RepairPrice.group_id.is_not(None))))


def _open_uses_in_group(session, service_id, group_id) -> int:
    """Phiếu kiểm tra máy chưa áp báo giá, phiếu chưa đóng, máy thuộc nhóm này, có chọn gói này (giá còn tra lại từ bảng)."""
    from .models import RepairInspection, RepairInspectionItem, ServiceTicket
    model_ids = select(RepairModel.id).where(RepairModel.group_id == group_id)
    return session.scalar(
        select(func.count()).select_from(RepairInspectionItem)
        .join(RepairInspection, RepairInspection.ticket_id == RepairInspectionItem.ticket_id)
        .join(ServiceTicket, ServiceTicket.id == RepairInspection.ticket_id)
        .where(RepairInspectionItem.service_id == service_id, RepairInspection.model_id.in_(model_ids),
               RepairInspection.applied_at.is_(None), ServiceTicket.status.not_in(('HOAN_THANH', 'DA_DONG', 'KHONG_LAM_DUOC', 'DA_HUY')))) or 0


def _group_levels(form: dict, label: str) -> dict:
    levels = _level_inputs({f'n_p{lv}': form.get(f'p{lv}') for lv in LEVELS} | {f'n_ch{lv}': form.get(f'ch{lv}') for lv in LEVELS}
                           | {f'n_bh{lv}': form.get(f'bh{lv}') for lv in LEVELS}, 'n', label)
    if not levels:
        raise BusinessError('NO_PRICE', 'Nhập giá tại cửa hàng hoặc tận nơi. Không làm gói này cho nhóm thì bấm Xóa khỏi nhóm.')
    return levels


def _copy_package(session, user, s: PriceService, name: str) -> PriceService:
    """Tách gói: bản sao (mô tả, phạm vi, giờ chuẩn, phương án) với tên mới, dùng riêng cho một nhóm."""
    new = PriceService(kind='GOI', name=name, customer_name='', description=s.description, technical_note=s.technical_note,
                       unit=s.unit, active=True, sort=s.sort, scope_1=s.scope_1, scope_2=s.scope_2, scope_3=s.scope_3,
                       hours_1=s.hours_1, hours_2=s.hours_2, hours_3=s.hours_3, search_text=fold(name),
                       updated_by=user.id, updated_at=datetime.now(UTC))
    session.add(new)
    session.flush()
    session.add_all([RepairOption(service_id=new.id, name=o.name, part_hint=o.part_hint, is_main=o.is_main, sort=o.sort)
                     for o in options(session, s.id)])
    audit.record(session, user, 'price_service.create', 'price_service', str(new.id), None, dict(_service_snapshot(new), tach_tu=s.id))
    return new


def save_group_package(session, user, group_id, form: dict) -> PriceService:
    """Thêm gói vào một nhóm máy hoặc sửa gói của nhóm đó: tên, giá 2 loại (+ chính hãng), bảo hành. Nhóm khác không đổi.

    form: id (gói có sẵn, trống = gói mới), version, name, p1..p2, ch1..ch2, bh1..bh2 (1 tại cửa hàng, 2 tận nơi),
    doi_ten = 'tat-ca' (đổi tên gói ở mọi nhóm) | 'rieng' (tách thành gói riêng cho nhóm này).
    """
    require_edit(user)
    g = load_group(session, group_id)
    name = _text(form.get('name'), 160)
    sid = str(form.get('id', '') or '').strip()
    levels = _group_levels(form, g.name)
    if sid:
        s = load_service(session, sid)
        if s.kind != 'GOI':
            raise BusinessError('BAD_KIND', 'Chỉ gói sửa chữa mới đặt theo nhóm máy ở đây.')
        if str(form.get('version', '')) != str(s.version):
            raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa gói này, hãy tải lại trang.', status=409)
        name = name or s.name
    if len(name) < 2:
        raise BusinessError('SERVICE_NAME', 'Tên gói cần ít nhất 2 ký tự.')
    clash = session.scalar(select(PriceService).where(PriceService.kind == 'GOI', func.lower(PriceService.name) == name.lower()))
    if not sid:
        if clash:
            raise BusinessError('DUPLICATE_SERVICE', f'Đã có gói "{clash.name}". Chọn gói đó ở ô "Gói có sẵn" để thêm vào nhóm.', status=409)
        s = PriceService(kind='GOI', name=name, search_text=fold(name), updated_by=user.id, updated_at=datetime.now(UTC))
        session.add(s)
        session.flush()
        audit.record(session, user, 'price_service.create', 'price_service', str(s.id), None, dict(_service_snapshot(s), nhom=g.id))
    elif name != s.name:
        if clash and clash.id != s.id:
            raise BusinessError('DUPLICATE_SERVICE', f'Đã có gói "{clash.name}", chọn tên khác.', status=409)
        others = package_groups(session, s.id) - {g.id}
        if others and str(form.get('doi_ten', '')) == 'rieng':
            old = s
            s = _copy_package(session, user, old, name)
            _move_group(session, user, old, s, g)
        else:
            before = _service_snapshot(s)
            s.name, s.search_text = name, fold(f'{name} {s.customer_name}')
            s.updated_by, s.updated_at = user.id, datetime.now(UTC)
            try:
                session.flush()
            except StaleDataError:
                session.rollback()
                raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa gói này, hãy tải lại trang.', status=409)
            audit.record(session, user, 'price_service.update', 'price_service', str(s.id), before, _service_snapshot(s))
    _apply_levels(session, user, s, levels, group_id=g.id, label=g.name)
    session.commit()
    return s


def _move_group(session, user, old: PriceService, new: PriceService, g: RepairGroup):
    """Tách gói: giá riêng của các model trong nhóm và hiện tượng riêng của nhóm chuyển sang gói mới; bỏ giá nhóm ở gói cũ."""
    model_ids = list(session.scalars(select(RepairModel.id).where(RepairModel.group_id == g.id)))
    for r in session.scalars(select(RepairPrice).where(RepairPrice.service_id == old.id, RepairPrice.model_id.in_(model_ids))):
        r.service_id = new.id
    for r in session.scalars(select(RepairSymptom).where(RepairSymptom.service_id == old.id, RepairSymptom.group_id == g.id)):
        r.service_id = new.id
    _apply_levels(session, user, old, {}, group_id=g.id, label=g.name)


def remove_group_package(session, user, group_id, service_id) -> str:
    """Xóa gói khỏi một nhóm máy: bỏ giá nhóm và giá riêng các model của nhóm. Gói và giá ở nhóm khác giữ nguyên.

    Chặn khi: gói chỉ còn ở nhóm này (dùng Xóa gói ở màn Sửa), hoặc còn phiếu kiểm tra chưa áp báo giá đang dùng gói ở nhóm này.
    Báo giá đã áp vào phiếu giữ tên và giá đã ghi nên không bị ảnh hưởng."""
    require_edit(user)
    g = load_group(session, group_id)
    s = load_service(session, service_id)
    mine = package_groups(session, s.id)
    if g.id not in mine:
        raise BusinessError('NOT_IN_GROUP', f'"{s.name}" không có giá ở nhóm {g.name}.', status=409)
    if not mine - {g.id}:
        raise BusinessError('LAST_GROUP', f'"{s.name}" chỉ còn ở nhóm này. Muốn bỏ hẳn thì mở Sửa đầy đủ rồi bấm Xóa gói, '
                                          'hoặc bỏ tick "Đang dùng".', status=409)
    used = _open_uses_in_group(session, s.id, g.id)
    if used:
        raise BusinessError('SERVICE_IN_USE', f'Còn {used} phiếu kiểm tra máy nhóm này đang chọn "{s.name}" chưa áp báo giá. '
                                              'Áp báo giá hoặc bỏ dịch vụ trên phiếu đó trước.', status=409)
    model_ids = list(session.scalars(select(RepairModel.id).where(RepairModel.group_id == g.id)))
    for mid in set(session.scalars(select(RepairPrice.model_id).where(RepairPrice.service_id == s.id, RepairPrice.model_id.in_(model_ids)))):
        _apply_levels(session, user, s, {}, model_id=mid, label=f'{g.name} · model')
    _apply_levels(session, user, s, {}, group_id=g.id, label=g.name)
    session.commit()
    return s.name


def lookup(session, service_id, model: str, level: int, genuine: bool = False) -> dict:
    """Tra giá gói: model ghi đè → giá nhóm của model → Cần xác minh. Không bao giờ đoán giá.

    Trả dict(ok, price, price_vat, warranty, source, reason, name). ok=False kèm reason khi cần xác minh.
    """
    s = load_service(session, service_id)
    try:
        level = int(level)
    except (TypeError, ValueError):
        level = 0
    base = dict(ok=False, price=None, price_vat=None, warranty=None, source='', service=s, level=level,
                name=customer_name(s, model or ''))
    if s.kind != 'GOI' or not s.active:
        return {**base, 'reason': 'Dịch vụ không phải gói sửa đang dùng.'}
    if level not in LEVELS:
        return {**base, 'reason': 'Chọn loại giá Tại cửa hàng hoặc Tận nơi.'}
    m = find_model(session, model or '')
    if not m or not m.active:
        return {**base, 'reason': 'Model chưa có trong danh mục Model máy, cần kỹ thuật xác minh.'}
    base['name'] = customer_name(s, m.name)
    base['model'] = m
    for source, cond in (('model', RepairPrice.model_id == m.id), ('nhom', RepairPrice.group_id == m.group_id)):
        row = session.scalar(select(RepairPrice).where(RepairPrice.service_id == s.id, cond, RepairPrice.level == level))
        if row is None:
            continue
        price = row.price_genuine if genuine else row.price
        if price is None:
            return {**base, 'reason': f'Chưa có giá linh kiện chính hãng {LEVELS[level].lower()}, cần xác minh.', 'source': source}
        return {**base, 'ok': True, 'price': price, 'price_vat': with_vat(price), 'warranty': row.warranty_months, 'source': source}
    return {**base, 'reason': f'Nhóm máy của model chưa có giá {LEVELS[level].lower()}, cần kỹ thuật xác minh.'}


# ---------- hiện tượng ----------

def symptoms(session, q: str = '') -> list[RepairSymptom]:
    rows = list(session.scalars(select(RepairSymptom).order_by(RepairSymptom.name)))
    needle = fold(q).split()
    return [r for r in rows if all(w in r.search_text for w in needle)]


def save_symptom(session, user, form: dict) -> RepairSymptom | None:
    require_edit(user)
    sid = str(form.get('id', '')).strip()
    row = session.get(RepairSymptom, int(sid)) if sid.isdigit() else None
    if sid and not row:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy hiện tượng.', status=404)
    before = _symptom_snapshot(row) if row else None
    if form.get('xoa') == '1' and row:
        audit.record(session, user, 'repair_symptom.delete', 'repair_symptom', str(row.id), before, None)
        session.delete(row)
        session.commit()
        return None
    name = _text(form.get('name'), 200)
    if len(name) < 3:
        raise BusinessError('SYMPTOM_NAME', 'Hiện tượng cần ít nhất 3 ký tự, ví dụ "In bị nhăn giấy".')
    service = load_service(session, form.get('service_id'))
    if service.kind != 'GOI':
        raise BusinessError('BAD_KIND', 'Hiện tượng chỉ gắn với gói sửa chữa.')
    gid = str(form.get('group_id', '')).strip()
    group = load_group(session, gid) if gid else None
    if row is None:
        row = RepairSymptom()
        session.add(row)
    row.name, row.service_id, row.group_id = name, service.id, group.id if group else None
    row.level_min, row.level_max, row.note = 1, 2, _note(form.get('note'), 500)  # 0137: hết cấp, hiện tượng chỉ gợi ý gói
    row.active = str(form.get('active', '1')) == '1'
    row.search_text = fold(f'{name} {service.name}')
    session.flush()
    audit.record(session, user, 'repair_symptom.save', 'repair_symptom', str(row.id), before, _symptom_snapshot(row))
    session.commit()
    return row


def _symptom_snapshot(r: RepairSymptom) -> dict:
    return dict(name=r.name, service=r.service_id, group=r.group_id, levels=[r.level_min, r.level_max], active=r.active)


# ---------- lịch sử ----------

def history(session, offset: int = 0, size: int = 25) -> tuple[list[dict], int]:
    cond = (AuditLog.action.in_(PRICE_ACTIONS)) | (
        (AuditLog.action == 'product.update') & (AuditLog.before['sale_price'] != AuditLog.after['sale_price']))
    total = session.scalar(select(func.count()).select_from(AuditLog).where(cond)) or 0
    rows = list(session.scalars(select(AuditLog).where(cond).order_by(AuditLog.at.desc(), AuditLog.id.desc()).offset(offset).limit(size)))
    users = dict(session.execute(select(User.id, User.full_name)).all())
    svc_names = dict(session.execute(select(PriceService.id, PriceService.name)).all())
    out = []
    for r in rows:
        out.append(dict(at=r.at, who=users.get(r.user_id, ''), what=_describe(r, svc_names), reason=r.reason))
    return out, total


def _fmt(v) -> str:
    return '—' if v in (None, '') else f'{int(v):,}'.replace(',', '.')


def _describe(r: AuditLog, svc_names: dict) -> str:
    b, a = r.before or {}, r.after or {}
    if r.action in ('product.update', 'product.price'):
        return f'{r.entity_id} {a.get("name", "")}: giá bán {_fmt(b.get("sale_price"))} → {_fmt(a.get("sale_price"))}'
    if r.action == 'repair_price.save':
        name = svc_names.get(int(r.entity_id), r.entity_id)
        parts = []
        for lv, short in (('1', 'Cửa hàng'), ('2', 'Tận nơi'), ('3', 'Cấp 3')):
            old, new = (b.get('levels') or {}).get(lv), (a.get('levels') or {}).get(lv)
            if old != new:
                parts.append(f'{short} {_fmt((old or {}).get("price"))} → {_fmt((new or {}).get("price"))}')
        where = a.get('label') or b.get('label') or ''
        return f'{name} · {"model " if str(a.get("target", "")).startswith("model") else ""}{where}: ' + ('; '.join(parts) or 'đổi giá chính hãng / bảo hành')
    if r.action == 'price_service.delete':
        return f'Xóa {"gói" if b.get("kind") == "GOI" else "dịch vụ"} "{b.get("name")}"'
    if r.action.startswith('price_service'):
        if not b:
            return f'Thêm dịch vụ "{a.get("name")}"' + (f' giá {_fmt(a.get("price"))}' if a.get('kind') == 'PHI' else '')
        if a.get('kind') == 'PHI' and b.get('price') != a.get('price'):
            return f'{a.get("name")}: giá {_fmt(b.get("price"))} → {_fmt(a.get("price"))}'
        return f'Sửa thông tin dịch vụ "{a.get("name")}"'
    if r.action == 'repair_group.save':
        return ('Thêm nhóm máy ' if not b else 'Sửa nhóm máy ') + str(a.get('name', '')) + ('' if a.get('active', True) else ' (ngừng)')
    if r.action.startswith('repair_model'):
        return ('Thêm model ' if not b else 'Sửa model ') + str(a.get('name', ''))
    if r.action == 'repair_symptom.delete':
        return f'Xóa hiện tượng "{b.get("name")}"'
    if r.action == 'repair_symptom.save':
        return ('Thêm hiện tượng "' if not b else 'Sửa hiện tượng "') + str(a.get('name', '')) + '"'
    return r.action


# ---------- Excel (CSV UTF-8) ----------

TYPE_LABELS = {'phu phi': 'PHI', 'dich vu': 'DV', 'dich vu theo model': 'MODEL'}


def service_type_label(s: PriceService) -> str:
    return 'Phụ phí' if s.is_fee else 'Dịch vụ theo model' if s.by_model else 'Dịch vụ'


def _service_type(raw: str) -> str | None:
    """Cột "Loại" file dịch vụ: Phụ phí / Dịch vụ / Dịch vụ theo model; trống = giữ như cũ (mới thì Dịch vụ)."""
    text = ' '.join(fold(raw).split())
    if not text:
        return None
    if text not in TYPE_LABELS:
        raise BusinessError('BAD_TYPE', 'cột Loại ghi Phụ phí, Dịch vụ hoặc Dịch vụ theo model.')
    return TYPE_LABELS[text]


def _type_of(s: PriceService | None) -> str:
    return 'DV' if s is None else 'PHI' if s.is_fee else 'MODEL' if s.by_model else 'DV'

CSV_HEAD = {
    'hang': ['Mã hàng', 'Tên hàng', 'Nhóm', 'Giá chưa VAT'],
    'dich-vu': ['Dịch vụ', 'Đơn vị', 'Giá chưa VAT', 'Bảo hành (tháng)'],  # + cột tùy chọn "Loại" (0099)
    'goi': ['Dịch vụ', 'Nhóm máy hoặc Model', 'Loại giá', 'Giá chưa VAT', 'Giá chính hãng', 'Bảo hành (tháng)'],
}


def csv_kind(tab: str) -> str:
    return 'hang' if tab in PRODUCT_TABS else tab if tab in ('dich-vu', 'goi') else ''


def export_csv(session, tab: str, delimiter: str = ',') -> str:
    kind = csv_kind(tab)
    if not kind:
        raise BusinessError('BAD_TAB', 'Tab này không xuất Excel.')
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    w.writerow(CSV_HEAD[kind] + (['Loại'] if kind == 'dich-vu' else []))
    if kind == 'hang':
        for r in product_rows(session, tab)['rows']:
            w.writerow([r['code'], r['name'], r['group'], r['price']])
    elif kind == 'dich-vu':
        for s in services(session, 'PHI'):
            w.writerow([s.name, s.unit, s.price, s.warranty_months, service_type_label(s)])
    else:
        gnames = {g.id: g.name for g in groups(session, active_only=False)}
        mnames = dict(session.execute(select(RepairModel.id, RepairModel.name)).all())
        for s in services(session, 'GOI') + [x for x in services(session, 'PHI') if x.by_model]:
            table = price_table(session, s.id)
            for key, names in (('group', gnames), ('model', mnames)):
                for ref, levels in sorted(table[key].items(), key=lambda kv: names.get(kv[0], '')):
                    for lv, r in sorted(levels.items()):
                        w.writerow([s.name, names.get(ref, ''), LEVELS.get(lv, '') if s.kind == 'GOI' else lv, r.price,
                                    r.price_genuine or '', r.warranty_months])
    return '﻿' + buf.getvalue()


def decode_text(raw: bytes) -> str:
    """Đọc file Excel lưu ra: CSV UTF-8, "Unicode Text" (UTF-16, cách bằng tab, TUẤN 15/11) hoặc CSV ANSI tiếng Việt (cp1258)."""
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        try:
            return unicodedata.normalize('NFC', raw.decode('utf-16'))
        except UnicodeDecodeError:
            raise BusinessError('BAD_FILE', 'File Unicode bị lỗi, hãy lưu lại (Excel: Lưu thành → Unicode Text hoặc CSV UTF-8).')
    try:
        return unicodedata.normalize('NFC', raw.decode('utf-8-sig'))
    except UnicodeDecodeError:
        pass
    try:
        return unicodedata.normalize('NFC', raw.decode('cp1258'))
    except UnicodeDecodeError:
        raise BusinessError('BAD_FILE', 'File cần lưu dạng "Unicode Text" (Office 2010) hoặc "CSV UTF-8" (Excel mới).')


def _read_csv(raw: bytes) -> list[list[str]]:
    text = decode_text(raw)
    first = text.split('\n', 1)[0]
    # Dấu phân cột: tab (Excel "Unicode Text" / dán từ Excel), chấm phẩy (Excel máy Việt) hoặc phẩy.
    delim = max(('\t', ';', ','), key=first.count) if any(d in first for d in '\t;,') else ','
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delim)]
    return [r for r in rows if any(r)]


def plan_import(session, tab: str, raw: bytes) -> dict:
    """Đọc file, so với giá hiện tại, trả danh sách thay đổi để giám đốc xem trước. Chưa ghi gì."""
    kind = csv_kind(tab)
    if not kind:
        raise BusinessError('BAD_TAB', 'Tab này không nhập Excel.')
    if len(raw) > 2_000_000:
        raise BusinessError('BAD_FILE', 'File quá lớn (tối đa 2 MB).')
    rows = _read_csv(raw)
    if not rows or [c.lower() for c in rows[0][:len(CSV_HEAD[kind])]] != [c.lower() for c in CSV_HEAD[kind]]:
        raise BusinessError('BAD_FILE', 'Dòng đầu file phải đúng tiêu đề: ' + ' | '.join(CSV_HEAD[kind]) + '. Hãy tải file mẫu ở nút Tải Excel.')
    changes, errors = [], []
    for n, row in enumerate(rows[1:], start=2):
        row = row + [''] * (len(CSV_HEAD[kind]) - len(row))
        try:
            change = _plan_row(session, kind, row)
        except BusinessError as exc:
            errors.append(f'Dòng {n}: {exc.message}')
            continue
        if change:
            changes.append(change)
    return dict(kind=kind, changes=changes, errors=errors)


def _plan_row(session, kind: str, row: list[str]) -> dict | None:
    if kind == 'hang':
        p = session.get(Product, row[0].upper())
        if not p:
            raise BusinessError('NOT_FOUND', f'không có mã hàng {row[0]}.')
        price = parse_money(row[3], 'Giá', required=True)
        return None if price == p.sale_price else dict(key=p.code, label=f'{p.code} {p.name}', old=p.sale_price, new=price)
    if kind == 'dich-vu':
        s = session.scalar(select(PriceService).where(PriceService.kind == 'PHI', func.lower(PriceService.name) == row[0].lower()))
        typ = _service_type(row[4] if len(row) > 4 else '') or (_type_of(s) if s else 'PHI' if looks_like_fee(row[0]) else 'DV')
        price = parse_money(row[2], 'Giá', required=typ != 'MODEL') or 0
        months = parse_months(row[3], 'Bảo hành')
        old = (s.price, s.warranty_months, _type_of(s)) if s else None
        label = row[0] + ('' if s else ' (mới)') + ('' if s and _type_of(s) == typ else f' · {dict(PHI="Phụ phí", DV="Dịch vụ", MODEL="Dịch vụ theo model")[typ]}')
        return None if old == (price, months, typ) else dict(key=row[0], label=label, old=s.price if s else None,
                                                             new=price, unit=row[1] or 'lần', months=months, type=typ)
    s = session.scalar(select(PriceService).where(PriceService.kind == 'GOI', func.lower(PriceService.name) == row[0].lower())) or \
        session.scalar(select(PriceService).where(PriceService.kind == 'PHI', PriceService.by_model.is_(True),
                                                  func.lower(PriceService.name) == row[0].lower()))
    if not s:
        raise BusinessError('NOT_FOUND', f'chưa có gói hay dịch vụ theo model "{row[0]}", thêm dịch vụ trên app trước.')
    if s.kind == 'PHI' and (row[2].strip() not in ('', '1') or row[4].strip()):
        raise BusinessError('BAD_LEVEL', f'"{s.name}" là dịch vụ theo model: cột Loại giá ghi 1 hoặc để trống, không có giá chính hãng.')
    g = session.scalar(select(RepairGroup).where(func.lower(RepairGroup.name) == row[1].lower()))
    m = None if g else find_model(session, row[1])
    if not g and not m:
        raise BusinessError('NOT_FOUND', f'"{row[1]}" không phải nhóm máy hay model trong danh mục.')
    lv = 1 if s.kind == 'PHI' else parse_level(row[2])
    price = parse_money(row[3], 'Giá', required=True)
    genuine = parse_money(row[4], 'Giá chính hãng')
    months = parse_months(row[5], 'Bảo hành')
    cond = RepairPrice.group_id == g.id if g else RepairPrice.model_id == m.id
    cur = session.scalar(select(RepairPrice).where(RepairPrice.service_id == s.id, cond, RepairPrice.level == lv))
    if cur and (cur.price, cur.price_genuine, cur.warranty_months) == (price, genuine or None, months):
        return None
    return dict(key=f'{s.id}|{"g" if g else "m"}{(g or m).id}|{lv}', label=f'{s.name} · {(g or m).name}' + (f' · {LEVELS[lv].lower()}' if s.kind == 'GOI' else ''),
                old=cur.price if cur else None, new=price, genuine=genuine or None, months=months)


def parse_level(raw) -> int:
    """Cột Loại giá file gói sửa: Tại cửa hàng / Cửa hàng / 1 → 1; Tận nơi / 2 → 2."""
    text = ' '.join(fold(raw).split())
    if text in ('1', 'cua hang', 'tai cua hang'):
        return 1
    if text in ('2', 'tan noi'):
        return 2
    raise BusinessError('BAD_LEVEL', 'cột Loại giá ghi "Tại cửa hàng" hoặc "Tận nơi".')


def apply_import(session, user, tab: str, raw: bytes) -> int:
    """Ghi các thay đổi đã xem trước. File có dòng lỗi thì không ghi gì."""
    require_edit(user)
    plan = plan_import(session, tab, raw)
    if plan['errors']:
        raise BusinessError('IMPORT_ERRORS', 'File còn dòng lỗi, sửa file rồi tải lại: ' + '; '.join(plan['errors'][:5]))
    kind = plan['kind']
    for c in plan['changes']:
        if kind == 'hang':
            p = session.get(Product, c['key'])
            before = dict(name=p.name, sale_price=p.sale_price)
            p.sale_price = c['new']
            audit.record(session, user, 'product.price', 'product', p.code, before, dict(name=p.name, sale_price=p.sale_price), reason='Nhập Excel bảng giá')
        elif kind == 'dich-vu':
            s = session.scalar(select(PriceService).where(PriceService.kind == 'PHI', func.lower(PriceService.name) == c['key'].lower()))
            before = _service_snapshot(s) if s else None
            if not s:
                s = PriceService(kind='PHI', name=_text(c['key'], 160), search_text=fold(c['key']))
                session.add(s)
            s.price, s.unit, s.warranty_months = c['new'], _text(c['unit'], 32) or 'lần', c['months']
            s.is_fee, s.by_model = c['type'] == 'PHI', c['type'] == 'MODEL'
            s.updated_by, s.updated_at = user.id, datetime.now(UTC)
            session.flush()
            audit.record(session, user, 'price_service.update' if before else 'price_service.create', 'price_service', str(s.id),
                         before, _service_snapshot(s), reason='Nhập Excel bảng giá')
        else:
            sid, target, lv = c['key'].split('|')
            s = session.get(PriceService, int(sid))
            gid = int(target[1:]) if target[0] == 'g' else None
            mid = int(target[1:]) if target[0] == 'm' else None
            cond = RepairPrice.group_id == gid if gid else RepairPrice.model_id == mid
            levels = {r.level: (r.price, r.price_genuine, r.warranty_months)
                      for r in session.scalars(select(RepairPrice).where(RepairPrice.service_id == s.id, cond))}
            levels[int(lv)] = (c['new'], c['genuine'], c['months'])
            label = session.get(RepairGroup, gid).name if gid else session.get(RepairModel, mid).name
            _apply_levels(session, user, s, levels, group_id=gid, model_id=mid, label=label)
    session.commit()
    return len(plan['changes'])
