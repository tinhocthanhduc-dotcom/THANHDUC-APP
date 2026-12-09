"""C2 Sổ quy tắc kinh doanh (TUẤN duyệt mẫu 09/12/2026).

Một chỗ ghi mọi luật đang chạy: giá trị, áp dụng từ ngày nào, nguồn. Hai loại nguồn:
- cấu hình: đọc thẳng từ bảng (quy tắc hoa hồng, hạn mức duyệt, mục tiêu KPI) và từ Settings (giờ làm...) nên sổ tự đổi theo;
- trong code: danh sách CODE_RULES dưới đây. Đổi luật trong code thì sửa dòng ở đây cùng lúc (tests/test_so_quy_tac.py kiểm).

TUẤN chốt 09/12/2026: nhân viên xem luật của vai trò mình (Quy tắc của tôi); đổi tiền/hoa hồng/KPI mặc định áp
từ ngày 1 tháng sau (anh chọn được ngày khác); luật đổi lần 2 trong 30 ngày chỉ hiện ⚠, không bắt ghi lý do.
Chỉ đọc: trang này không đổi luật nào.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from . import approval_limits
from .config import get_settings
from .errors import BusinessError
from .models import AuditLog, CommissionRule, KpiTarget, User
from .security import has_role

VN = ZoneInfo('Asia/Ho_Chi_Minh')
NEW_DAYS = 14          # chữ MỚI trên dòng luật đổi trong 14 ngày
WARN_WINDOW = 30       # đổi từ 2 lần trong 30 ngày → ⚠
STAFF_ROLES = ('technician', 'sales', 'dispatcher', 'reception', 'warehouse', 'finance')
ALL = STAFF_ROLES

CHAPTERS = (
    ('gio', 'Giờ làm và chấm công'),
    ('tien', 'Tiền, báo thu, công nợ'),
    ('dv', 'Dịch vụ, bảo hành'),
    ('luong', 'Hoa hồng, KPI, lương'),
    ('kho', 'Kho và vật tư'),
    ('duyet', 'Duyệt và hạn mức'),
    ('ai', 'Nhân viên AI và tự động'),
)
CHAPTER_KEYS = tuple(k for k, _ in CHAPTERS)
SOURCES = {'app': 'trong app', 'quy_trinh': 'quy trình', 'cau_hinh': 'cấu hình'}


@dataclass(frozen=True)
class Rule:
    key: str
    chapter: str
    title: str
    value: str                      # chữ hiện trong sổ; '{...}' thay bằng giá trị Settings lúc xem
    since: date
    roles: tuple = ()               # vai trò nhân viên thấy trong "Quy tắc của tôi" (giám đốc thấy hết)
    source: str = 'app'
    history: tuple = field(default=())  # ((ngày, cũ, mới), ...) theo thứ tự thời gian
    edit: str = ''                  # trang sửa (nếu có)


def _hm(t) -> str:
    return f'{t.hour}:{t.minute:02d}'


def _settings_values() -> dict:
    s = get_settings()
    days = sorted(s.work_days)
    span = 'T2–CN' if days == [0, 1, 2, 3, 4, 5, 6] else ('T2–T7' if days == [0, 1, 2, 3, 4, 5] else
                                                         ', '.join(('T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN')[d] for d in days))
    return dict(gio_lam=f'{_hm(s.work_start)}–{_hm(s.lunch_start)}, {_hm(s.lunch_end)}–{_hm(s.work_end)}, {span}',
                ra_ca=f'{_hm(s.work_end)} hoặc giờ xong việc cuối, trễ nhất {_hm(s.auto_out_time)}',
                tre=f'{s.late_grace_minutes} phút', hh_tu=s.commission_start.strftime('%d/%m/%Y'))


# Luật viết trong code / quy trình đã chốt. Ngày = ngày anh chốt (theo nhật ký dự án).
CODE_RULES = (
    # 1 · Giờ làm
    Rule('gio_lam', 'gio', 'Giờ làm', '{gio_lam}', date(2026, 10, 25), ALL, edit=''),
    Rule('tu_ra_ca', 'gio', 'Tự ra ca khi quên', '{ra_ca}', date(2026, 10, 27), ALL),
    Rule('di_tre', 'gio', 'Vào ca trễ được tính đúng giờ trong', '{tre}', date(2026, 10, 25), ALL),
    Rule('cong_chuan', 'gio', 'Công chuẩn tháng', '26 ngày (sửa riêng từng người ở Hồ sơ nhân viên)', date(2026, 10, 25), ALL,
         edit='/nhan-su'),
    Rule('cham_2_lan', 'gio', 'Chấm công mỗi ngày', '2 lần: Vào ca, Ra ca', date(2026, 10, 25), ALL),
    # 2 · Tiền
    Rule('bao_thu_giam_no', 'tien', 'Chỉ báo thu mới giảm nợ khách', 'Phiếu thu chi không giảm nợ khách', date(2026, 10, 26),
         ('finance', 'sales')),
    Rule('han_muc_no', 'tien', 'Vượt hạn mức nợ khách', 'Chỉ cảnh báo, không chặn', date(2026, 10, 26), ('finance', 'sales')),
    Rule('nop_tien', 'tien', 'Thợ nộp tiền mặt, kế toán xác nhận', 'Trước 17:30 mỗi ngày', date(2026, 11, 18),
         ('technician', 'finance'), source='quy_trinh'),
    Rule('bao_thu_24h', 'tien', 'Báo thu chờ xác nhận quá 24 giờ', 'Lên dòng 3 tin 5 số sáng + ô Tổng quan', date(2026, 12, 9),
         ('finance',)),
    Rule('chot_so', 'tien', 'Ngày chưa chốt sổ', 'Nhắc các ngày làm việc trong 14 ngày gần nhất chưa chốt', date(2026, 12, 9),
         ('finance',)),
    Rule('nhac_no_thu_hai', 'tien', 'Nhắc công nợ khách', 'Sáng thứ Hai qua Zalo', date(2026, 11, 5), ('finance', 'sales')),
    # 3 · Dịch vụ
    Rule('bao_hanh', 'dv', 'Bảo hành mặc định', 'Sửa 1 tháng · máy mới 12 · máy cũ 3 · mực 0', date(2026, 11, 3),
         ('technician', 'dispatcher', 'sales')),
    Rule('giao_can_hen', 'dv', 'Giao thợ phải có giờ hẹn', 'Có hẹn mới giao (trừ phiếu tại quầy, xưởng, thợ tự tạo)',
         date(2026, 12, 9), ('dispatcher', 'technician')),
    Rule('dung_hen', 'dv', 'Đúng hẹn', 'Tới trước hết buổi: Sáng ≤ 11:30, Chiều ≤ 17:30; giờ cụ thể +30 phút', date(2026, 12, 9),
         ('technician', 'dispatcher'), history=((date(2026, 12, 9), 'đầu buổi + 30 phút', 'tới trước hết buổi'),)),
    Rule('muc_hop', 'dv', 'Mực định kỳ hoàn thành', 'Ghi hộp mực đã dùng, hoặc chọn lý do không dùng', date(2026, 12, 9),
         ('technician',)),
    Rule('tu_nhan', 'dv', 'Thợ tự nhận phiếu', 'Trong 30 phút sau khi phiếu lên; quá giờ Điều phối AI giao', date(2026, 11, 15),
         ('technician', 'dispatcher')),
    Rule('tho_tao_phieu', 'dv', 'Thợ tự tạo phiếu phát sinh', 'Có, tự xác nhận (không chờ điều phối)', date(2026, 12, 8),
         ('technician', 'dispatcher'),
         history=((date(2026, 12, 5), 'không có', 'có, điều phối xác nhận'),
                  (date(2026, 12, 8), 'điều phối xác nhận', 'tự xác nhận'))),
    # 4 · Lương (phần cấu hình đọc từ bảng hoa hồng/KPI)
    Rule('hh_tu', 'luong', 'Tính hoa hồng cho phiếu/đơn từ', '{hh_tu}', date(2026, 11, 1), ('technician', 'sales')),
    Rule('tk_phu', 'luong', 'Tài khoản phụ (_KT)', 'HH, KPI, lương gộp về người chính; tài khoản phụ của giám đốc không tính',
         date(2026, 12, 8), ('technician',)),
    Rule('soat_luong', 'luong', 'Soát lương', 'Ngày 28 hằng tháng, Nhân sự AI báo các chỗ cấu hình lạ', date(2026, 11, 15),
         ('finance',)),
    Rule('doi_giua_thang', 'luong', 'Đổi hoa hồng / KPI / hạn mức giữa tháng', 'Mặc định áp từ ngày 1 tháng sau',
         date(2026, 12, 9), ('finance',)),
    # 5 · Kho
    Rule('ton_co_phieu', 'kho', 'Thay đổi tồn kho', 'Chỉ qua phiếu; không sửa tồn trực tiếp', date(2026, 10, 25),
         ('warehouse', 'technician')),
    Rule('vat_tu_gia_von', 'kho', 'Vật tư thợ dùng', 'Tính theo giá vốn', date(2026, 10, 26), ('warehouse', 'technician')),
    Rule('sx_dinh_muc', 'kho', 'Sản xuất hoàn thành', 'Có định mức thì phải ghi vật tư (Điền theo định mức)', date(2026, 12, 9),
         ('warehouse', 'technician')),
    Rule('sl_nguyen', 'kho', 'Số lượng trên đơn', 'Số nguyên', date(2026, 10, 26), ('sales', 'warehouse')),
    # 6 · Duyệt (phần hạn mức đọc từ bảng)
    Rule('gia_ban_gd', 'duyet', 'Sửa giá bán mã hàng', 'Chỉ giám đốc', date(2026, 11, 16), ('sales', 'warehouse', 'dispatcher')),
    Rule('duoi_gia_von', 'duyet', 'Bán dưới giá vốn', 'Phải ghi lý do khi chốt', date(2026, 11, 11), ('sales',)),
    Rule('khong_tu_duyet', 'duyet', 'Không ai duyệt phiếu của chính mình', 'Trừ kế toán tự xác nhận báo thu trong hạn mức',
         date(2026, 11, 11), ('finance',)),
    # 7 · AI
    Rule('dieu_phoi_ai', 'ai', 'Điều phối AI tự giao', 'Mực định kỳ + Sửa tại chỗ thường, sau 30 phút chưa ai nhận; bỏ qua phiếu chưa có hẹn',
         date(2026, 12, 9), ('dispatcher',), history=((date(2026, 12, 9), 'giao cả phiếu chưa hẹn', 'bỏ qua phiếu chưa hẹn'),)),
    Rule('dot_tu_chot', 'ai', 'Dot tự chốt đơn / tự giao thợ', 'Tắt, chỉ tạo nháp (đến khi chạy 2 tuần ổn)', date(2026, 12, 8), (),
         source='quy_trinh'),
    Rule('tu_cap_nhat', 'ai', 'Máy chủ tự cập nhật bản mới', '18:00–22:30 mỗi ngày', date(2026, 12, 8), (),
         history=((date(2026, 12, 8), 'không tự cập nhật', '11:45–13:15 và 18:00–22:30'),
                  (date(2026, 12, 8), '11:45–13:15 và 18:00–22:30', '18:00–22:30'))),
)
BY_KEY = {r.key: r for r in CODE_RULES}

# Hạn mức duyệt: chương và ai thấy.
LIMIT_ROLES = {'BO_SUNG': ('finance',), 'NGHI': ('finance',), 'TAM_UNG': ('finance',), 'HUY_HANG': ('finance', 'warehouse'),
               'CHI_PHI': ('finance',), 'TU_XAC_NHAN': ('finance',)}
LIMIT_CHAPTER = {'TU_XAC_NHAN': 'tien'}
KIND_LABELS = {'SAN_XUAT': 'Sản xuất', 'GIAO_DON': 'Giao đơn bán', 'CHUYEN_MAY': 'Chuyến nhận/trả máy', 'SUA_TAI_CHO': 'Sửa tại chỗ',
               'MANG_VE': 'Mang về', 'BAO_HANH': 'Bảo hành', 'MUC_DINH_KY': 'Mực định kỳ'}


def today() -> date:
    return datetime.now(VN).date()


def _money(v) -> str:
    return f'{int(v):,}'.replace(',', '.') + ' đ'


def limit_text(key, value) -> str:
    value = int(value)
    if value <= 0:
        return 'Không giao (giám đốc duyệt)'
    if key == 'BO_SUNG':
        return 'Kế toán duyệt mọi phiếu'
    if key == 'NGHI':
        return f'Kế toán duyệt tới {value} ngày'
    return 'Kế toán duyệt tới ' + _money(value)


def commission_text(r) -> str:
    pct = f'{Decimal(r.pct).normalize():f}'.replace('.', ',')
    if r.target == 'KINH_DOANH':
        return pct + '% lãi gộp'
    if r.service_kind in ('SAN_XUAT', 'GIAO_DON', 'CHUYEN_MAY'):
        unit = {'SAN_XUAT': 'mỗi sản phẩm', 'GIAO_DON': 'mỗi lần giao'}.get(r.service_kind, 'mỗi chuyến')
        return _money(r.fixed_amount) + ' ' + unit if r.fixed_amount else 'Không tính'
    parts = ([pct + '% tiền công'] if r.pct else []) + ([_money(r.fixed_amount) + '/phiếu'] if r.fixed_amount else [])
    return ' + '.join(parts) or 'Không tính'


def commission_title(r, name) -> str:
    who = 'Kinh doanh' if r.target == 'KINH_DOANH' else 'Thợ'
    kind = KIND_LABELS.get(r.service_kind, 'mặc định') if r.target == 'THO' else 'đơn bán'
    return f'Hoa hồng {who} · {kind}' + (f' · riêng {name}' if name else '')


def commission_key(r) -> str:
    return f'hh:{r.target}:{r.user_id or 0}:{r.service_kind or ""}'


def _visible(user, roles, owner_id=None) -> bool:
    if has_role(user, 'director'):
        return True
    if owner_id is not None:
        return owner_id == user.id or owner_id == getattr(user, 'main_user_id', None)
    return any(r in user.roles for r in roles)


def _row(key, chapter, title, value, since, source, roles, day, edit='', owner_id=None):
    return dict(key=key, chapter=chapter, title=title, value=value, since=since, source=source, source_label=SOURCES[source],
                roles=roles, owner_id=owner_id, edit=edit, new=since is not None and day - timedelta(days=NEW_DAYS) <= since <= day)


def _config_rows(session, day):
    rows = []
    names = dict(session.execute(select(User.id, User.full_name)).all())
    live = list(session.scalars(select(CommissionRule).where(CommissionRule.replaced_at.is_(None))
                                .order_by(CommissionRule.target, CommissionRule.user_id.nulls_first(),
                                          CommissionRule.service_kind.nulls_first(), CommissionRule.effective_from)))
    current = {}
    for r in live:
        if r.effective_from <= day:
            current[commission_key(r)] = r  # bản mới nhất đã tới ngày
    for r in current.values():
        roles = ('sales',) if r.target == 'KINH_DOANH' else ('technician',)
        rows.append(_row(commission_key(r), 'luong', commission_title(r, names.get(r.user_id)), commission_text(r), r.effective_from,
                         'cau_hinh', roles, day, '/hoa-hong/quy-tac', owner_id=r.user_id))
    table = approval_limits.limits(session, day)
    since = {k: (u.astimezone(VN).date() if u else None) for k, u in session.execute(
        select(approval_limits.ApprovalLimit.key, approval_limits.ApprovalLimit.updated_at))}
    for key in approval_limits.KEYS:
        rows.append(_row('hm:' + key, LIMIT_CHAPTER.get(key, 'duyet'), approval_limits.LABELS[key], limit_text(key, table[key]),
                         since.get(key), 'cau_hinh', LIMIT_ROLES[key], day, '/han-muc-duyet'))
    month = day.replace(day=1)
    count = session.scalar(select(func.count()).select_from(KpiTarget).where(KpiTarget.month == month)) or 0
    rows.append(_row('kpi', 'luong', f'Mục tiêu KPI tháng {month:%m/%Y}', f'{count} mục tiêu đã đặt' if count else 'Chưa đặt',
                     None, 'cau_hinh', ('technician', 'sales', 'dispatcher', 'warehouse', 'finance'), day, '/kpi/muc-tieu'))
    return rows


def _code_rows(day):
    values = _settings_values()
    return [_row(r.key, r.chapter, r.title, r.value.format(**values), r.since, r.source, r.roles, day, r.edit) for r in CODE_RULES]


def current(session, user) -> list[dict]:
    """Chương → dòng luật đang áp dụng mà người xem được thấy."""
    if not user.active:
        raise BusinessError('FORBIDDEN', 'Tài khoản đã khóa.', status=403)
    day = today()
    rows = [r for r in _code_rows(day) + _config_rows(session, day) if _visible(user, r['roles'], r['owner_id'])]
    if not has_role(user, 'director'):
        rows = [r for r in rows if r['roles'] or r['owner_id'] is not None]
    keys = changed_keys(safe_history(session, user))
    for r in rows:
        r['warn'] = r['key'] in keys
    out = []
    for key, label in CHAPTERS:
        items = [r for r in rows if r['chapter'] == key]
        if items:
            out.append(dict(key=key, label=label, rows=items))
    return out


def upcoming(session, user) -> list[dict]:
    """Luật đã đặt nhưng chưa tới ngày: hoa hồng effective_from > hôm nay, hạn mức chờ áp."""
    day = today()
    names = dict(session.execute(select(User.id, User.full_name)).all())
    out = []
    for r in session.scalars(select(CommissionRule).where(CommissionRule.replaced_at.is_(None), CommissionRule.effective_from > day)
                             .order_by(CommissionRule.effective_from, CommissionRule.id)):
        roles = ('sales',) if r.target == 'KINH_DOANH' else ('technician',)
        if _visible(user, roles, r.user_id):
            out.append(dict(since=r.effective_from, title=commission_title(r, names.get(r.user_id)), value=commission_text(r),
                            edit='/hoa-hong/quy-tac'))
    for p in approval_limits.pending(session):
        if _visible(user, LIMIT_ROLES[p['key']]):
            out.append(dict(since=p['since'], title=p['label'], value=f"{limit_text(p['key'], p['value'])} → {limit_text(p['key'], p['new'])}",
                            edit='/han-muc-duyet'))
    return sorted(out, key=lambda x: x['since'])


def history(session, user) -> list[dict]:
    """Lịch sử đổi luật, mới nhất trước: danh sách trong code + hoa hồng thay bản + nhật ký hạn mức duyệt."""
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc xem lịch sử thay đổi.', status=403)
    names = dict(session.execute(select(User.id, User.full_name)).all())
    out = []
    for r in CODE_RULES:
        for day, old, new in r.history:
            out.append(dict(day=day, key=r.key, title=r.title, old=old, new=new, who='Anh'))
    rules = {r.id: r for r in session.scalars(select(CommissionRule))}
    for r in rules.values():
        prev = rules.get(r.replaces_id) if r.replaces_id else None
        if prev is None and r.replaces_id is None:
            same = [x for x in rules.values() if x.id != r.id and commission_key(x) == commission_key(r) and x.effective_from < r.effective_from]
            prev = max(same, key=lambda x: (x.effective_from, x.id)) if same else None
        old = commission_text(prev) if prev is not None else 'chưa có'
        new = commission_text(r)
        if old == new:
            continue
        out.append(dict(day=r.effective_from, key=commission_key(r), title=commission_title(r, names.get(r.user_id)), old=old, new=new,
                        who=names.get(r.created_by, '—'), reason=r.reason))
    for log in session.scalars(select(AuditLog).where(AuditLog.action == 'approval_limits.save').order_by(AuditLog.at)):
        before, after = log.before or {}, log.after or {}
        try:
            day = date.fromisoformat(after.get('effective_from')) if after.get('effective_from') else log.at.astimezone(VN).date()
        except (TypeError, ValueError):
            day = log.at.astimezone(VN).date()
        for key in approval_limits.KEYS:
            if key in after and key in before and int(after[key]) != int(before[key]):
                out.append(dict(day=day, key='hm:' + key, title=approval_limits.LABELS[key], old=limit_text(key, before[key]),
                                new=limit_text(key, after[key]), who=names.get(log.user_id, '—')))
    out.sort(key=lambda x: x['day'], reverse=True)
    warn = changed_keys(out)
    for x in out:
        x['warn'] = x['key'] in warn
    return out


def changed_keys(items) -> set:
    """Luật đổi từ 2 lần trong 30 ngày (TUẤN 09/12/2026: chỉ hiện ⚠, không chặn)."""
    by = {}
    for x in items:
        by.setdefault(x['key'], []).append(x['day'])
    out = set()
    for key, days in by.items():
        days = sorted(days)
        if any((b - a).days <= WARN_WINDOW for a, b in zip(days, days[1:])):
            out.add(key)
    return out


def safe_history(session, user) -> list[dict]:
    return history(session, user) if has_role(user, 'director') else []
