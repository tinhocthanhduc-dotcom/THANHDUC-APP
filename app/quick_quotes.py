"""Báo giá nhanh HG (TUẤN duyệt mẫu B1 14/11/2026, đợt 2 quy trình báo giá sửa chữa).

Khách hỏi giá qua Zalo/điện thoại khi chưa gửi máy. Nhân viên chọn model, hiện tượng, sửa ở đâu:
- (Từ 23/12/2026) App hiện các dịch vụ khớp hiện tượng, ô giá Tại cửa hàng / Tận nơi / Chính hãng theo nơi sửa; giá gồm VAT lấy thẳng
  từ bảng giá chung (price_book.lookup: model ghi đè → giá nhóm). Không có giá thì "Cần kỹ thuật xác nhận", không đoán.
- Các dịch vụ thay thế nhau tùy nguyên nhân, không cộng lại. Tin gửi khách không có linh kiện.
- Tận nơi: thêm phụ phí có chữ "tận nơi". Phí kiểm tra (dịch vụ có chữ "kiểm tra") luôn ghi trong tin.
- Lưu ảnh chụp giá lúc báo (lines, text); bảng giá đổi sau không làm sai tin đã gửi.
- Khách đồng ý: Chuyển thành phiếu nhận máy (quầy) hoặc Hẹn thợ tới (nhận đơn dịch vụ), điền sẵn, không nhập lại.
- Không trừ kho, không tạo nợ, không gửi tự động: người làm bấm Sao chép hoặc Gửi Zalo công ty.
Bản 2 (TUẤN duyệt mẫu HG1–HG3 14/11/2026): lưới ô cấp 1/2/3/chính hãng bật/tắt; giám đốc sửa giá ô (giữ giá bảng);
hạng mục ngoài bảng giá; tin ghi khoảng hoặc từng cấp + link /hg/{mã}; sửa phiếu giữ số HG; bản in A4.
Bản 3 đợt 1 (TUẤN duyệt mẫu 22/12/2026): sửa từng dòng (tên in, mô tả, bảo hành, thứ tự, bỏ dòng), phụ phí/phí kiểm tra
sửa tên, giá (giám đốc) hoặc bỏ; ghi chú in trên báo giá; tin Zalo đã sửa tay giữ nguyên khi mở Sửa phiếu.
"""
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import audit, doc_numbers
from . import price_book as pb
from .errors import BusinessError
from .vat import current as vat_now
from .models import Customer, PriceService, QuickQuote, RepairGroup, RepairPrice, RepairSymptom, ServiceTicket, User
from .security import has_role
from .service_sla import TZ
from .text import fold

ROLES = ('sales', 'dispatcher', 'reception')
PREFIX = 'HG'
PLACES = {'CUA_HANG': 'Tại cửa hàng', 'TAN_NOI': 'Tận nơi'}
STATUSES = {'MOI': 'Chờ khách trả lời', 'DA_GUI': 'Đã gửi khách', 'CHUYEN_PHIEU': 'Đã chuyển phiếu', 'KHONG_SUA': 'Khách không sửa'}
VIEWS = {'cho': ('Chờ khách', ('MOI', 'DA_GUI')), 'chuyen': ('Đã chuyển phiếu', ('CHUYEN_PHIEU',)), 'khong': ('Không sửa', ('KHONG_SUA',))}
OPEN = ('MOI', 'DA_GUI')
MAX_TEXT = 2000
MAX_SYMPTOMS = 8
VERIFY = 'Cần kỹ thuật xác nhận'


def _now():
    return datetime.now(TZ)


def money(value) -> str:
    return f'{int(value or 0):,}'.replace(',', '.')


def can_use(user: User) -> bool:
    return bool(user and user.active and has_role(user, *ROLES))


def require(user: User):
    if not can_use(user):
        raise BusinessError('FORBIDDEN', 'Báo giá nhanh dành cho kinh doanh, điều phối, lễ tân và giám đốc.', status=403)


# ---------- tính giá ----------

def symptom_names(session: Session, model=None) -> list[str]:
    """Các hiện tượng đang dùng, áp được cho nhóm máy của model (hiện tượng không gắn nhóm áp mọi nhóm)."""
    stmt = select(RepairSymptom.name, RepairSymptom.group_id).join(PriceService, PriceService.id == RepairSymptom.service_id) \
        .where(RepairSymptom.active.is_(True), PriceService.active.is_(True))
    names = {}
    for name, gid in session.execute(stmt).all():
        if model is None or gid is None or gid == model.group_id:
            names.setdefault(name.lower(), name)
    return sorted(names.values(), key=lambda n: fold(n))


def _fee(session: Session, *words) -> list[PriceService]:
    return [s for s in pb.services(session, 'PHI', active_only=True) if any(w in fold(s.name) for w in words)]


def _trip_fees(session: Session) -> list[PriceService]:
    """Phụ phí đi lại khi sửa tận nơi. Từ 23/12/2026 giá Tận nơi đã gồm đi lại nội thành nên chỉ còn phụ phí ngoài nội thành
    (vd "Phụ phí tận nơi ngoại thành"); phụ phí có chữ "nội thành" không tự cộng nữa."""
    return [s for s in _fee(session, 'tan noi') if 'noi thanh' not in fold(s.name)]


# TUẤN 23/12/2026: bỏ 3 cấp, giá gói theo 2 loại. Ô '1' = Tại cửa hàng, '2' = Tận nơi, 'CH' = linh kiện chính hãng
# theo nơi sửa của phiếu. Phiếu lưu trước đó (dòng không có khóa 'loai') vẫn hiện nhãn cấp cũ: xem labels(row).
LEVEL_KEYS = ('1', '2', 'CH')
LEVEL_NAMES = {'1': 'tại cửa hàng', '2': 'tận nơi', 'CH': 'chính hãng'}
LEVEL_SHORT = {'1': 'Tại cửa hàng', '2': 'Tận nơi', 'CH': 'Chính hãng'}
LEVEL_HINT = {'1': 'khách mang máy tới', '2': 'gồm công thợ, nhận/trả máy', 'CH': 'LK hãng'}
LEGACY_KEYS = ('1', '2', '3', 'CH')
LEGACY_NAMES = {'1': 'cấp 1', '2': 'cấp 2', '3': 'cấp 3', 'CH': 'chính hãng'}
LEGACY_SHORT = {'1': 'Cấp 1', '2': 'Cấp 2', '3': 'Cấp 3', 'CH': 'Chính hãng'}
LEGACY_HINT = {'1': 'Nhẹ', '2': 'Trung bình', '3': 'Nặng', 'CH': 'LK hãng · cấp 2'}
PLACE_KEY = {'CUA_HANG': '1', 'TAN_NOI': '2'}
MODES = {'KHOANG': 'Khoảng giá (từ – đến)', 'CAP': 'Từng loại giá'}


def is_legacy(row) -> bool:
    """Phiếu lưu khi còn 3 cấp: có dòng dịch vụ có lưới ô nhưng không đánh dấu 'loai'."""
    return any(ln.get('cells') and not ln.get('loai') and not ln.get('fee') for ln in (row.lines or []))


def labels(row=None) -> dict:
    """Khóa + nhãn ô giá để hiện/in một phiếu (phiếu cũ giữ nhãn cấp cũ)."""
    if row is not None and is_legacy(row):
        return dict(level_keys=LEGACY_KEYS, level_short=LEGACY_SHORT, level_hint=LEGACY_HINT)
    return dict(level_keys=LEVEL_KEYS, level_short=LEVEL_SHORT, level_hint=LEVEL_HINT)
MAX_CUSTOM = 5
MAX_PRICE = 500_000_000
MAX_LABEL = 200
MAX_DESC = 300
MAX_PRINT_NOTE = 1000
VALID_DAYS = 7
MAX_MACHINES = 6
MAX_QTY = 50


def _int(text) -> int | None:
    digits = ''.join(ch for ch in str(text or '') if ch.isdigit())
    return int(digits[:12]) if digits else None


def parse_options(form) -> dict:
    """Lựa chọn trên lưới cấp (mẫu HG2 duyệt 14/11/2026): ô cấp bật/tắt, giá giám đốc sửa, hạng mục ngoài bảng giá."""
    getlist = form.getlist if hasattr(form, 'getlist') else (lambda k: form.get(k) if isinstance(form.get(k), list) else ([form[k]] if k in form else []))
    seen = {_int(v) for v in getlist('cap_sid')} - {None}
    picks = {sid: set() for sid in seen}
    for v in getlist('cap'):
        sid, _, lv = str(v).partition(':')
        sid = _int(sid)
        if sid in picks and lv in LEVEL_KEYS:
            picks[sid].add(lv)
    overrides = {}
    for key in (form.keys() if hasattr(form, 'keys') else []):
        if str(key).startswith('gia_'):
            parts = str(key).split('_')
            if len(parts) == 3 and _int(parts[1]) is not None and parts[2] in LEVEL_KEYS:
                val = _int(form.get(key))
                if val is not None:
                    overrides[(_int(parts[1]), parts[2])] = val
    names, prices, months = getlist('hm_ten'), getlist('hm_gia'), getlist('hm_bh')
    customs = []
    for i, name in enumerate(names[:20]):
        name = ' '.join(str(name or '').split())[:200]
        price = _int(prices[i]) if i < len(prices) else None
        warranty = _int(months[i]) if i < len(months) else None
        if name or price:
            customs.append(dict(name=name, price=price, warranty=warranty or 0))
    descs = getlist('hm_mt')
    for i, c in enumerate(customs):
        c['desc'] = ' '.join(str(descs[i] or '').split())[:MAX_DESC] if i < len(descs) else ''
    mode = str(form.get('cach', '') or 'KHOANG')
    return dict(picks=picks if seen else None, overrides=overrides, customs=customs, mode=mode if mode in MODES else 'KHOANG',
                edits=parse_edits(form))


def _text(form, key, limit) -> str:
    return ' '.join(str(form.get(key, '') or '').split())[:limit]


def parse_edits(form) -> dict:
    """Bản 3 đợt 1: sửa từng dòng dịch vụ (ten_/mt_/bh_/an_{sid}), thứ tự = thứ tự cap_sid trên màn,
    phí (phi_id; pten_/pgia_/pan_{id}). Chỉ giữ chỗ khác mặc định; compute kiểm tra lại với bảng giá."""
    getlist = form.getlist if hasattr(form, 'getlist') else (lambda k: form.get(k) if isinstance(form.get(k), list) else ([form[k]] if k in form else []))
    order, lines, fees = [], {}, {}
    for v in getlist('cap_sid'):
        sid = _int(v)
        if sid is None or sid in order:
            continue
        order.append(sid)
        e = dict(label=_text(form, f'ten_{sid}', MAX_LABEL), desc=_text(form, f'mt_{sid}', MAX_DESC),
                 bh=_int(form.get(f'bh_{sid}')), hidden=str(form.get(f'an_{sid}', '')) == '1')
        if e['label'] or e['desc'] or e['bh'] is not None or e['hidden']:
            lines[sid] = e
    for v in getlist('phi_id'):
        fid = _int(v)
        if fid is None or fid in fees:
            continue
        fees[fid] = dict(name=_text(form, f'pten_{fid}', MAX_LABEL), price=_int(form.get(f'pgia_{fid}')),
                         hidden=str(form.get(f'pan_{fid}', '')) == '1')
    return dict(order=order, lines=lines, fees={k: v for k, v in fees.items() if v['name'] or v['price'] is not None or v['hidden']})


def check_customs(customs: list[dict]) -> list[dict]:
    if len(customs) > MAX_CUSTOM:
        raise BusinessError('BAD_ITEM', f'Tối đa {MAX_CUSTOM} hạng mục ngoài bảng giá.')
    out = []
    for c in customs:
        if len(c['name']) < 2:
            raise BusinessError('BAD_ITEM', 'Hạng mục ngoài bảng giá: nhập tên việc sửa.')
        if not c['price'] or c['price'] < 1000 or c['price'] > MAX_PRICE:
            raise BusinessError('BAD_ITEM', f'Hạng mục "{c["name"]}": nhập giá gồm VAT (từ 1.000đ).')
        if not 0 <= (c['warranty'] or 0) <= 36:
            raise BusinessError('BAD_ITEM', f'Hạng mục "{c["name"]}": bảo hành 0–36 tháng.')
        line = dict(custom=True, name=c['name'], price=c['price'], warranty=c['warranty'] or 0, ok=True,
                    low=c['price'], high=c['price'], levels=[], cells={}, reason='')
        if c.get('desc'):
            line['desc'] = c['desc']
        out.append(line)
    return out


def compute(session: Session, model_name: str, symptoms: list[str], place: str, picks: dict | None = None,
            overrides: dict | None = None, customs: list[dict] | None = None, edits: dict | None = None) -> dict:
    """Giá tham khảo cho các hiện tượng đã chọn. Mỗi dịch vụ một dòng với ô Tại cửa hàng / Tận nơi / Chính hãng có giá;
    mặc định bật ô đúng nơi sửa (TUẤN 23/12/2026: tận nơi đã gồm công thợ, nhận/trả máy nên không cộng phụ phí đi lại nội thành).
    picks {service_id: {'1','CH'..}} thay mặc định cho dịch vụ đã thấy, overrides {(service_id, ô): giá gồm VAT} là giá GĐ sửa."""
    model_name = ' '.join(str(model_name or '').split())[:160]
    place = place if place in PLACES else 'CUA_HANG'
    picks, overrides = picks or {}, overrides or {}
    edits = edits or {}
    line_edits, fee_edits = edits.get('lines') or {}, edits.get('fees') or {}
    chosen = []
    for s in symptoms[:MAX_SYMPTOMS]:
        s = ' '.join(str(s or '').split())[:200]
        if s and s.lower() not in [c.lower() for c in chosen]:
            chosen.append(s)
    model = pb.find_model(session, model_name)
    model = model if model and model.active else None
    group = session.get(RepairGroup, model.group_id) if model else None
    ranges = {}
    if chosen:
        rows = session.scalars(select(RepairSymptom).where(RepairSymptom.active.is_(True),
                                                           func.lower(RepairSymptom.name).in_([c.lower() for c in chosen]))
                               .order_by(RepairSymptom.id))
        for r in rows:
            if model is not None and r.group_id is not None and r.group_id != model.group_id:
                continue
            ranges.setdefault(r.service_id, True)
    lines, overridden = [], []
    own = int(PLACE_KEY[place])
    for sid in ranges:
        s = session.get(PriceService, sid)
        if s is None or s.kind != 'GOI' or not s.active:
            continue
        if model is not None and not session.scalar(select(RepairPrice.id).where(
                RepairPrice.service_id == sid, or_(RepairPrice.group_id == model.group_id, RepairPrice.model_id == model.id)).limit(1)):
            continue  # nhóm máy này không làm dịch vụ (cả 3 cấp trống, không giá riêng model): không hiện
        want = picks.get(sid)
        if want is None:
            want = {PLACE_KEY[place]}
        cells, reason = {}, ''
        for key in LEVEL_KEYS:
            r = pb.lookup(session, sid, model.name if model else model_name, own if key == 'CH' else int(key), genuine=key == 'CH')
            if not r['ok']:
                if key != 'CH' and int(key) == own:
                    reason = reason or r['reason']
                cells[key] = None
                continue
            base = r['price_vat']
            price = overrides.get((sid, key), base)
            if not 1000 <= price <= MAX_PRICE:
                raise BusinessError('BAD_PRICE', f'{s.name} {LEVEL_NAMES[key]}: giá phải từ 1.000đ.')
            if price != base:
                overridden.append((sid, key))
            cells[key] = dict(price=price, base=base, warranty=r['warranty'] or 0, on=key in want)
        e = line_edits.get(sid) or {}
        if e.get('bh') is not None:
            if not 0 <= e['bh'] <= 36:
                raise BusinessError('BAD_ITEM', f'{s.name}: bảo hành 0–36 tháng.')
            for c in cells.values():
                if c:
                    c['warranty'] = e['bh']
        on = [k for k in LEVEL_KEYS if cells[k] and cells[k]['on']]
        prices = [cells[k]['price'] for k in on]
        label = (e.get('label') or '').strip()
        line = dict(service_id=sid, name=label if len(label) >= 2 else s.name, base_name=s.name, desc=e.get('desc') or '',
                    bh=e.get('bh'), hidden=bool(e.get('hidden')), sort=s.sort, cells=cells, levels=[int(k) for k in on if k != 'CH'],
                    genuine='CH' in on, declared=[own, own], loai=own, ok=bool(prices), low=min(prices) if prices else None,
                    high=max(prices) if prices else None, reason='' if prices else (reason or VERIFY))
        lines.append(line)
    lines.sort(key=lambda x: (not x['ok'], x['sort'], fold(x['base_name'])))
    order = [sid for sid in edits.get('order') or [] if any(ln['service_id'] == sid for ln in lines)]
    if order:  # thứ tự người làm xếp trên màn (↑ ↓); dòng mới thêm theo hiện tượng xếp cuối
        lines.sort(key=lambda x: order.index(x['service_id']) if x['service_id'] in order else len(order))
    fees = [_fee_line(f, 'check', fee_edits, overridden) for f in _fee(session, 'kiem tra')]
    trip = sorted((_fee_line(f, 'trip', fee_edits, overridden) for f in _trip_fees(session)), key=lambda x: x['base']) if place == 'TAN_NOI' else []
    extra = check_customs(customs or [])
    return dict(model_name=model.name if model else model_name, model=model, group=group, symptoms=chosen, place=place,
                lines=lines, customs=extra, check_fees=fees, trip_fees=trip, overridden=overridden,
                unknown_model=bool(model_name) and model is None)


def _fee_line(f: PriceService, kind: str, fee_edits: dict, overridden: list) -> dict:
    """Phụ phí / phí kiểm tra: tên in, giá (giám đốc) hoặc bỏ khỏi báo giá cho phiếu này."""
    base = pb.with_vat(f.price)
    e = fee_edits.get(f.id) or {}
    price = base if e.get('price') is None else e['price']
    if not 0 <= price <= MAX_PRICE:
        raise BusinessError('BAD_PRICE', f'{f.name}: giá không hợp lệ.')
    if price != base:
        overridden.append(('phi', f.id))
    label = (e.get('name') or '').strip()
    return dict(fee_id=f.id, kind=kind, name=label if len(label) >= 2 else f.name, base_name=f.name, price=price, base=base,
                note=(f.description or '').strip()[:160] if kind == 'check' else '', hidden=bool(e.get('hidden')))


def range_text(line: dict) -> str:
    if not line['ok']:
        return VERIFY
    if line['low'] == line['high']:
        return money(line['low'])
    return f"{money(line['low'])} – {money(line['high'])}"


def levels_text(line: dict) -> str:
    if line.get('custom'):
        return 'ngoài bảng giá'
    if line.get('loai'):
        on = [LEVEL_SHORT[k] for k in LEVEL_KEYS if (line.get('cells') or {}).get(k) and line['cells'][k]['on']]
        return ' + '.join(on)
    lv = line['levels'] or ([] if line.get('genuine') else list(range(line['declared'][0], line['declared'][1] + 1)))
    text = '' if not lv else (f'C{lv[0]}' if len(lv) == 1 else f'C{lv[0]}–C{lv[-1]}')
    if line.get('genuine'):
        text = (text + ' + ' if text else '') + 'CH'
    return text


def levels_list_text(line: dict) -> str:
    """Từng loại: "tại cửa hàng 486.000đ · tận nơi 680.000đ" (phiếu cũ: "cấp 1 … · cấp 2 …")."""
    cells = line.get('cells') or {}
    keys, names = (LEVEL_KEYS, LEVEL_NAMES) if line.get('loai') else (LEGACY_KEYS, LEGACY_NAMES)
    return ' · '.join(f"{names[k]} {money(cells[k]['price'])}đ" for k in keys if cells.get(k) and cells[k]['on'])


def zalo_text(result: dict, mode: str = 'KHOANG', link: str = '', note: str = '') -> str:
    model = result['model_name'] or 'của anh/chị'
    sym = ', '.join(s[:1].lower() + s[1:] for s in result['symptoms'])
    head = f'Dạ, máy {model}' + (f' bị {sym}' if sym else '')
    priced = [ln for ln in result['lines'] if ln['ok'] and not ln.get('hidden')]
    extra = result.get('customs') or []
    out = []
    if priced or extra:
        out.append(head + ' thì chi phí tùy nguyên nhân và tình trạng máy. Giá tham khảo bên em (đã gồm VAT):')
        for ln in priced:
            if mode == 'CAP' and ln.get('cells'):
                out.append(f"• {ln['name']}: {levels_list_text(ln)}")
            else:
                out.append(f"• {ln['name']}: " + (f"khoảng {money(ln['low'])}đ" if ln['low'] == ln['high'] else f"{money(ln['low'])} – {money(ln['high'])}đ"))
        for ln in extra:
            out.append(f"• {ln['name']}: {money(ln['price'])}đ")
    else:
        out.append(head + ' thì bên em cần kỹ thuật kiểm tra máy mới báo được chi phí chính xác.')
    for f in result['trip_fees']:
        if not f.get('hidden'):
            out.append(f"• {f['name']}: {money(f['price'])}đ")
    for f in result['check_fees']:
        if f.get('hidden'):
            continue
        fnote = (f.get('note') or '').rstrip('.')
        out.append(f"{f['name']} {money(f['price'])}đ" + (f", {fnote[:1].lower() + fnote[1:]}." if fnote else '.'))
    if str(note or '').strip():
        out.append(str(note).strip())
    out.append('Sau khi kiểm tra, Thành Đức sẽ báo chi phí và thời gian cụ thể, chỉ sửa khi anh/chị đồng ý ạ.')
    if link:
        out.append(f'Xem báo giá chi tiết: {link}')
    return '\n'.join(out)[:MAX_TEXT]


def _bullets(lines: list[dict], customs: list[dict], mode: str, each: bool) -> list[str]:
    out = []
    tail = ' mỗi máy' if each else ''
    for ln in lines:
        if mode == 'CAP' and ln.get('cells'):
            out.append(f"• {ln['name']}: {levels_list_text(ln)}" + (f' ({tail.strip()})' if tail else ''))
        else:
            out.append(f"• {ln['name']}: " + (f"khoảng {money(ln['low'])}đ" if ln['low'] == ln['high'] else f"{money(ln['low'])} – {money(ln['high'])}đ") + tail)
    for c in customs:
        out.append(f"• {c['name']}: {money(c['price'])}đ" + tail)
    return out


def zalo_text_multi(q: dict, mode: str = 'KHOANG', link: str = '', note: str = '') -> str:
    """Tin nhiều máy (mẫu bản 3): mỗi máy một đoạn; phụ phí tận nơi một lần; phí kiểm tra theo máy."""
    total = sum(r['qty'] for r in q['machines'])
    out = [f'Dạ, Thành Đức gửi báo giá tham khảo {total} máy (đã gồm VAT), chi phí tùy nguyên nhân và tình trạng từng máy:']
    for i, r in enumerate(q['machines']):
        sym = ', '.join(s[:1].lower() + s[1:] for s in r['symptoms'])
        head = f"Máy {i + 1}. {r['model_name'] or 'chưa rõ model'}" + (f" × {r['qty']}" if r['qty'] > 1 else '') + (f' ({sym})' if sym else '') + ':'
        out.append(head)
        priced = [ln for ln in r['lines'] if ln['ok'] and not ln.get('hidden')]
        body = _bullets(priced, r.get('customs') or [], mode, r['qty'] > 1)
        out += body or ['• Cần kỹ thuật kiểm tra máy mới báo được chi phí.']
    for f in q['trip_fees']:
        if not f.get('hidden'):
            out.append(f"• {f['name']}: {money(f['price'])}đ")
    checks = [(r, f) for r in q['machines'] for f in r['check_fees'] if not f.get('hidden')]
    same = len({(f['name'], f['price'], f.get('note') or '') for _, f in checks}) == 1 and len(checks) == len(q['machines'])
    if same:
        f = checks[0][1]
        fnote = (f.get('note') or '').rstrip('.')
        out.append(f"{f['name']} {money(f['price'])}đ/máy" + (f", {fnote[:1].lower() + fnote[1:]}." if fnote else '.'))
    else:
        for r, f in checks:
            fnote = (f.get('note') or '').rstrip('.')
            out.append(f"{f['name']} (máy {r['index'] + 1}) {money(f['price'])}đ/máy" + (f", {fnote[:1].lower() + fnote[1:]}." if fnote else '.'))
    if str(note or '').strip():
        out.append(str(note).strip())
    out.append('Sau khi kiểm tra, Thành Đức sẽ báo chi phí và thời gian cụ thể, chỉ sửa khi anh/chị đồng ý ạ.')
    if link:
        out.append(f'Xem báo giá chi tiết: {link}')
    return '\n'.join(out)[:MAX_TEXT]


# ---------- lưu và xử lý ----------

def _customer(session: Session, code: str) -> Customer | None:
    code = str(code or '').strip()[:16]
    if not code:
        return None
    c = session.get(Customer, code)
    if c is None or c.status != 'DANG_DUNG':
        raise BusinessError('BAD_CUSTOMER', 'Khách hàng không có hoặc đã ngừng.')
    return c


def _clean_text(text) -> str:
    text = str(text or '').replace('\r\n', '\n').strip()
    if len(text) > MAX_TEXT:
        raise BusinessError('BAD_TEXT', f'Tin dài quá {MAX_TEXT} ký tự, Zalo không gửi được. Hãy rút ngắn.')
    return text


def is_director(user: User) -> bool:
    return bool(user and has_role(user, 'director'))


def link(row: QuickQuote) -> str:
    from .dispatch_alerts import base_url
    return f'{base_url()}/hg/{row.token}' if row.token else ''


def valid_until(row: QuickQuote):
    days = (row.template or {}).get('days') if isinstance(row.template, dict) else None
    return ((row.updated_at or row.created_at).astimezone(TZ) + timedelta(days=days or VALID_DAYS)).date()


def _with_link(body: str, url: str) -> str:
    if not url or url in body:
        return body
    return _clean_text(body.rstrip() + f'\nXem báo giá chi tiết: {url}')


def _machines(model_name, symptoms, options, machines) -> list[dict]:
    """Danh sách máy của phiếu. Gọi kiểu cũ (một máy: model_name/symptoms/options) vẫn dùng được."""
    if machines:
        return machines[:MAX_MACHINES]
    return [dict(model=model_name, symptoms=symptoms, qty=1, options=options or {})]


def is_multi(machines: list[dict]) -> bool:
    return len(machines) > 1 or any((m.get('qty') or 1) > 1 for m in machines)


def compute_quote(session: Session, machines: list[dict], place: str, shared_edits: dict | None = None) -> dict:
    """Bản 3 đợt 2 (mẫu duyệt 22/12/2026): nhiều máy một báo giá. Mỗi máy tính riêng (dòng, hạng mục ngoài, phí kiểm tra
    × số lượng); phụ phí tận nơi tính một lần cho cả phiếu. overridden gom mọi chỗ sửa giá để chặn người không phải GĐ."""
    place = place if place in PLACES else 'CUA_HANG'
    out, overridden = [], []
    for i, m in enumerate(machines[:MAX_MACHINES]):
        o = m.get('options') or {}
        qty = m.get('qty') or 1
        if not 1 <= qty <= MAX_QTY:
            raise BusinessError('BAD_QTY', f'Máy {i + 1}: số lượng 1–{MAX_QTY}.')
        r = compute(session, m.get('model') or '', m.get('symptoms') or [], place, o.get('picks'), o.get('overrides'),
                    o.get('customs'), o.get('edits'))
        r['qty'], r['index'] = qty, i
        overridden += r['overridden']
        out.append(r)
    fee_edits = (shared_edits or {}).get('fees') or {}
    trip = sorted((_fee_line(f, 'trip', fee_edits, overridden) for f in _trip_fees(session)), key=lambda x: x['base']) \
        if place == 'TAN_NOI' else []
    return dict(machines=out, trip_fees=trip, place=place, overridden=overridden)


def single_result(q: dict) -> dict:
    """Phiếu một máy: kết quả dạng bản 2 (một model, phụ phí tận nơi trong cùng kết quả)."""
    return dict(q['machines'][0], trip_fees=q['trip_fees'], place=q['place'], overridden=q['overridden'])


def _clean_lines(r: dict, extra: dict | None = None) -> list[dict]:
    extra = extra or {}
    lines = [dict({k: v for k, v in ln.items() if k not in ('sort', 'hidden', 'bh')}, **extra) for ln in r['lines'] if not ln.get('hidden')]
    lines += [dict(c, **extra) for c in r['customs']]
    lines += [dict(fee=True, **{k: v for k, v in f.items() if k != 'hidden'}, **extra) for f in r['check_fees'] if not f.get('hidden')]
    return lines


def _build(session: Session, user: User, model_name, symptoms, place, options: dict | None, machines: list[dict] | None = None):
    machines = _machines(model_name, symptoms, options, machines)
    multi = len(machines) > 1
    for i, m in enumerate(machines):
        who = f'Máy {i + 1}: ' if multi else ''
        if len(' '.join(str(m.get('model') or '').split())) < 2:
            raise BusinessError('BAD_MODEL', who + 'Nhập model máy khách hỏi, ví dụ Canon LBP 2900.')
    q = compute_quote(session, machines, place, (options or {}).get('edits'))
    for i, r in enumerate(q['machines']):
        if not r['symptoms']:
            raise BusinessError('BAD_SYMPTOM', (f'Máy {i + 1}: ' if multi else '') + 'Chọn hoặc gõ ít nhất một hiện tượng khách kể.')
    if q['overridden'] and not is_director(user):
        raise BusinessError('DIRECTOR_ONLY', 'Chỉ giám đốc sửa giá từng ô và giá phụ phí. Hãy để giá theo bảng giá chung.', status=403)
    trip = [dict(fee=True, **{k: v for k, v in f.items() if k != 'hidden'}) for f in q['trip_fees'] if not f.get('hidden')]
    # Dòng đã bỏ không lưu vào lines (không in, không vào tin, không tính tổng); lựa chọn sửa dòng lưu ở line_edits/machines.
    if not is_multi(machines):
        result = single_result(q)
        r = q['machines'][0]
        lines = [{k: v for k, v in ln.items() if k not in ('sort', 'hidden', 'bh')} for ln in r['lines'] if not ln.get('hidden')]
        lines += r['customs'] + trip + [dict(fee=True, **{k: v for k, v in f.items() if k != 'hidden'})
                                        for f in r['check_fees'] if not f.get('hidden')]
        return dict(q, single=result, multi=False), lines
    lines = []
    for i, r in enumerate(q['machines']):
        lines += _clean_lines(r, dict(may=i, qty=r['qty']))
    return dict(q, multi=True), lines + trip


def _row_fields(q: dict) -> dict:
    """Cột phiếu từ kết quả: một máy giữ đúng như bản 2; nhiều máy ghi tóm tắt model, gộp hiện tượng, chi tiết ở machines."""
    if not q['multi']:
        r = q['single']
        return dict(model_name=r['model_name'], model_id=r['model'].id if r['model'] else None, symptoms=r['symptoms'],
                    machines=[], line_edits=saved_edits(r))
    names, symptoms = [], []
    for r in q['machines']:
        names.append(r['model_name'] + (f' ×{r["qty"]}' if r['qty'] > 1 else ''))
        symptoms += [s for s in r['symptoms'] if s.lower() not in [x.lower() for x in symptoms]]
    first = q['machines'][0]['model']
    return dict(model_name=', '.join(names)[:160], model_id=first.id if first else None, symptoms=symptoms,
                machines=[dict(model=r['model_name'], model_id=r['model'].id if r['model'] else None, symptoms=r['symptoms'],
                               qty=r['qty'], edits=saved_edits(dict(r, trip_fees=[]))) for r in q['machines']],
                line_edits=dict(order=[], lines={}, fees=_saved_fees(q['trip_fees'])))


def quote_text(q: dict, mode: str, url: str, note: str) -> str:
    return zalo_text_multi(q, mode, url, note) if q['multi'] else zalo_text(q['single'], mode, url, note)


def saved_edits(result: dict) -> dict:
    """Lựa chọn sửa dòng để mở lại Sửa phiếu (khóa chuỗi cho JSONB). Chỉ ghi chỗ khác bảng giá."""
    lines = {}
    for ln in result['lines']:
        e = dict(label=ln['name'] if ln['name'] != ln['base_name'] else '', desc=ln.get('desc') or '', bh=ln.get('bh'),
                 hidden=bool(ln.get('hidden')))
        if e['label'] or e['desc'] or e['bh'] is not None or e['hidden']:
            lines[str(ln['service_id'])] = e
    return dict(order=[ln['service_id'] for ln in result['lines']], lines=lines,
                fees=_saved_fees(result['trip_fees'] + result['check_fees']))


def _saved_fees(rows) -> dict:
    fees = {}
    for f in rows:
        e = dict(name=f['name'] if f['name'] != f['base_name'] else '', price=f['price'] if f['price'] != f['base'] else None,
                 hidden=bool(f.get('hidden')))
        if e['name'] or e['price'] is not None or e['hidden']:
            fees[str(f['fee_id'])] = e
    return fees


def _print_note(note) -> str:
    note = str(note or '').replace('\r\n', '\n').strip()
    if len(note) > MAX_PRINT_NOTE:
        raise BusinessError('BAD_NOTE', f'Ghi chú in trên báo giá tối đa {MAX_PRINT_NOTE} ký tự.')
    return note


def _summary(lines):
    return [[ln['name'], ln.get('low'), ln.get('high'), levels_text(ln) if not ln.get('fee') else ''] for ln in lines if not ln.get('fee')]


def create(session: Session, user: User, *, model_name: str = '', symptoms: list[str] | None = None, place: str, customer_code: str = '',
           contact: str = '', note: str = '', text: str | None = None, options: dict | None = None, print_note: str = '',
           machines: list[dict] | None = None) -> QuickQuote:
    require(user)
    q, lines = _build(session, user, model_name, symptoms or [], place, options, machines)
    customer = _customer(session, customer_code)
    print_note = _print_note(print_note)
    mode = (options or {}).get('mode', 'KHOANG')
    result = _row_fields(q)
    row = QuickQuote(number=doc_numbers.next_number(session, PREFIX, _now().date()), customer_code=customer.code if customer else None,
                     contact=' '.join(str(contact or '').split())[:200], place=q['place'],
                     note=str(note or '').strip()[:2000], lines=lines, price_mode=mode, token=secrets.token_urlsafe(18),
                     text='', created_by=user.id, print_note=print_note, template=template(session), vat_rate=vat_now(session), **result)
    url = link(row)
    row.text = _with_link(_clean_text(text), url) if text is not None and str(text).strip() else quote_text(q, mode, url, print_note)
    session.add(row)
    session.flush()
    audit.record(session, user, 'quick_quote.create', 'quick_quote', str(row.id), None,
                 dict(number=row.number, model=row.model_name, symptoms=row.symptoms, place=row.place, customer=row.customer_code or '',
                      mode=mode, lines=_summary(lines), overridden=[f'{sid}:{lv}' for sid, lv in q['overridden']],
                      line_edits=row.line_edits, machines=row.machines, print_note=print_note))
    session.commit()
    return row


def update(session: Session, user: User, qid: int, *, model_name: str = '', symptoms: list[str] | None = None, place: str,
           customer_code: str = '', contact: str = '', note: str = '', text: str | None = None, options: dict | None = None,
           print_note: str = '', machines: list[dict] | None = None) -> QuickQuote:
    """Sửa phiếu (mẫu HG2): giữ số HG, chỉ khi chờ khách. Tin đã gửi thì về Chờ khách trả lời để gửi lại tin mới."""
    row = _open(session, user, qid)
    q, lines = _build(session, user, model_name, symptoms or [], place, options, machines)
    customer = _customer(session, customer_code)
    print_note = _print_note(print_note)
    mode = (options or {}).get('mode', 'KHOANG')
    before = dict(model=row.model_name, symptoms=row.symptoms, place=row.place, customer=row.customer_code or '', mode=row.price_mode,
                  status=row.status, lines=_summary(row.lines), line_edits=row.line_edits or {}, machines=row.machines or [],
                  print_note=row.print_note or '')
    row.customer_code = customer.code if customer else None
    row.contact = ' '.join(str(contact or '').split())[:200]
    for k, v in _row_fields(q).items():
        setattr(row, k, v)
    row.place, row.note = q['place'], str(note or '').strip()[:2000]
    row.lines, row.price_mode, row.print_note, row.template = lines, mode, print_note, template(session)
    row.vat_rate = vat_now(session)  # giá vừa tính lại từ bảng giá theo thuế suất hiện tại
    row.token = row.token or secrets.token_urlsafe(18)
    url = link(row)
    row.text = _with_link(_clean_text(text), url) if text is not None and str(text).strip() else quote_text(q, mode, url, print_note)
    if row.status == 'DA_GUI':
        row.status = 'MOI'
    row.updated_at, row.updated_by, row.edits = _now(), user.id, (row.edits or 0) + 1
    audit.record(session, user, 'quick_quote.update', 'quick_quote', str(row.id), before,
                 dict(model=row.model_name, symptoms=row.symptoms, place=row.place, customer=row.customer_code or '', mode=mode,
                      status=row.status, lines=_summary(lines), overridden=[f'{sid}:{lv}' for sid, lv in q['overridden']],
                      line_edits=row.line_edits, machines=row.machines, print_note=print_note))
    session.commit()
    return row


def _machine_options(lines: list[dict], saved: dict | None, mode: str) -> dict:
    """Lựa chọn trên lưới của một máy từ ảnh chụp lines: cấp đã bật, giá giám đốc đã sửa, hạng mục ngoài, sửa dòng."""
    picks, overrides, customs = {}, {}, []
    for ln in lines:
        if ln.get('fee'):
            continue
        if ln.get('custom'):
            customs.append(dict(name=ln['name'], price=ln['price'], warranty=ln.get('warranty') or 0, desc=ln.get('desc') or ''))
            continue
        cells = ln.get('cells')
        if cells is None:  # phiếu bản 1: chỉ có danh sách cấp
            picks[ln['service_id']] = {str(lv) for lv in ln.get('levels') or []}
            continue
        picks[ln['service_id']] = {k for k, c in cells.items() if c and c.get('on')}
        overrides.update({(ln['service_id'], k): c['price'] for k, c in cells.items() if c and c['price'] != c['base']})
    saved = saved or {}
    edits = dict(order=[int(v) for v in saved.get('order') or []],
                 lines={int(k): v for k, v in (saved.get('lines') or {}).items()},
                 fees={int(k): v for k, v in (saved.get('fees') or {}).items()})
    return dict(picks=picks, overrides=overrides, customs=customs, mode=mode, edits=edits)


def from_row(row: QuickQuote) -> dict:
    """Điền sẵn form sửa từ phiếu đã lưu: từng máy (cấp đã bật, giá GĐ sửa, hạng mục ngoài, sửa dòng) + phần chung."""
    meta = row.machines or []
    if meta:
        machines = [dict(model=m['model'], ht=list(m.get('symptoms') or []), sl=m.get('qty') or 1,
                         options=_machine_options([ln for ln in row.lines if ln.get('may') == i], m.get('edits'), row.price_mode))
                    for i, m in enumerate(meta)]
        options = _machine_options([], row.line_edits, row.price_mode)
    else:
        options = _machine_options(row.lines, row.line_edits, row.price_mode)
        machines = [dict(model=row.model_name, ht=list(row.symptoms), sl=1, options=options)]
    d = dict(model=machines[0]['model'], ht=machines[0]['ht'], machines=machines, noi=row.place, khach=row.customer_code or '',
             lien_he=row.contact, ghi_chu=row.note, ghi_chu_in=row.print_note or '', text_edited='', text='', options=options)
    if text_is_custom(row):  # tin đã sửa tay (Lưu tin): giữ nguyên, không soạn lại khi mở Sửa phiếu
        d['text_edited'], d['text'] = '1', row.text
    return d


def _fee_kind(f: dict) -> str:
    return f.get('kind') or ('trip' if 'tan noi' in fold(f['name']) else 'check')


def stored_result(row: QuickQuote) -> dict:
    """Dựng lại kết quả tính từ ảnh chụp lines đã lưu, để so tin app soạn với tin đang lưu."""
    def part(lines, model_name, symptoms):
        fees = [ln for ln in lines if ln.get('fee')]
        return dict(model_name=model_name, symptoms=list(symptoms),
                    lines=[ln for ln in lines if not ln.get('fee') and not ln.get('custom')],
                    customs=[ln for ln in lines if ln.get('custom')],
                    trip_fees=[f for f in fees if _fee_kind(f) == 'trip'], check_fees=[f for f in fees if _fee_kind(f) == 'check'])
    if not row.machines:
        return dict(part(row.lines, row.model_name, row.symptoms), multi=False)
    machines = []
    for i, m in enumerate(row.machines):
        r = part([ln for ln in row.lines if ln.get('may') == i], m['model'], m.get('symptoms') or [])
        machines.append(dict(r, qty=m.get('qty') or 1, index=i))
    trip = [ln for ln in row.lines if ln.get('fee') and ln.get('may') is None]
    return dict(machines=machines, trip_fees=trip, multi=True)


def text_is_custom(row: QuickQuote) -> bool:
    if not (row.text or '').strip():
        return False
    r = stored_result(row)
    auto = (zalo_text_multi(r, row.price_mode, link(row), row.print_note or '') if r['multi']
            else zalo_text(r, row.price_mode, link(row), row.print_note or ''))
    return row.text.strip() != auto.strip()


def machine_groups(row: QuickQuote) -> list[dict]:
    """Nhóm dòng đã lưu theo máy cho màn chi tiết và bản in. Phiếu một máy: một nhóm, không tiêu đề máy."""
    if not row.machines:
        return [dict(title='', label='', lines=[ln for ln in row.lines if not ln.get('fee') or _fee_kind(ln) == 'check'], qty=1)]
    out = []
    for i, m in enumerate(row.machines):
        qty = m.get('qty') or 1
        title = f"Máy {i + 1} · {m['model']}" + (f' × {qty} máy (giá mỗi máy)' if qty > 1 else '')
        sym = '; '.join(m.get('symptoms') or [])
        out.append(dict(title=title + (f' · {sym}' if sym else ''), label=f"Máy {i + 1} · {m['model']}",
                        lines=[ln for ln in row.lines if ln.get('may') == i], qty=qty))
    return out


def ex_vat(price, rate: int | None = None) -> int:
    """Giá chưa VAT từ giá gồm VAT (làm tròn đồng), chỉ để hiện trên bản in/link khách. rate = thuế suất lưu trên phiếu."""
    base = 100 + (vat_now() if rate is None else int(rate))
    return (int(price or 0) * 200 + base) // (2 * base)


def vat_total(row: QuickQuote) -> dict | None:
    """Khung tổng tiền trên bản in (TUẤN 22/12/2026 "mẫu in chưa thể hiện VAT"): chỉ khi mỗi dịch vụ một giá (một cấp),
    cộng dịch vụ + hạng mục ngoài (× số lượng máy) + phụ phí tận nơi; phí kiểm tra không cộng (miễn khi đồng ý sửa).
    Còn dòng nhiều cấp/khoảng giá thì không có khung tổng, mỗi ô giá vẫn ghi giá chưa VAT."""
    rate = row.vat_rate if row.vat_rate is not None else 8
    total = 0
    work = [ln for ln in row.lines if not ln.get('fee')]
    for ln in row.lines:
        if work and ln.get('fee') and _fee_kind(ln) == 'check':
            continue  # phí kiểm tra miễn khi khách đồng ý sửa: tổng sửa không cộng
        if not ln.get('fee') and not ln.get('custom') and not (ln.get('ok') and ln.get('low') is not None and ln.get('low') == ln.get('high')):
            return None
        price = ln['price'] if (ln.get('fee') or ln.get('custom')) else ln['low']
        total += int(price or 0) * (int(ln.get('qty') or 1) if ln.get('may') is not None else 1)
    if not total:
        return None
    ex = ex_vat(total, rate)
    return dict(total=total, ex=ex, vat=total - ex, rate=rate)


def trip_lines(row: QuickQuote) -> list[dict]:
    return [ln for ln in row.lines if ln.get('fee') and ln.get('may') is None and _fee_kind(ln) == 'trip']


# ---------- mẫu báo giá chung (bản 3 đợt 2, chỉ giám đốc) ----------

TEMPLATE_KEY = 'MAU_HOI_GIA'
DEFAULT_TEMPLATE = dict(
    title='BÁO GIÁ DỊCH VỤ SỬA CHỮA MÁY IN', subtitle='Báo giá tham khảo trước khi kiểm tra máy', days=VALID_DAYS, show_levels=True,
    levels={'1': 'Khách mang máy tới cửa hàng, nhận máy tại cửa hàng.',
            '2': 'Đã gồm công thợ, nhận máy, trả máy và bảo hành tận nơi (nội thành).',
            'CH': 'Dùng linh kiện chính hãng.'},
    terms=['Giá tham khảo khi chưa kiểm tra máy. Kỹ thuật Thành Đức kiểm tra rồi báo chi phí và thời gian cụ thể; '
           'chỉ sửa khi khách hàng đồng ý.',
           'Bảo hành tính từ ngày bàn giao máy, cho hạng mục đã sửa. Không bảo hành hư hỏng do cháy nổ, vào nước, rơi vỡ, '
           'dùng mực hoặc giấy không đúng chuẩn.',
           'Thanh toán khi nhận máy: tiền mặt hoặc chuyển khoản.',
           'Báo giá có hiệu lực đến hết ngày {hạn}.'],
    table_note='Đơn vị: đồng, đã bao gồm thuế GTGT 8%. Các dịch vụ thay thế nhau tùy nguyên nhân hỏng, không cộng dồn.',
    loai2=True)  # mẫu theo 2 loại giá (23/12/2026)
MAX_TERMS = 12


LEGACY_LEVEL_TEXT = {'1': 'Chỉnh, vệ sinh, thay chi tiết nhỏ; không thay linh kiện chính.', '2': 'Thay 1 linh kiện chính của cụm.',
                     '3': 'Thay từ 2 linh kiện chính hoặc thay cả cụm.', 'CH': 'Linh kiện chính hãng, mức cấp 2.'}


def _merge_template(data: dict | None, legacy: bool = False) -> dict:
    """Mẫu lưu trước 23/12/2026 (không có loai2) có giải thích 3 cấp: phiếu mới bỏ phần đó, lấy giải thích 2 loại giá gốc;
    phiếu cũ (legacy) giữ đúng giải thích cấp đã chụp."""
    data = dict(data or {})
    t = dict(DEFAULT_TEMPLATE, levels=dict(LEGACY_LEVEL_TEXT if legacy else DEFAULT_TEMPLATE['levels']), terms=list(DEFAULT_TEMPLATE['terms']))
    if not legacy and not data.get('loai2'):
        data.pop('levels', None)
    for k, v in data.items():
        if k in t and v not in (None, ''):
            t[k] = dict(t['levels'], **v) if k == 'levels' else v
    return t


def _with_rate(text: str, rate: int) -> str:
    """Số % ngay sau chữ GTGT/VAT trong mẫu đã lưu theo thuế suất hiện tại ("thuế GTGT 8%" → "thuế GTGT 10%")."""
    return re.sub(r'\b(GTGT|VAT)(\s*:?\s*)\d+\s*%', rf'\g<1>\g<2>{rate}%', text, flags=re.I)


def template(session: Session) -> dict:
    """Mẫu đang dùng (mẫu giám đốc đã lưu, thiếu ô nào lấy mẫu gốc). Phiếu lưu/sửa chụp lại mẫu này cùng lúc với thuế suất."""
    import json
    from .models import QuoteTerm
    row = session.get(QuoteTerm, TEMPLATE_KEY)
    try:
        data = json.loads(row.text) if row and row.text else {}
    except ValueError:
        data = {}
    t = _merge_template(data if isinstance(data, dict) else {})
    rate = vat_now(session)
    return dict(t, subtitle=_with_rate(t['subtitle'], rate), table_note=_with_rate(t['table_note'], rate),
                terms=[_with_rate(x, rate) for x in t['terms']], levels={k: _with_rate(v, rate) for k, v in t['levels'].items()})


def row_template(row: QuickQuote) -> dict:
    """Mẫu in của phiếu: phiếu cũ chưa chụp mẫu thì in như bản 2 (mẫu gốc)."""
    return _merge_template(row.template if isinstance(row.template, dict) else {}, legacy=is_legacy(row))


def save_template(session: Session, user: User, form) -> dict:
    if not is_director(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc sửa mẫu báo giá.', status=403)
    get = form.get
    getlist = form.getlist if hasattr(form, 'getlist') else (lambda k: form.get(k) or [])
    if str(get('reset', '')) == '1':
        return _store_template(session, user, {})
    days = _int(get('days'))
    if days is None or not 1 <= days <= 60:
        raise BusinessError('BAD_DAYS', 'Hiệu lực báo giá 1–60 ngày.')
    title = ' '.join(str(get('title', '') or '').split())[:120]
    if len(title) < 3:
        raise BusinessError('BAD_TITLE', 'Nhập tiêu đề báo giá.')
    terms = [' '.join(str(t or '').split())[:400] for t in getlist('term') if str(t or '').strip()][:MAX_TERMS]
    data = dict(title=title, subtitle=' '.join(str(get('subtitle', '') or '').split())[:200], days=days,
                show_levels=str(get('show_levels', '')) == '1',
                levels={k: ' '.join(str(get(f'level_{k}', '') or '').split())[:200] or DEFAULT_TEMPLATE['levels'][k] for k in LEVEL_KEYS}, loai2=True,
                terms=terms, table_note=' '.join(str(get('table_note', '') or '').split())[:400])
    return _store_template(session, user, data)


def _store_template(session: Session, user: User, data: dict) -> dict:
    import json
    from .models import QuoteTerm
    row = session.get(QuoteTerm, TEMPLATE_KEY, with_for_update=True)
    before = row.text if row else None
    if row is None:
        row = QuoteTerm(key=TEMPLATE_KEY)
        session.add(row)
    row.text, row.updated_by, row.updated_at = json.dumps(data, ensure_ascii=False), user.id, _now()
    audit.record(session, user, 'quick_quote.template', 'quote_terms', TEMPLATE_KEY, dict(text=before), dict(text=row.text))
    session.commit()
    return template(session)


def term_text(term: str, until) -> str:
    return term.replace('{hạn}', until.strftime('%d/%m/%Y'))


def public(session: Session, token: str) -> tuple[QuickQuote | None, str]:
    """Link khách: ok | het_han | khong_co. Phiếu khách không sửa hoặc quá hạn không hiện giá."""
    token = str(token or '')[:40]
    if len(token) < 16:
        return None, 'khong_co'
    row = session.scalars(select(QuickQuote).where(QuickQuote.token == token)).first()
    if row is None:
        return None, 'khong_co'
    if row.status == 'KHONG_SUA' or valid_until(row) < _now().date():
        return row, 'het_han'
    return row, 'ok'


def load(session: Session, user: User, qid: int, lock: bool = False) -> QuickQuote:
    require(user)
    row = session.get(QuickQuote, qid, with_for_update=lock)
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không có báo giá nhanh này.', status=404)
    return row


def load_open(session: Session, user: User, qid) -> QuickQuote:
    try:
        qid = int(str(qid or '').strip())
    except ValueError:
        raise BusinessError('NOT_FOUND', 'Không có báo giá nhanh này.', status=404)
    row = load(session, user, qid)
    if row.status not in OPEN:
        raise BusinessError('BAD_STATUS', f'Báo giá {row.number} đã {STATUSES[row.status].lower()}.', status=409)
    return row


def _open(session, user, qid) -> QuickQuote:
    row = load(session, user, qid, lock=True)
    if row.status not in OPEN:
        raise BusinessError('BAD_STATUS', f'Báo giá {row.number} đã {STATUSES[row.status].lower()}.', status=409)
    return row


def save_text(session: Session, user: User, qid: int, text) -> QuickQuote:
    row = _open(session, user, qid)
    text = _clean_text(text)
    if len(text) < 5:
        raise BusinessError('BAD_TEXT', 'Nội dung tin còn trống.')
    if text != row.text:
        row.text = text
        audit.record(session, user, 'quick_quote.edit', 'quick_quote', str(row.id), None, dict(length=len(text)))
    session.commit()
    return row


def mark_sent(session: Session, user: User, qid: int, text=None) -> QuickQuote:
    """Đã sao chép gửi bằng Zalo cá nhân / gọi điện báo."""
    row = _open(session, user, qid)
    if text is not None and str(text).strip():
        row.text = _clean_text(text)
    before = row.status
    row.status, row.sent_via = 'DA_GUI', row.sent_via or 'CA_NHAN'
    row.decided_by, row.decided_at = user.id, _now()
    audit.record(session, user, 'quick_quote.send', 'quick_quote', str(row.id), dict(status=before), dict(status='DA_GUI', via=row.sent_via))
    session.commit()
    return row


def linked_chat(session: Session, customer_code: str | None):
    if not customer_code:
        return None
    from .tin_gui_khach import linked_chat as chat
    return chat(session, customer_code)


def send_bot(session: Session, user: User, qid: int, text=None) -> QuickQuote:
    from . import zalo_bot
    row = _open(session, user, qid)
    chat = linked_chat(session, row.customer_code)
    if chat is None:
        raise BusinessError('NOT_LINKED', 'Khách chưa chọn hoặc chưa gắn Zalo công ty. Hãy Sao chép rồi gửi bằng Zalo cá nhân.', status=409)
    if text is not None and str(text).strip():
        row.text = _clean_text(text)
    if len(row.text) < 5:
        raise BusinessError('BAD_TEXT', 'Nội dung tin còn trống.')
    body = row.text
    session.commit()
    sent = zalo_bot.send_text(session, chat, body, user, 'tin_khach')
    if sent.status != 'DA_GUI':
        raise BusinessError('SEND_FAILED', f'Zalo chưa gửi được: {(sent.error or "không rõ lý do")[:200]}. Hãy thử lại hoặc Sao chép.', status=502)
    row = session.get(QuickQuote, qid, with_for_update=True)
    before = row.status
    row.status, row.sent_via, row.decided_by, row.decided_at = 'DA_GUI', 'BOT', user.id, _now()
    audit.record(session, user, 'quick_quote.send', 'quick_quote', str(row.id), dict(status=before),
                 dict(status='DA_GUI', via='BOT', chat=chat.id, length=len(body)))
    session.commit()
    return row


def decline(session: Session, user: User, qid: int, note: str = '') -> QuickQuote:
    row = _open(session, user, qid)
    before = row.status
    row.status, row.decided_by, row.decided_at = 'KHONG_SUA', user.id, _now()
    if str(note or '').strip():
        row.note = (row.note + '\n' if row.note else '') + 'Khách không sửa: ' + str(note).strip()[:300]
    audit.record(session, user, 'quick_quote.decline', 'quick_quote', str(row.id), dict(status=before), dict(status='KHONG_SUA'))
    session.commit()
    return row


def reopen(session: Session, user: User, qid: int) -> QuickQuote:
    row = load(session, user, qid, lock=True)
    if row.status != 'KHONG_SUA':
        raise BusinessError('BAD_STATUS', 'Chỉ mở lại báo giá khách đã báo không sửa.', status=409)
    row.status = 'DA_GUI' if row.sent_via else 'MOI'
    audit.record(session, user, 'quick_quote.reopen', 'quick_quote', str(row.id), dict(status='KHONG_SUA'), dict(status=row.status))
    session.commit()
    return row


def ticket_symptom(row: QuickQuote) -> str:
    """Mô tả lỗi điền sẵn cho phiếu khi chuyển: model + hiện tượng khách kể + số HG để tra lại."""
    if row.machines:  # nhiều máy: ghi đủ từng máy để điều phối tách phiếu
        text = ' '.join(f"Máy {i + 1} {m['model']}" + (f" ×{m.get('qty')}" if (m.get('qty') or 1) > 1 else '')
                        + f": {'; '.join(m.get('symptoms') or [])}." for i, m in enumerate(row.machines))
    else:
        text = f"{row.model_name}: {'; '.join(row.symptoms)}."
    if row.note.strip():
        text += ' ' + row.note.strip()
    return (text + f' (Báo giá nhanh {row.number})')[:4000]


def ticket_machines(row: QuickQuote, limit: int = 20) -> list[dict]:
    """Nhận đơn từ báo giá nhiều máy (TUẤN 22/12/2026): mỗi máy thật một khung "máy mới" điền sẵn model + lỗi riêng
    (số lượng 3 thì 3 khung), để Nhận đơn tách mỗi máy một phiếu. Serial để trống: người nhận gõ hoặc tick "Không có serial"."""
    out = []
    for i, m in enumerate(row.machines or []):
        own = f"{m['model']}: {'; '.join(m.get('symptoms') or [])}. (Báo giá nhanh {row.number}, máy {i + 1})"
        for _ in range(max(int(m.get('qty') or 1), 1)):
            if len(out) >= limit:
                return out
            out.append(dict(idx=str(len(out)), serial='', q=str(m['model'])[:160], code='', temp=False, own=own[:500]))
    return out


def mark_converted(session: Session, user: User, qid, ticket: ServiceTicket) -> QuickQuote | None:
    """Phiếu đã tạo từ báo giá nhanh: ghi ticket_id. Báo giá đã đóng thì bỏ qua, phiếu vẫn giữ."""
    try:
        qid = int(str(qid or '').strip())
    except ValueError:
        return None
    row = session.get(QuickQuote, qid, with_for_update=True)
    if row is None or row.status not in OPEN:
        session.rollback()
        return None
    before = row.status
    row.status, row.ticket_id, row.decided_by, row.decided_at = 'CHUYEN_PHIEU', ticket.id, user.id, _now()
    if not row.customer_code:
        row.customer_code = ticket.customer_code
    audit.record(session, user, 'quick_quote.convert', 'quick_quote', str(row.id), dict(status=before),
                 dict(status='CHUYEN_PHIEU', ticket=ticket.number))
    session.commit()
    return row


# ---------- danh sách ----------

def rows(session: Session, user: User, view: str, q: str = '') -> list[QuickQuote]:
    require(user)
    statuses = VIEWS.get(view, VIEWS['cho'])[1]
    found = list(session.scalars(select(QuickQuote).where(QuickQuote.status.in_(statuses))
                                 .order_by(QuickQuote.created_at.desc(), QuickQuote.id.desc()).limit(1000)))
    needle = fold(q).split()
    if needle:
        names = customer_names(session, found)
        found = [r for r in found if all(w in fold(' '.join((r.number, r.model_name, r.contact, names.get(r.customer_code, ''),
                                                              ' '.join(r.symptoms)))) for w in needle)]
    return found


def counts(session: Session) -> dict:
    by = dict(session.execute(select(QuickQuote.status, func.count()).group_by(QuickQuote.status)).all())
    return {k: sum(by.get(s, 0) for s in st) for k, (_, st) in VIEWS.items()}


def customer_names(session: Session, rows_) -> dict:
    codes = {r.customer_code for r in rows_ if r.customer_code}
    return dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_(codes))).all()) if codes else {}


def open_repair_quotes(session: Session, customer_code: str) -> list[dict]:
    """Đợt 3 rà soát (TUẤN duyệt 16/11/2026): báo giá sửa chính thức đã gửi khách, còn hạn, chưa trả lời.
    Chỉ để nhắc khi lập Hỏi giá sửa (không chặn)."""
    if not customer_code:
        return []
    from .models import RepairQuoteVersion
    from .repair_quotes import _today
    rows = session.scalars(select(RepairQuoteVersion).join(ServiceTicket, ServiceTicket.id == RepairQuoteVersion.ticket_id).where(
        ServiceTicket.customer_code == customer_code, RepairQuoteVersion.status == 'CHO', RepairQuoteVersion.sent_at.is_not(None),
        RepairQuoteVersion.valid_until >= _today()).order_by(RepairQuoteVersion.id.desc()).limit(5)).all()
    return [dict(number=(v.snapshot or {}).get('number', ''), model=(v.snapshot or {}).get('model', ''), no=v.no,
                 sent=v.sent_at.astimezone(TZ).strftime('%d/%m') if v.sent_at else '') for v in rows]
