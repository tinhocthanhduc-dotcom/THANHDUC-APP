"""Trợ lý Zalo · phân tích tự do (TUẤN duyệt 27/12/2026, đợt 1 "Bot Zalo nối thẳng đội AI").

Ba công cụ chỉ đọc để AI trả lời câu hỏi kiểu "tháng này doanh thu giảm ở đâu", "thợ nào làm nhanh nhất",
"hàng gì bán chạy". Mỗi công cụ tự tính sẵn tổng, chênh lệch, phần trăm cho hai kỳ, AI chỉ đọc lại và giải thích.
- Chỉ SELECT, không ghi gì. Không giá vốn/lãi trừ người xem được giá vốn (security.can_see_cost: kế toán, GĐ).
- Quyền theo đúng vai trò tài khoản app của người hỏi (giống zalo_tra_cuu.rights):
  doanh thu: kế toán/GĐ cả công ty; kinh doanh chỉ đơn mình lập, không dịch vụ.
  phiếu dịch vụ: văn phòng (điều phối, lễ tân, kho, kế toán) cả đội; thợ chỉ phiếu của mình. Không có tiền.
  hàng bán: kho, kinh doanh, kế toán. Chỉ số lượng, không tiền.
- Doanh thu chưa VAT: bán hàng theo dòng phiếu giao (trừ dòng trả hàng), dịch vụ theo phiếu đã tính tiền
  (THU_TIEN, hoàn thành/đóng) như zalo_tra_cuu.tool_revenue và Tổng quan.
"""
from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, String, cast, func, literal, select, union_all
from sqlalchemy.orm import Session

from . import service_tickets
from .dashboard import _service_revenue
from .models import (Customer, Product, SalesDelivery, SalesDeliveryLine, SalesOrder, SalesOrderLine, SalesReturn,
                     SalesReturnLine, ServiceStep, ServiceTicket, StockBalance, User)
from .sales_reports import _window
from .security import can_see_cost, has_role
from .zalo_tra_cuu import TZ, _d, _url

TOP = 8
MAX_DAYS = 400
KIND_LABELS = {'MUC_DINH_KY': 'Mực định kỳ', 'SUA_TAI_CHO': 'Sửa tại chỗ', 'MANG_VE': 'Mang về xưởng',
               'GIAO_HANG': 'Giao hàng', 'BAO_HANH': 'Bảo hành'}
PERIOD_KEYS = {'hom_nay': 'hôm nay', 'hom_qua': 'hôm qua', 'tuan_nay': 'tuần này', 'tuan_truoc': 'tuần trước',
               'thang_nay': 'tháng này', 'thang_truoc': 'tháng trước', 'quy_nay': 'quý này', 'nam_nay': 'năm nay'}
COMPARE = {'tu_dong': 'tự chọn', 'ky_truoc': 'kỳ liền trước', 'cung_ky_nam_truoc': 'cùng kỳ năm trước', 'khong': 'không so sánh'}
MONEY_DIMS = {'loai': 'loại (bán hàng / từng loại dịch vụ)', 'khach': 'khách', 'nhom_hang': 'nhóm hàng', 'nhan_vien': 'nhân viên'}
TICKET_DIMS = {'tho': 'thợ', 'loai': 'loại phiếu', 'khach': 'khách'}
GOODS_DIMS = {'ma_hang': 'mã hàng', 'nhom_hang': 'nhóm hàng'}
ABILITY = 'phân tích tự do (so sánh kỳ, tăng giảm vì sao, xếp hạng, xu hướng)'


def _now():
    return datetime.now(TZ)


# ---------- Quyền ----------

def rights(user: User, q=None) -> dict:
    """q: zalo_quyen.Rights. Tiền theo đúng quyền doanh thu của Trợ lý Zalo; hàng ô Phân tích tắt thì không có công cụ nào."""
    from . import zalo_tra_cuu
    t = zalo_tra_cuu.rights(user, q)
    use = q is None or q.ok('phan_tich')
    return dict(money_all=use and t['revenue_all'], money_own=use and t['revenue_own'], profit=use and can_see_cost(user),
                tickets_all=use and t['tickets_all'], tickets_own=use and t['tickets_own'],
                goods=use and t['lookup'] and has_role(user, 'warehouse', 'sales', 'finance'))


# ---------- Kỳ ----------

def _month_end(d: date) -> date:
    return d.replace(day=monthrange(d.year, d.month)[1])


def parse_period(raw: str, today: date | None = None) -> tuple[date, date, str] | None:
    """Mã kỳ (hom_nay, thang_truoc...), 'YYYY-MM', hoặc 'YYYY-MM-DD..YYYY-MM-DD'. Sai thì None."""
    today = today or _now().date()
    key = str(raw or '').strip().lower() or 'thang_nay'
    monday = today - timedelta(days=today.weekday())
    if key in PERIOD_KEYS:
        label = PERIOD_KEYS[key]
        if key == 'hom_nay':
            return today, today, label
        if key == 'hom_qua':
            return today - timedelta(days=1), today - timedelta(days=1), label
        if key == 'tuan_nay':
            return monday, today, label
        if key == 'tuan_truoc':
            return monday - timedelta(days=7), monday - timedelta(days=1), label
        if key == 'thang_nay':
            return today.replace(day=1), today, label
        if key == 'thang_truoc':
            end = today.replace(day=1) - timedelta(days=1)
            return end.replace(day=1), end, label
        if key == 'quy_nay':
            return date(today.year, (today.month - 1) // 3 * 3 + 1, 1), today, label
        return date(today.year, 1, 1), today, label
    try:
        if '..' in key:
            a, b = (date.fromisoformat(x.strip()) for x in key.split('..', 1))
        elif len(key) == 7:
            a = date.fromisoformat(key + '-01')
            b = min(_month_end(a), today) if a <= today else _month_end(a)
        else:
            a = b = date.fromisoformat(key)
    except ValueError:
        return None
    if a > b or (b - a).days > MAX_DAYS:
        return None
    return a, b, f'{_d(a)}–{_d(b)}' if a != b else _d(a)


def _shift_month(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def compare_period(start: date, end: date, how: str) -> tuple[date, date, str] | None:
    """Kỳ để so. Tự chọn: kỳ bắt đầu ngày 1 trong một tháng thì so cùng ngày của tháng trước, còn lại lùi đúng độ dài."""
    how = how if how in COMPARE else 'tu_dong'
    if how == 'khong':
        return None
    if how == 'cung_ky_nam_truoc':
        a, b = _shift_month(start, -12), _shift_month(end, -12)
        return a, b, 'cùng kỳ năm trước'
    if how == 'tu_dong' and start.day == 1 and (start.year, start.month) == (end.year, end.month):
        a = _shift_month(start, -1)
        b = _month_end(a) if end == _month_end(end) else _shift_month(end, -1)
        return a, b, 'cùng kỳ tháng trước'
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1), 'kỳ liền trước'


def _periods(ky, so_voi):
    cur = parse_period(ky)
    if cur is None:
        return None, None, dict(loi='Kỳ không hợp lệ. Dùng: ' + ', '.join(PERIOD_KEYS) + ", 'YYYY-MM' hoặc 'YYYY-MM-DD..YYYY-MM-DD' (tối đa 400 ngày).")
    prev = compare_period(cur[0], cur[1], str(so_voi or ''))
    return cur, prev, None


def _span(cur, prev) -> dict:
    out = dict(ky=cur[2], tu=_d(cur[0]), den=_d(cur[1]))
    if prev:
        out.update(so_voi=prev[2], so_voi_tu=_d(prev[0]), so_voi_den=_d(prev[1]))
    return out


def _pct(a: int | float, b: int | float):
    return round((a - b) * 100 / abs(b), 1) if b else None


def _compare_rows(cur: dict, prev: dict, names: dict, unit: str) -> dict:
    """cur/prev: khóa → số. Trả lớn nhất kỳ này, tăng nhiều nhất, giảm nhiều nhất (đã tính chênh lệch)."""
    keys = set(cur) | set(prev)

    def row(k):
        a, b = cur.get(k, 0), prev.get(k, 0)
        return {'ten': names.get(k, k or 'Khác'), f'ky_nay_{unit}': a, f'ky_so_sanh_{unit}': b, 'chenh': a - b, 'phan_tram': _pct(a, b)}
    rows = [row(k) for k in keys]
    top = sorted((r for r in rows if r[f'ky_nay_{unit}']), key=lambda r: -r[f'ky_nay_{unit}'])[:TOP]
    up = sorted((r for r in rows if r['chenh'] > 0), key=lambda r: -r['chenh'])[:TOP]
    down = sorted((r for r in rows if r['chenh'] < 0), key=lambda r: r['chenh'])[:TOP]
    return dict(lon_nhat_ky_nay=top, tang_nhieu_nhat=up, giam_nhieu_nhat=down, so_nhom=len(keys))


def _num(v) -> int | float:
    v = Decimal(v or 0)
    return int(v) if v == v.to_integral_value() else float(v)


# ---------- 1. Doanh thu ----------

def _money_facts(user: User, r: dict, start: date, end: date):
    group = func.coalesce(func.nullif(Product.group_name, ''), 'Khác')
    sales = (select(literal('GH').label('src'), SalesDelivery.id.label('doc'), literal('Bán hàng').label('loai'),
                    SalesOrder.customer_code.label('khach'), group.label('nhom'), SalesOrder.created_by.label('nv'),
                    SalesDeliveryLine.amount.label('tien'))
             .join(SalesDelivery, SalesDelivery.id == SalesDeliveryLine.delivery_id)
             .join(SalesOrder, SalesOrder.id == SalesDeliveryLine.order_id)
             .join(SalesOrderLine, (SalesOrderLine.order_id == SalesDeliveryLine.order_id) & (SalesOrderLine.line_no == SalesDeliveryLine.order_line_no))
             .outerjoin(Product, Product.code == SalesOrderLine.product_code)
             .where(SalesDelivery.status == 'DA_GIAO', *_window(SalesDelivery.delivered_at, start, end)))
    returns = (select(literal('TH'), SalesReturn.id, literal('Bán hàng'), SalesOrder.customer_code, group, SalesOrder.created_by,
                      -SalesReturnLine.amount)
               .join(SalesReturn, SalesReturn.id == SalesReturnLine.return_id)
               .join(SalesOrder, SalesOrder.id == SalesReturnLine.order_id)
               .join(SalesOrderLine, (SalesOrderLine.order_id == SalesReturnLine.order_id) & (SalesOrderLine.line_no == SalesReturnLine.order_line_no))
               .outerjoin(Product, Product.code == SalesOrderLine.product_code)
               .where(SalesReturn.status == 'DA_NHAN', *_window(SalesReturn.returned_at, start, end)))
    if r['money_own']:
        sales = sales.where(SalesOrder.created_by == user.id)
        returns = returns.where(SalesOrder.created_by == user.id)
        return union_all(sales, returns).subquery()
    kind = func.coalesce(ServiceTicket.kind, 'KHAC')
    services = (select(literal('DV'), ServiceTicket.id, cast(kind, String), ServiceTicket.customer_code, cast(kind, String),
                       ServiceTicket.assignee_id, func.coalesce(ServiceTicket.subtotal, 0))
                .where(*_service_revenue(), *_window(ServiceTicket.priced_at, start, end)))
    return union_all(sales, returns, services).subquery()


def _money_group(session, user, r, start, end, dim):
    facts = _money_facts(user, r, start, end)
    col = {'loai': facts.c.loai, 'khach': facts.c.khach, 'nhom_hang': facts.c.nhom, 'nhan_vien': facts.c.nv}[dim]
    with session.no_autoflush:
        rows = session.execute(select(col, func.sum(facts.c.tien)).group_by(col)).all()
        docs = session.execute(select(func.count(func.distinct(facts.c.src + cast(facts.c.doc, String))))).scalar()
    return {k: int(v or 0) for k, v in rows}, int(docs or 0)


def _money_names(session, dim, keys) -> dict:
    keys = [k for k in keys if k is not None]
    if dim == 'khach' and keys:
        return dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_(keys))).all())
    if dim == 'nhan_vien' and keys:
        return dict(session.execute(select(User.id, User.full_name).where(User.id.in_(keys))).all())
    if dim in ('loai', 'nhom_hang'):
        return {k: (f'Dịch vụ · {KIND_LABELS[k]}' if dim == 'nhom_hang' else KIND_LABELS[k]) for k in keys if k in KIND_LABELS} | (
            {'KHAC': 'Dịch vụ khác'})
    return {}


def tool_money(session: Session, user: User, r: dict, ky: str, so_voi: str = '', theo: str = 'loai') -> dict:
    if not (r['money_all'] or r['money_own']):
        return dict(loi='Anh/chị không có quyền xem doanh thu.')
    theo = theo if theo in MONEY_DIMS else 'loai'
    if theo == 'nhan_vien' and r['money_own']:
        return dict(loi='Kinh doanh chỉ xem doanh số của mình, không xếp theo nhân viên.')
    cur, prev, err = _periods(ky, so_voi)
    if err:
        return err
    a, docs_a = _money_group(session, user, r, cur[0], cur[1], theo)
    b, docs_b = _money_group(session, user, r, prev[0], prev[1], theo) if prev else ({}, 0)
    names = _money_names(session, theo, set(a) | set(b))
    total_a, total_b = sum(a.values()), sum(b.values())
    out = dict(**_span(cur, prev), pham_vi='doanh số đơn của tôi (chưa VAT)' if r['money_own'] else 'cả công ty, chưa VAT',
               theo=MONEY_DIMS[theo], tong=dict(ky_nay=total_a, ky_so_sanh=total_b if prev else None,
                                                chenh=total_a - total_b if prev else None, phan_tram=_pct(total_a, total_b) if prev else None),
               so_chung_tu=dict(ky_nay=docs_a, ky_so_sanh=docs_b if prev else None), **_compare_rows(a, b, names, 'tien'))
    if r['profit']:
        from .profit_report import _gross

        def gross(p):
            g = _gross(session, p[0], p[1])
            return dict(doanh_thu=g['revenue'], gia_von=g['cost'], lai_gop=g['gross'], ty_le_lai_gop=g['rate'])
        out['lai_gop'] = dict(ky_nay=gross(cur), ky_so_sanh=gross(prev) if prev else None,
                              ghi_chu='Theo báo cáo Lãi gộp (dịch vụ tính theo dòng phiếu, có cả phiếu miễn phí).')
    out['link'] = _url('/tong-quan')
    return out


# ---------- 2. Phiếu dịch vụ ----------

def _done_tickets(user, r, start, end):
    done_at = (select(ServiceStep.ticket_id, func.min(ServiceStep.at).label('at'))
               .where(ServiceStep.action == 'transition', ServiceStep.to_status == 'HOAN_THANH')
               .group_by(ServiceStep.ticket_id).subquery())
    stmt = (select(ServiceTicket.id, ServiceTicket.assignee_id, ServiceTicket.kind, ServiceTicket.customer_code,
                   ServiceTicket.created_at, done_at.c.at)
            .join(done_at, done_at.c.ticket_id == ServiceTicket.id)
            .where(ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG')), *_window(done_at.c.at, start, end)))
    if r['tickets_own']:
        stmt = stmt.where(ServiceTicket.assignee_id == user.id)
    return stmt


def _ticket_stats(session, user, r, start, end, theo):
    key = {'tho': 1, 'loai': 2, 'khach': 3}[theo]
    stats = {}
    ids = {}
    with session.no_autoflush:
        for row in session.execute(_done_tickets(user, r, start, end)):
            k = row[key] if key != 2 else (row[2] or 'KHAC')
            s = stats.setdefault(k, dict(phieu=0, gio=[]))
            s['phieu'] += 1
            if row.created_at and row.at and row.at >= row.created_at:
                s['gio'].append((row.at - row.created_at).total_seconds() / 3600)
            ids[row.id] = k
        back = {}
        if ids:  # phiếu bảo hành mở lại từ phiếu đã làm trong kỳ = khách báo lại
            for (of_id,) in session.execute(select(ServiceTicket.warranty_of_id).where(ServiceTicket.warranty_of_id.in_(list(ids)))):
                back[ids[of_id]] = back.get(ids[of_id], 0) + 1
    out = {}
    for k, s in stats.items():
        hours = sorted(s['gio'])
        mid = hours[len(hours) // 2] if hours else None
        out[k] = dict(phieu=s['phieu'], gio_xu_ly_trung_vi=round(mid, 1) if mid is not None else None, khach_bao_lai=back.get(k, 0))
    return out


def tool_tickets(session: Session, user: User, r: dict, ky: str, so_voi: str = '', theo: str = 'tho') -> dict:
    if not (r['tickets_all'] or r['tickets_own']):
        return dict(loi='Anh/chị không có quyền xem phiếu dịch vụ.')
    theo = theo if theo in TICKET_DIMS else 'tho'
    if theo == 'tho' and r['tickets_own']:
        theo = 'loai'  # thợ chỉ xem phiếu của mình
    cur, prev, err = _periods(ky, so_voi)
    if err:
        return err
    a = _ticket_stats(session, user, r, cur[0], cur[1], theo)
    b = _ticket_stats(session, user, r, prev[0], prev[1], theo) if prev else {}
    keys = set(a) | set(b)
    if theo == 'tho':
        names = dict(session.execute(select(User.id, User.full_name).where(User.id.in_([k for k in keys if k]))).all()) if keys else {}
        names[None] = 'Chưa giao thợ'
    elif theo == 'khach':
        names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_(list(keys))))) if keys else {}
    else:
        names = {**KIND_LABELS, 'KHAC': 'Khác'}
    rows = []
    for k in keys:
        x, y = a.get(k, {}), b.get(k, {})
        rows.append(dict(ten=names.get(k, k), phieu_xong=x.get('phieu', 0), phieu_xong_ky_so_sanh=y.get('phieu', 0) if prev else None,
                         gio_xu_ly_trung_vi=x.get('gio_xu_ly_trung_vi'), gio_xu_ly_ky_so_sanh=y.get('gio_xu_ly_trung_vi') if prev else None,
                         khach_bao_lai=x.get('khach_bao_lai', 0)))
    rows.sort(key=lambda z: -z['phieu_xong'])
    now = _now()
    open_q = select(func.count(), func.count().filter(ServiceTicket.due_at < now)).select_from(ServiceTicket).where(
        ServiceTicket.status.in_(service_tickets.OPEN))
    if r['tickets_own']:
        open_q = open_q.where(ServiceTicket.assignee_id == user.id)
    n_open, n_late = session.execute(open_q).one()
    total_a = sum(x['phieu'] for x in a.values())
    total_b = sum(x['phieu'] for x in b.values())
    return dict(**_span(cur, prev), pham_vi='phiếu của tôi' if r['tickets_own'] else 'cả đội', theo=TICKET_DIMS[theo],
                tong_phieu_xong=dict(ky_nay=total_a, ky_so_sanh=total_b if prev else None, phan_tram=_pct(total_a, total_b) if prev else None),
                chi_tiet=rows[:TOP * 2], dang_mo_hien_tai=dict(phieu=int(n_open), qua_han=int(n_late)),
                giai_thich='Giờ xử lý = từ lúc tạo phiếu tới lúc báo hoàn thành (trung vị). Khách báo lại = phiếu bảo hành mở từ phiếu đã làm trong kỳ.',
                link=_url('/dieu-phoi' if r['tickets_all'] else '/tho'))


# ---------- 3. Hàng bán (số lượng) ----------

def _goods_qty(session, start, end, theo):
    key = SalesOrderLine.product_code if theo == 'ma_hang' else func.coalesce(func.nullif(Product.group_name, ''), 'Khác')
    sold = (select(key.label('k'), SalesDeliveryLine.qty.label('qty'))
            .join(SalesDelivery, SalesDelivery.id == SalesDeliveryLine.delivery_id)
            .join(SalesOrderLine, (SalesOrderLine.order_id == SalesDeliveryLine.order_id) & (SalesOrderLine.line_no == SalesDeliveryLine.order_line_no))
            .join(Product, Product.code == SalesOrderLine.product_code)
            .where(SalesDelivery.status == 'DA_GIAO', *_window(SalesDelivery.delivered_at, start, end)))
    back = (select(key, -SalesReturnLine.qty)
            .join(SalesReturn, SalesReturn.id == SalesReturnLine.return_id)
            .join(SalesOrderLine, (SalesOrderLine.order_id == SalesReturnLine.order_id) & (SalesOrderLine.line_no == SalesReturnLine.order_line_no))
            .join(Product, Product.code == SalesOrderLine.product_code)
            .where(SalesReturn.status == 'DA_NHAN', *_window(SalesReturn.returned_at, start, end)))
    facts = union_all(sold, back).subquery()
    with session.no_autoflush:
        return {k: _num(v) for k, v in session.execute(select(facts.c.k, func.sum(facts.c.qty)).group_by(facts.c.k)) if v}


def tool_goods(session: Session, user: User, r: dict, ky: str, so_voi: str = '', theo: str = 'ma_hang', ban_cham: bool = False) -> dict:
    if not r['goods']:
        return dict(loi='Anh/chị không có quyền xem phân tích hàng bán.')
    theo = theo if theo in GOODS_DIMS else 'ma_hang'
    cur, prev, err = _periods(ky, so_voi)
    if err:
        return err
    if ban_cham:
        theo = 'ma_hang'
    a = _goods_qty(session, cur[0], cur[1], theo)
    if ban_cham:  # còn tồn mà kỳ này không bán được cái nào, tồn nhiều nhất trước
        stock = (select(StockBalance.product_code, func.sum(StockBalance.qty).label('ton'))
                 .group_by(StockBalance.product_code).having(func.sum(StockBalance.qty) > 0).subquery())
        rows = session.execute(select(Product.code, Product.name, stock.c.ton).join(stock, stock.c.product_code == Product.code)
                               .where(Product.active.is_(True), Product.code.not_in(list(a) or [''])).order_by(stock.c.ton.desc()).limit(TOP * 2)).all()
        return dict(**_span(cur, None), ket_qua=[dict(ma=c, ten=n, ton_hien_tai=_num(t)) for c, n, t in rows],
                    giai_thich='Mã đang còn tồn (cộng các kho) mà trong kỳ không giao bán được cái nào.', link=_url('/ton-kho'))
    b = _goods_qty(session, prev[0], prev[1], theo) if prev else {}
    names = {}
    if theo == 'ma_hang':
        keys = list(set(a) | set(b))
        names = {c: f'{c} {n}' for c, n in session.execute(select(Product.code, Product.name).where(Product.code.in_(keys)))} if keys else {}
    return dict(**_span(cur, prev), theo=GOODS_DIMS[theo], don_vi='số lượng đã giao trừ trả lại',
                tong=dict(ky_nay=_num(sum(a.values())), ky_so_sanh=_num(sum(b.values())) if prev else None),
                **_compare_rows(a, b, names, 'sl'), link=_url('/ton-kho'))


# ---------- Định nghĩa cho AI ----------

_KY = dict(type='string', description="Kỳ: hom_nay, hom_qua, tuan_nay, tuan_truoc, thang_nay, thang_truoc, quy_nay, nam_nay, "
           "'YYYY-MM' (một tháng) hoặc 'YYYY-MM-DD..YYYY-MM-DD'")
_SO_VOI = dict(type='string', enum=list(COMPARE), description='So với kỳ nào. tu_dong: tháng đang chạy so cùng ngày tháng trước, '
               'kỳ khác so kỳ liền trước cùng độ dài.')


def _fn(name, desc, props, required):
    return dict(type='function', function=dict(name=name, description=desc, parameters=dict(
        type='object', properties=props, required=required, additionalProperties=False)))


T_MONEY = _fn('phan_tich_doanh_thu', 'Phân tích DOANH THU chưa VAT hai kỳ: tổng, chênh lệch, %, nhóm lớn nhất, tăng nhiều nhất, giảm nhiều nhất. '
              'Gọi lại với "theo" khác để tìm nguyên nhân (ví dụ theo loai rồi theo khach). Có lãi gộp nếu người hỏi được xem.',
              dict(ky=_KY, so_voi=_SO_VOI, theo=dict(type='string', enum=list(MONEY_DIMS))), ['ky', 'so_voi', 'theo'])
T_TICKETS = _fn('phan_tich_phieu', 'Phân tích PHIẾU DỊCH VỤ đã hoàn thành hai kỳ: số phiếu, giờ xử lý trung vị, khách báo lại, theo thợ/loại/khách; '
                'kèm số phiếu đang mở và quá hạn lúc này. Không có tiền.',
                dict(ky=_KY, so_voi=_SO_VOI, theo=dict(type='string', enum=list(TICKET_DIMS))), ['ky', 'so_voi', 'theo'])
T_GOODS = _fn('phan_tich_hang', 'Phân tích HÀNG BÁN theo số lượng hai kỳ (bán chạy, tăng, giảm) theo mã hoặc nhóm hàng. '
              'ban_cham=true: mã còn tồn mà kỳ đó không bán được. Không có tiền.',
              dict(ky=_KY, so_voi=_SO_VOI, theo=dict(type='string', enum=list(GOODS_DIMS)), ban_cham=dict(type='boolean')),
              ['ky', 'so_voi', 'theo', 'ban_cham'])

RULE = """- Câu hỏi phân tích (so với kỳ trước, tăng giảm vì sao, ai/cái gì nhiều nhất, xu hướng) thì dùng các công cụ phan_tich_*.
  Muốn tìm nguyên nhân thì gọi thêm với "theo" khác (loại, khách, nhóm hàng, nhân viên, thợ). Nói rõ kỳ và kỳ so sánh.
  Đọc đúng số và phần trăm công cụ trả về, không tự cộng trừ. Nguyên nhân chỉ nêu điều số liệu cho thấy, không đoán thêm.
"""


def build(session: Session, user: User, q=None) -> tuple[list, dict]:
    """Công cụ phân tích theo quyền người hỏi; không có quyền thì AI không thấy công cụ."""
    r = rights(user, q)
    tools, handlers = [], {}
    if r['money_all'] or r['money_own']:
        tools.append(T_MONEY)
        handlers['phan_tich_doanh_thu'] = lambda a: tool_money(session, user, r, a.get('ky'), a.get('so_voi'), a.get('theo'))
    if r['tickets_all'] or r['tickets_own']:
        tools.append(T_TICKETS)
        handlers['phan_tich_phieu'] = lambda a: tool_tickets(session, user, r, a.get('ky'), a.get('so_voi'), a.get('theo'))
    if r['goods']:
        tools.append(T_GOODS)
        handlers['phan_tich_hang'] = lambda a: tool_goods(session, user, r, a.get('ky'), a.get('so_voi'), a.get('theo'), bool(a.get('ban_cham')))
    return tools, handlers
