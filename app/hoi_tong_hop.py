"""Giám đốc hỏi câu tổng hợp qua Zalo, app tự tính (TUẤN 30/12/2026: "2 app chạy độc lập tất cả chức năng").

Trước đây các câu "ai nợ nhiều nhất", "cần nhập gì" phải hỏi ONE (app/one_hoi.py), ONE tắt là không trả lời được. Giờ app có
danh mục câu hỏi của mình, số lấy từ đúng nguồn của các màn trong app. ONE chỉ còn là nơi hỏi thêm câu ngoài danh mục này.
- Gửi NGUYÊN VĂN câu trả lời cho giám đốc như one_hoi: AI chỉ chọn chủ đề, không thấy số nên không đọc sai.
- Chỉ đọc. Không nói lãi, giá vốn, lương. Chỉ tài khoản giám đốc có công cụ này.
"""
from datetime import timedelta

from sqlalchemy import exists, func, select

from . import finance_reports, one_hoi, supplier_debts
from .config import ALERT_SLOW_STOCK_DAYS
from .models import (Customer, Equipment, Product, RepairQuoteVersion, SalesOrder, ServiceStep, ServiceTicket, StockBalance,
                     StockDoc, StockLedger, Warehouse)
from .zalo_tra_cuu import TZ, _d, _now, _url

TOP = 10
QUIET_DAYS, QUIET_MAX = 45, 400     # khách từng mua từ 2 lần, im hơn 45 ngày (cùng mốc ONE đang dùng)
WAIT_DAYS = 3                       # báo giá sửa, máy chờ lấy: chờ từ 3 ngày
WARRANTY_DAYS = 14
READY_ACTIONS = ('repair_done', 'quote_decline')
MAX_CALLS = 3


def _vnd(value) -> str:
    return f'{int(value or 0):,} đ'.replace(',', '.')


def _qty(value) -> str:
    return f'{float(value):g}'


def _days(now, at) -> int:
    return (now.date() - at.astimezone(TZ).date()).days


def _text(head: str, rows: list[tuple[str, str]], link: str) -> str:
    """Câu đầu, tối đa TOP dòng, dòng còn lại, link mở đúng màn trong app."""
    out = [head] + [f'{i}. {name}: {value}' for i, (name, value) in enumerate(rows[:TOP], 1)]
    if len(rows) > TOP:
        out.append(f'… còn {len(rows) - TOP} dòng nữa, mở app để xem hết')
    return '\n'.join([*out, _url(link)])


# ---------- từng chủ đề ----------

def _debt_top(session, user, now):
    rows = finance_reports.customers(session, user)
    if not rows:
        return 'Không có khách nào đang nợ.'
    total = sum(int(r['remaining']) for r in rows)
    return _text(f'{len(rows)} khách đang nợ, tổng {_vnd(total)}. Nợ nhiều nhất:', [(r['name'], _vnd(r['remaining'])) for r in rows],
                 '/cong-no-khach-hang')


def _debt_overdue(session, user, now):
    from . import debt_reminder
    d = debt_reminder.build(session, user, now.date())   # cùng danh sách tab Quá hạn
    if not d['items']:
        return 'Không có khách nào nợ quá hạn.'
    return _text(f"{len(d['items'])} khách nợ quá hạn, tổng {_vnd(d['total'])}:",
                 [(i['name'], f"{_vnd(i['amount'])}, quá {i['days']} ngày") for i in d['items']], '/cong-no-khach-hang?tab=qua-han')


def _supplier_debt(session, user, now):
    rows = [r for r in supplier_debts.search(session, user) if r['remaining'] > 0]
    if not rows:
        return 'Công ty không còn nợ nhà cung cấp nào.'
    return _text(f"Đang nợ {len(rows)} nhà cung cấp, tổng {_vnd(sum(r['remaining'] for r in rows))}:",
                 [(r['name'], _vnd(r['remaining'])) for r in rows], '/cong-no-ncc')


def _quiet(session, user, now):
    """Lần mua = đơn bán đã chốt hoặc phiếu dịch vụ đã xong."""
    seen = {}
    at = func.coalesce(SalesOrder.confirmed_at, SalesOrder.created_at)
    for stmt in (select(SalesOrder.customer_code, func.count(), func.max(at)).where(SalesOrder.status.not_in(('NHAP', 'DA_HUY'))).group_by(SalesOrder.customer_code),
                 select(ServiceTicket.customer_code, func.count(), func.max(func.coalesce(ServiceTicket.priced_at, ServiceTicket.created_at)))
                 .where(ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG'))).group_by(ServiceTicket.customer_code)):
        for code, n, last in session.execute(stmt):
            old = seen.get(code, (0, last))
            seen[code] = (old[0] + n, max(old[1], last))
    quiet = {c: (n, _days(now, last)) for c, (n, last) in seen.items() if n >= 2 and QUIET_DAYS < _days(now, last) <= QUIET_MAX}
    names = dict(session.execute(select(Customer.code, Customer.name).where(
        Customer.code.in_(quiet), Customer.status == 'DANG_DUNG', Customer.is_walk_in.is_(False))).all()) if quiet else {}
    rows = sorted(((names[c], n, days) for c, (n, days) in quiet.items() if c in names), key=lambda r: (-r[1], -r[2], r[0]))
    if not rows:
        return f'Không có khách quen nào ngừng mua quá {QUIET_DAYS} ngày.'
    return _text(f'{len(rows)} khách từng mua từ 2 lần, đã hơn {QUIET_DAYS} ngày chưa quay lại. Khách mua nhiều lần xếp trước:',
                 [(name, f'{days} ngày, từng mua {n} lần') for name, n, days in rows], '/khach-hang/nhac-muc')


def _restock(session, user, now):
    from .stock_min_levels import low_stock_query
    rows = session.execute(low_stock_query()).mappings().all()
    if not rows:
        return 'Không có mã nào dưới mức tồn tối thiểu.'
    return _text(f'{len(rows)} mã đã chạm mức tồn tối thiểu, cần nhập:',
                 [(f"{r['product_code']} {r['name']}", f"còn {_qty(r['qty'])}, tối thiểu {_qty(r['min_qty'])} (kho {r['warehouse_code']})") for r in rows],
                 '/ton-kho?canh-bao=1')


def _slow(session, user, now):
    """Cùng cách tính cảnh báo Chậm luân chuyển: nhập đã lâu, không có phiếu xuất trong ALERT_SLOW_STOCK_DAYS ngày. Không nói giá vốn."""
    cutoff = now.date() - timedelta(days=ALERT_SLOW_STOCK_DAYS)
    b, led = StockBalance, StockLedger
    first = (select(led.warehouse_code, led.product_code, func.min(StockDoc.doc_date).label('day')).join(StockDoc, StockDoc.id == led.doc_id)
             .where(StockDoc.status == 'DA_GHI', led.is_reversal.is_(False), led.qty_in > 0).group_by(led.warehouse_code, led.product_code).subquery())
    recent = exists(select(led.id).join(StockDoc, StockDoc.id == led.doc_id).where(
        led.warehouse_code == b.warehouse_code, led.product_code == b.product_code, StockDoc.kind == 'PX', StockDoc.status == 'DA_GHI',
        led.is_reversal.is_(False), led.qty_out > 0, StockDoc.doc_date >= cutoff))
    rows = session.execute(select(b.product_code, Product.name, b.qty, b.warehouse_code, first.c.day).join(Product, Product.code == b.product_code)
                           .join(Warehouse, Warehouse.code == b.warehouse_code)
                           .join(first, (first.c.warehouse_code == b.warehouse_code) & (first.c.product_code == b.product_code))
                           .where(Warehouse.kind == 'KHO', b.qty > 0, first.c.day < cutoff, ~recent)
                           .order_by((b.qty * b.avg_cost).desc(), b.product_code)).all()
    if not rows:
        return f'Không có mã nào nằm kho quá {ALERT_SLOW_STOCK_DAYS} ngày không xuất.'
    return _text(f'{len(rows)} mã nằm kho, {ALERT_SLOW_STOCK_DAYS} ngày qua không xuất. Hàng giá trị lớn xếp trước:',
                 [(f'{r.product_code} {r.name}', f'còn {_qty(r.qty)} (kho {r.warehouse_code}), nhập từ {_d(r.day)}') for r in rows], '/ton-kho')


def _repair_quotes(session, user, now):
    v, t = RepairQuoteVersion, ServiceTicket
    rows = session.execute(select(t.number, Customer.name, v.sent_at, v.snapshot).join(t, t.id == v.ticket_id).join(Customer, Customer.code == t.customer_code)
                           .where(v.status == 'CHO', v.sent_at <= now - timedelta(days=WAIT_DAYS), t.status.not_in(('HOAN_THANH', 'DA_DONG', 'DA_HUY')))
                           .order_by(v.sent_at, v.id)).all()
    if not rows:
        return f'Không có báo giá sửa nào khách chưa trả lời quá {WAIT_DAYS} ngày.'
    out = []
    for r in rows:
        total = ((r.snapshot or {}).get('chosen') or {}).get('total')
        out.append((f'{r.number} {r.name}', f'chờ {_days(now, r.sent_at)} ngày' + (f', {_vnd(total)}' if total else '')))
    return _text(f'{len(rows)} báo giá sửa khách chưa trả lời từ {WAIT_DAYS} ngày:', out, '/cac-bao-gia')


def _machines(session, user, now):
    t = ServiceTicket
    done = (select(ServiceStep.ticket_id, func.max(ServiceStep.at).label('at')).where(ServiceStep.action.in_(READY_ACTIONS))
            .group_by(ServiceStep.ticket_id).subquery())
    since = func.coalesce(done.c.at, t.updated_at)
    rows = session.execute(select(t.number, Customer.name, since.label('since')).join(Customer, Customer.code == t.customer_code)
                           .outerjoin(done, done.c.ticket_id == t.id).where(t.status == 'TAM_DUNG', t.hold_reason == 'SUA_XONG_CHO_TRA')
                           .order_by(since, t.id)).all()
    if not rows:
        return 'Không có máy sửa xong nào chờ trả khách.'
    return _text(f'{len(rows)} máy đã xong, chờ trả khách:', [(f'{r.number} {r.name}', f'{_days(now, r.since)} ngày') for r in rows], '/dich-vu')


def _warranty(session, user, now):
    today, e = now.date(), Equipment
    rows = session.execute(select(Customer.name, func.count(), func.min(e.warranty_until)).join(Customer, Customer.code == e.customer_code)
                           .where(e.active.is_(True), e.warranty_void_on.is_(None), e.warranty_until.between(today, today + timedelta(days=WARRANTY_DAYS)))
                           .group_by(Customer.code, Customer.name).order_by(func.min(e.warranty_until), Customer.name)).all()
    if not rows:
        return f'Không có máy nào hết bảo hành trong {WARRANTY_DAYS} ngày tới.'
    return _text(f'{len(rows)} khách có máy hết bảo hành trong {WARRANTY_DAYS} ngày tới:',
                 [(name, f'{n} máy, sớm nhất {_d(until)}') for name, n, until in rows], '/thiet-bi')


def _late(session, user, now):
    from . import truong_nhom
    from .models import User
    tasks = sorted((t for t in truong_nhom.open_tasks(session) if t.item_key not in truong_nhom.NO_DUE and t.due_at and t.due_at < now),
                   key=lambda t: t.due_at)
    if truong_nhom.active(session) is None:
        return 'Trưởng nhóm AI đang tắt nên app không theo dõi hạn từng việc.\n' + _url('/nhan-vien-ao')
    if not tasks:
        return 'Không có việc nào quá hạn.'
    names = dict(session.execute(select(User.id, User.full_name)).all())
    return _text(f'{len(tasks)} việc quá hạn, trễ lâu nhất trước:',
                 [(f'{t.number} {t.title}'.strip(), f"{names.get(t.owner_id, 'chưa giao')}, {truong_nhom.when(t, now).lower()}") for t in tasks], '/doi-ai')


TOPICS = {'no_nhieu_nhat': ('khách nào nợ nhiều nhất, tổng khách nợ', _debt_top), 'no_qua_han': ('khách nợ quá hạn', _debt_overdue),
          'no_nha_cung_cap': ('công ty nợ nhà cung cấp', _supplier_debt), 'khach_lau_khong_mua': ('khách quen lâu không mua', _quiet),
          'can_nhap_hang': ('hàng sắp hết, cần nhập gì', _restock), 'hang_ton_lau': ('hàng nằm kho lâu không bán', _slow),
          'bao_gia_sua_cho_khach': ('báo giá sửa khách chưa trả lời', _repair_quotes), 'may_cho_tra': ('máy sửa xong khách chưa lấy', _machines),
          'sap_het_bao_hanh': ('khách có máy sắp hết bảo hành', _warranty), 'viec_qua_han': ('việc trễ hạn của cả đội', _late)}
ABILITY = 'câu tổng hợp cả công ty (ai nợ nhiều nhất, nợ quá hạn, cần nhập gì, hàng tồn lâu, khách lâu không mua, việc quá hạn...)'
RULE = f"""- Câu hỏi tổng hợp cả công ty thuộc một chủ đề của tong_hop thì dùng tong_hop. App tự tính và gửi nguyên văn cho người hỏi:
  bạn không chép lại, không nói số. Không còn gì khác để trả lời thì viết đúng một chữ {one_hoi.DONE}.
  Khách mua nhiều nhất, hàng bán chạy, doanh thu thì dùng công cụ phân tích.
"""
TOOL = dict(type='function', function=dict(
    name='tong_hop', description='App tự tính câu tổng hợp về công ty và gửi thẳng cho người hỏi. Chủ đề: '
    + '; '.join(f'{k} = {label}' for k, (label, _) in TOPICS.items()) + '.',
    parameters=dict(type='object', required=['chu_de'], additionalProperties=False,
                    properties=dict(chu_de=dict(type='string', enum=list(TOPICS))))))


def enabled(user) -> bool:
    return bool(user is not None and user.active and 'director' in (user.roles or []))


def answer(session, user, topic: str, now=None) -> str:
    return TOPICS[topic][1](session, user, now or _now())


def handler(session, user, send, sent: list[str]):
    """Công cụ tong_hop cho một tin Zalo. `sent`: các câu đã gửi nguyên văn trong tin này (không gửi trùng)."""
    calls = []

    def run(args):
        topic = str(args.get('chu_de') or '')
        if topic not in TOPICS:
            return dict(loi='Chủ đề chưa có. Chọn một trong: ' + ', '.join(TOPICS))
        if len(calls) >= MAX_CALLS:
            return dict(loi='Đã hỏi đủ số lần cho tin này.')
        calls.append(topic)
        text = answer(session, user, topic)
        if text not in sent:
            send(text if len(text) <= one_hoi.MAX_TEXT else text[:one_hoi.MAX_TEXT - 30].rstrip() + '\n… (mở app để xem hết)')
        return dict(da_gui_nguyen_van=True)
    return run
