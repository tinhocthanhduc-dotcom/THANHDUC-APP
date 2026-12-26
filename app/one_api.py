"""Cổng chỉ đọc /one/v1 cho Office AI ONE (TUẤN 11/12/2026). Tài liệu: docs/one-api.md.

Thay cho việc ONE đọc thẳng database qua view one_export.* (role one_reader). Chép cách làm của marketing_api.py:
- Khóa Trợ lý AI loại 'one' (phạm vi one_read, one_cost), chỉ dùng trong máy chủ (đi qua Cloudflare → 403 AI_LOCAL_ONLY).
- Chỉ GET. Danh sách tăng dần theo (updated_at, id) với updated_since + cursor; ảnh chụp (công nợ, tồn) phân trang theo khóa.
- Không trả địa chỉ, email, ghi chú, người liên hệ, tên nhân viên, số tài khoản. SĐT và MST chỉ ở match_keys.
- Giới hạn 120 yêu cầu/phút, 20.000/ngày mỗi khóa (bảng one_rate_hits, nhiều worker không nhân đôi), 20 giây mỗi truy vấn.
- Mỗi lần đọc ghi một dòng nhật ký 'ai.one_read' (đường dẫn, tham số, số dòng; không ghi dữ liệu trả về).
- external_id trùng view one_export cũ: khách/hàng = mã, đơn = id, dòng đơn = <id đơn>:<số dòng>,
  công nợ = DB-/DV-/DK- + số chứng từ, tồn = <mã hàng>@<mã kho>.
Công thức công nợ dùng chung finance_reports._debts() với màn Công nợ khách hàng, không chép SQL.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, case, func, or_, select, text, tuple_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import ai_agent, audit
from .config import get_settings
from .db import get_session
from .errors import BusinessError
from .models import (AiKey, Customer, CustomerOpeningDebt, CustomerPhone, CustomerSite, SalesRefund, ServiceLine, OneTombstone, Product, Quote, QuoteLine,
                     SalesDelivery, SalesDeliveryLine, SalesOrder, SalesOrderLine, SalesReceipt, SalesReturn, RepairQuoteVersion, ServiceStep,
                     ServiceTicket, StockBalance, StockLedger, StockMinLevel, Warehouse)

router = APIRouter(prefix='/one/v1', tags=['Office AI ONE (chỉ đọc)'])

READ, COST = 'one_read', 'one_cost'
API_VERSION = '1'
PAGE_DEFAULT, PAGE_MAX = 500, 1000
TZ = ai_agent.TZ

QUOTE_STATUS = {'NHAP': 'draft', 'DA_GUI': 'sent', 'CHAP_NHAN': 'accepted', 'TU_CHOI': 'rejected', 'DA_HUY': 'cancelled'}
ORDER_STATUS = {'NHAP': 'draft', 'DA_CHOT': 'confirmed', 'GIAO_MOT_PHAN': 'partially_delivered', 'DA_GIAO': 'delivered',
                'DA_HUY': 'cancelled'}
TICKET_STATUS = {'HOAN_THANH': 'completed', 'DA_DONG': 'completed', 'KHONG_LAM_DUOC': 'failed', 'DA_HUY': 'cancelled'}
RECEIPT_STATUS = {'CHO_XAC_NHAN': 'pending', 'DA_XAC_NHAN': 'confirmed', 'TU_CHOI': 'rejected', 'DA_HUY': 'cancelled'}
RECEIPT_METHOD = {'TIEN_MAT': 'cash', 'CHUYEN_KHOAN': 'bank_transfer'}
DEBT_SOURCE = {'DB': 'order', 'DV': 'service_ticket', 'DK': 'opening_debt'}
CONFIRMED = ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')


# ---------- Khóa, công tắc, giới hạn ----------

def _bearer(request: Request) -> str:
    raw = request.headers.get('authorization', '')
    return raw[7:].strip() if raw.lower().startswith('bearer ') else ''


def _now():
    return ai_agent._now()


def _rate(session: Session, key: AiKey):
    """Đếm cửa sổ cố định theo phút và theo ngày (giờ VN). Upsert một dòng nên nhiều worker dùng chung một số đếm."""
    s = get_settings()
    now = _now()
    minute = now.replace(second=0, microsecond=0)
    day = datetime.combine(now.astimezone(TZ).date(), time.min, TZ)
    for win, start, limit, length in (('M', minute, s.one_rate_per_min, timedelta(minutes=1)),
                                      ('D', day, s.one_rate_per_day, timedelta(days=1))):
        hits = session.execute(text(
            'insert into one_rate_hits (key_id, win, started_at, hits) values (:k, :w, :s, 1) '
            'on conflict (key_id, win, started_at) do update set hits = one_rate_hits.hits + 1 returning hits'),
            dict(k=key.id, w=win, s=start)).scalar_one()
        if win == 'D' and hits == 1:
            session.execute(text('delete from one_rate_hits where key_id = :k and started_at < :old'),
                            dict(k=key.id, old=day - timedelta(days=2)))
        if hits > limit:
            session.commit()
            wait = max(1, int((start + length - now).total_seconds() + 0.999))
            what = f'{limit} yêu cầu/phút' if win == 'M' else f'{limit} yêu cầu/ngày'
            raise BusinessError('ONE_RATE_LIMIT', f'Quá {what} cho khóa này. Thử lại sau {wait} giây.', status=429,
                                details=dict(retry_after=wait, window='minute' if win == 'M' else 'day'),
                                headers={'Retry-After': str(wait)})
    session.commit()


def _key_dep(scope: str):
    def dep(request: Request, session: Session = Depends(get_session)) -> AiKey:
        if not get_settings().one_api_enabled:
            raise BusinessError('ONE_API_DISABLED', 'Cổng ONE đang tắt (TD_ONE_API_ENABLED).', status=503)
        key = ai_agent.authenticate(session, _bearer(request), request.headers, scope)
        _rate(session, key)
        # Mỗi yêu cầu chạy tối đa N giây; SET LOCAL hết hiệu lực khi giao dịch đọc kết thúc.
        session.execute(text(f"set local statement_timeout = '{int(get_settings().one_statement_timeout_seconds)}s'"))
        return key
    return dep


read_key = _key_dep(READ)
cost_key = _key_dep(COST)


def _has_cost(key: AiKey) -> bool:
    return COST in (key.scopes or [])


def _serve(session: Session, key: AiKey, path: str, params: dict, build):
    try:
        out = build()
    except OperationalError as exc:
        session.rollback()
        if getattr(getattr(exc, 'orig', None), 'sqlstate', None) == '57014':
            raise BusinessError('ONE_TIMEOUT', 'Truy vấn quá lâu; thử lại với limit nhỏ hơn.', status=503)
        raise
    rows = len(out.get('items', ())) if 'items' in out else 1
    session.commit()
    audit.record(session, None, 'ai.one_read', 'ai_key', str(key.id), None,
                 dict(title=f'ONE đọc {path} ({rows} dòng)', path=path, params=params, rows=rows))
    session.commit()
    return out


# ---------- Định dạng ----------

def _iso(value: datetime | None):
    return value.astimezone(TZ).isoformat() if value else None


def _day(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(TZ).date().isoformat()
    return value.isoformat()


def _qty(value) -> str | None:
    if value is None:
        return None
    d = Decimal(value).normalize()
    return format(d if d != 0 else Decimal(0), 'f')


def _int(value) -> int | None:
    return None if value is None else int(value)


def _sid(user_id) -> str | None:
    return None if user_id is None else str(user_id)


# ---------- Tham số, cursor ----------

def _since(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.strip().replace('Z', '+00:00').replace(' ', '+'))
    except ValueError:
        raise BusinessError('BAD_SINCE', 'updated_since phải là thời điểm ISO 8601 có múi giờ, vd. 2026-12-11T08:00:00+07:00.',
                            status=422)
    return value if value.tzinfo else value.replace(tzinfo=TZ)


def _limit(raw: str | None) -> int:
    if raw is None or raw == '':
        return PAGE_DEFAULT
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if not 1 <= limit <= PAGE_MAX:
        raise BusinessError('BAD_LIMIT', f'limit từ 1 đến {PAGE_MAX}.', status=422)
    return limit


def _sig(body: str) -> str:
    return hmac.new(('one-cursor:' + get_settings().secret_key).encode(), body.encode(), hashlib.sha256).hexdigest()[:16]


def encode_cursor(*parts) -> str:
    body = base64.urlsafe_b64encode(json.dumps(parts, separators=(',', ':'), default=str).encode()).decode().rstrip('=')
    return f'{body}.{_sig(body)}'


def decode_cursor(raw: str | None, n: int):
    """Chuỗi mờ có chữ ký: ONE sửa tay hoặc ghép sai đều bị 422 BAD_CURSOR."""
    if not raw:
        return None
    bad = BusinessError('BAD_CURSOR', 'cursor không đúng; dùng nguyên giá trị next_cursor đã nhận.', status=422)
    body, dot, sig = raw.partition('.')
    if not dot or not hmac.compare_digest(sig, _sig(body)):
        raise bad
    try:
        parts = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    except ValueError:
        raise bad
    if not isinstance(parts, list) or len(parts) != n:
        raise bad
    return parts


def _inc_cursor(raw):
    parts = decode_cursor(raw, 2)
    if parts is None:
        return None
    try:
        return datetime.fromisoformat(parts[0]), parts[1]
    except (TypeError, ValueError):
        raise BusinessError('BAD_CURSOR', 'cursor không đúng; dùng nguyên giá trị next_cursor đã nhận.', status=422)


def _incremental(session, stmt, ts, key_col, since, cursor, limit, key_parse=None):
    """Đọc tăng dần theo (updated_at, khóa). Trả (các dòng, next_cursor)."""
    if since is not None:
        stmt = stmt.where(ts >= since)
    if cursor is not None:
        at, last = cursor
        if key_parse is not None:
            try:
                last = key_parse(last)
            except (TypeError, ValueError):
                raise BusinessError('BAD_CURSOR', 'cursor không đúng; dùng nguyên giá trị next_cursor đã nhận.', status=422)
        stmt = stmt.where(or_(ts > at, and_(ts == at, key_col > last)))
    rows = list(session.execute(stmt.order_by(ts, key_col).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    nxt = encode_cursor(rows[-1].sort_ts.isoformat(), rows[-1].sort_key) if more and rows else None
    return rows, nxt


def _out(items, nxt):
    return dict(as_of=_iso(_now()), items=items, next_cursor=nxt)


# ---------- Bộ lọc chung ----------

def _real_customer(code_col):
    return code_col.in_(select(Customer.code).where(Customer.is_test.is_(False)))


def _listed():
    return and_(Product.is_test.is_(False), Product.code != 'MAY-CU-CARE')


def _customers_stmt():
    return select(Customer).where(Customer.is_test.is_(False), Customer.status != 'DA_GOP')


# ---------- meta ----------

@router.get('/meta')
def meta(key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    def build():
        cost = _has_cost(key)
        counts = {}
        for name, stmt in (('customers', _customers_stmt()), ('products', select(Product).where(_listed())),
                           ('quotes', _quotes_stmt()), ('orders', _orders_stmt()),
                           ('service_tickets', _tickets_stmt()), ('receipts', _receipts_stmt()),
                           ('receivables', _receivables_stmt()), ('inventory', _inventory_stmt()),
                           ('deleted', select(OneTombstone))):
            counts[name] = session.scalar(select(func.count()).select_from(stmt.subquery()))
        if cost:
            counts['product_costs'] = counts['products']
        return dict(api_version=API_VERSION, as_of=_iso(_now()), scopes=list(key.scopes or []), counts=counts)
    return _serve(session, key, '/meta', {}, build)


# ---------- customers ----------

@router.get('/customers')
def customers(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
              key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = select(Customer, Customer.updated_at.label('sort_ts'), Customer.code.label('sort_key')).where(
            Customer.is_test.is_(False), Customer.status != 'DA_GOP')
        rows, nxt = _incremental(session, stmt, Customer.updated_at, Customer.code, since, cur, lim)
        codes = [r.Customer.code for r in rows]
        phones, orders, sites = {}, {}, {}
        if codes:
            for code, first, last in session.execute(select(SalesOrder.customer_code, func.min(SalesOrder.confirmed_at),
                                                            func.max(SalesOrder.confirmed_at)).where(
                    SalesOrder.customer_code.in_(codes), SalesOrder.status.in_(CONFIRMED)).group_by(SalesOrder.customer_code)):
                orders[code] = (first, last)
            sites = dict(session.execute(select(CustomerSite.customer_code, func.count()).where(
                CustomerSite.customer_code.in_(codes), CustomerSite.active.is_(True)).group_by(CustomerSite.customer_code)).all())
            for code, phone in session.execute(select(CustomerPhone.customer_code, CustomerPhone.phone).where(
                    CustomerPhone.customer_code.in_(codes)).order_by(CustomerPhone.customer_code, CustomerPhone.is_contact,
                                                                    CustomerPhone.phone)):
                phones.setdefault(code, []).append(phone)
        items = []
        for r in rows:
            c = r.Customer
            items.append(dict(external_id=c.code, code=c.code, display_name=c.name,
                              segment='cong_ty' if c.kind == 'CONG_TY' else 'ca_nhan',
                              status='active' if c.status == 'DANG_DUNG' else 'stopped', status_raw=c.status,
                              allow_debt=bool(c.allow_debt), credit_limit=int(c.credit_limit or 0), due_days=c.due_days,
                              match_keys=dict(phones=phones.get(c.code, []), tax_code=(c.tax_code or '').strip() or None),
                              old_codes=list(c.old_codes or []), first_order_at=_iso(orders.get(c.code, (None, None))[0]),
                              last_order_at=_iso(orders.get(c.code, (None, None))[1]), site_count=int(sites.get(c.code, 0)),
                              created_at=_iso(c.created_at), updated_at=_iso(c.updated_at)))
        return _out(items, nxt)
    return _serve(session, key, '/customers', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


# ---------- products ----------

@router.get('/products')
def products(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
             key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = select(Product, Product.updated_at.label('sort_ts'), Product.code.label('sort_key')).where(_listed())
        rows, nxt = _incremental(session, stmt, Product.updated_at, Product.code, since, cur, lim)
        items = [dict(external_id=p.code, code=p.code, name=p.name, category=(p.group_name or '') or None, unit=p.unit,
                      price=int(p.sale_price or 0), warranty_months=p.warranty_months or 0, track_serial=bool(p.track_serial),
                      status='dang_ban' if p.active else 'ngung_ban', created_at=_iso(p.created_at), updated_at=_iso(p.updated_at))
                 for p in (r.Product for r in rows)]
        return _out(items, nxt)
    return _serve(session, key, '/products', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


# ---------- product-costs (one_cost) ----------

def product_costs_subquery():
    """Giá vốn bình quân gia quyền các kho loại KHO, làm tròn đồng (cùng công thức cột cost của view cũ)."""
    agg = (select(StockBalance.product_code.label('code'), func.sum(StockBalance.qty).label('qty'),
                  func.sum(StockBalance.value).label('value'), func.max(StockBalance.updated_at).label('changed'))
           .join(Warehouse, Warehouse.code == StockBalance.warehouse_code).where(Warehouse.kind == 'KHO')
           .group_by(StockBalance.product_code).subquery())
    avg = case((agg.c.qty > 0, func.round(agg.c.value / agg.c.qty)), else_=None)
    changed = func.greatest(Product.updated_at, func.coalesce(agg.c.changed, Product.updated_at))
    return (select(Product.code.label('code'), avg.label('avg_cost'), changed.label('changed'))
            .outerjoin(agg, agg.c.code == Product.code).where(_listed()).subquery())


@router.get('/product-costs')
def product_costs(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
                  key: AiKey = Depends(cost_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        sq = product_costs_subquery()
        stmt = select(sq.c.code, sq.c.avg_cost, sq.c.changed.label('sort_ts'), sq.c.code.label('sort_key'))
        rows, nxt = _incremental(session, stmt, sq.c.changed, sq.c.code, since, cur, lim)
        items = [dict(product_external_id=r.code, avg_cost=_int(r.avg_cost), updated_at=_iso(r.sort_ts)) for r in rows]
        return _out(items, nxt)
    return _serve(session, key, '/product-costs', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


# ---------- quotes ----------

def _quotes_stmt():
    return select(Quote).where(_real_customer(Quote.customer_code))


@router.get('/quotes')
def quotes(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
           lead_ref: str | None = None, customer_external_id: str | None = None,
           key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = select(Quote, Quote.updated_at.label('sort_ts'), Quote.id.label('sort_key')).where(_real_customer(Quote.customer_code))
        if lead_ref:
            stmt = stmt.where(Quote.lead_ref == lead_ref)
        if customer_external_id:
            stmt = stmt.where(Quote.customer_code == customer_external_id)
        rows, nxt = _incremental(session, stmt, Quote.updated_at, Quote.id, since, cur, lim)
        ids = [r.Quote.id for r in rows]
        lines, orders = {}, {}
        if ids:
            for ln in session.scalars(select(QuoteLine).where(QuoteLine.quote_id.in_(ids)).order_by(QuoteLine.quote_id, QuoteLine.line_no)):
                lines.setdefault(ln.quote_id, []).append(ln)
            orders = dict(session.execute(select(SalesOrder.quote_id, SalesOrder.id).where(
                SalesOrder.quote_id.in_(ids), SalesOrder.status != 'DA_HUY')).all())
        items = []
        for r in rows:
            q = r.Quote
            items.append(dict(
                external_id=str(q.id), number=q.number, customer_external_id=q.customer_code,
                status=QUOTE_STATUS.get(q.status, q.status.lower()), status_raw=q.status, valid_until=_day(q.valid_until),
                price_includes_vat=bool(q.price_includes_vat), subtotal=int(q.subtotal or 0), discount=int(q.discount_amount or 0),
                vat_total=int(q.vat_total or 0), total=int(q.total or 0),
                lead_source=q.lead_source, campaign_code=q.campaign_code, lead_ref=q.lead_ref,
                replaced_by_external_id=str(q.replaced_by_id) if q.replaced_by_id else None, staff_external_id=_sid(q.created_by),
                order_external_id=str(orders[q.id]) if q.id in orders else None,
                created_at=_iso(q.created_at), updated_at=_iso(q.updated_at),
                lines=[dict(line_no=ln.line_no, product_external_id=ln.product_code, description=ln.description,
                            quantity=_qty(ln.qty), unit=ln.unit, unit_price=int(ln.unit_price), vat_rate=ln.vat_rate,
                            line_total=int(ln.amount), vat_amount=int(ln.vat_amount)) for ln in lines.get(q.id, [])]))
        return _out(items, nxt)
    params = dict(updated_since=updated_since, cursor=bool(cursor), limit=lim, lead_ref=lead_ref, customer_external_id=customer_external_id)
    return _serve(session, key, '/quotes', params, build)


# ---------- orders ----------

def _orders_stmt():
    return select(SalesOrder).where(_real_customer(SalesOrder.customer_code))


def line_unit_costs(session: Session, order_ids: list[int]) -> dict:
    """Giá vốn thực xuất kho của từng dòng hàng: bình quân theo sổ kho của các phiếu xuất của lần giao còn hiệu lực.
    {(order_id, line_no): đồng}. Dòng chưa xuất không có trong kết quả."""
    if not order_ids:
        return {}
    parts = list(session.execute(
        select(SalesDeliveryLine.order_id, SalesDeliveryLine.order_line_no, SalesDeliveryLine.qty, SalesDeliveryLine.stock_doc_id,
               SalesOrderLine.product_code)
        .join(SalesDelivery, SalesDelivery.id == SalesDeliveryLine.delivery_id)
        .join(SalesOrderLine, and_(SalesOrderLine.order_id == SalesDeliveryLine.order_id,
                                   SalesOrderLine.line_no == SalesDeliveryLine.order_line_no))
        .where(SalesDeliveryLine.order_id.in_(order_ids), SalesDelivery.status == 'DA_GIAO',
               SalesDeliveryLine.stock_doc_id.is_not(None), SalesOrderLine.kind == 'HANG')))
    docs = sorted({p.stock_doc_id for p in parts})
    doc_cost = {}
    if docs:
        for doc_id, code, qty, amount in session.execute(
                select(StockLedger.doc_id, StockLedger.product_code, func.sum(StockLedger.qty_out), func.sum(-StockLedger.amount))
                .where(StockLedger.doc_id.in_(docs), StockLedger.qty_out > 0, StockLedger.is_reversal.is_(False))
                .group_by(StockLedger.doc_id, StockLedger.product_code)):
            if qty:
                doc_cost[(doc_id, code)] = Decimal(amount) / Decimal(qty)
    sums = {}
    for p in parts:
        unit = doc_cost.get((p.stock_doc_id, p.product_code))
        if unit is None:
            continue
        q, v = sums.get((p.order_id, p.order_line_no), (Decimal(0), Decimal(0)))
        sums[(p.order_id, p.order_line_no)] = (q + Decimal(p.qty), v + Decimal(p.qty) * unit)
    return {k: int(v / q + Decimal('0.5')) if v >= 0 else int(v / q - Decimal('0.5')) for k, (q, v) in sums.items() if q}


@router.get('/orders')
def orders(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
           lead_ref: str | None = None, customer_external_id: str | None = None, web_order_ref: str | None = None,
           key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = select(SalesOrder, SalesOrder.updated_at.label('sort_ts'), SalesOrder.id.label('sort_key')).where(
            _real_customer(SalesOrder.customer_code))
        if lead_ref:
            stmt = stmt.where(SalesOrder.lead_ref == lead_ref)
        if customer_external_id:
            stmt = stmt.where(SalesOrder.customer_code == customer_external_id)
        if web_order_ref:
            stmt = stmt.where(SalesOrder.web_order_ref == web_order_ref)
        rows, nxt = _incremental(session, stmt, SalesOrder.updated_at, SalesOrder.id, since, cur, lim)
        ids = [r.SalesOrder.id for r in rows]
        lines, delivered, returned, rets, refs = {}, {}, {}, {}, {}
        if ids:
            for r_ in session.scalars(select(SalesReturn).where(SalesReturn.order_id.in_(ids)).order_by(SalesReturn.id)):
                rets.setdefault(r_.order_id, []).append(dict(number=r_.number, date=_day(r_.returned_at), net_amount=int(r_.subtotal or 0),
                                                            total_with_vat=int(r_.total or 0), status=r_.status))
            for f in session.scalars(select(SalesRefund).where(SalesRefund.order_id.in_(ids)).order_by(SalesRefund.id)):
                refs.setdefault(f.order_id, []).append(dict(number=f.number, date=_day(f.decided_at), amount_with_vat=int(f.amount),
                                                           status=f.status))
            for ln in session.scalars(select(SalesOrderLine).where(SalesOrderLine.order_id.in_(ids))
                                      .order_by(SalesOrderLine.order_id, SalesOrderLine.line_no)):
                lines.setdefault(ln.order_id, []).append(ln)
            delivered = dict(session.execute(select(SalesDelivery.order_id, func.sum(SalesDelivery.subtotal)).where(
                SalesDelivery.order_id.in_(ids), SalesDelivery.status == 'DA_GIAO').group_by(SalesDelivery.order_id)).all())
            returned = dict(session.execute(select(SalesReturn.order_id, func.sum(SalesReturn.subtotal)).where(
                SalesReturn.order_id.in_(ids), SalesReturn.status == 'DA_NHAN').group_by(SalesReturn.order_id)).all())
        cost = _has_cost(key)
        costs = line_unit_costs(session, ids) if cost else {}
        items = []
        for r in rows:
            o = r.SalesOrder
            got, back = int(delivered.get(o.id) or 0), int(returned.get(o.id) or 0)

            def line(ln):
                out = dict(external_id=f'{ln.order_id}:{ln.line_no}', line_no=ln.line_no, kind=ln.kind,
                           product_external_id=ln.product_code, warehouse_code=ln.warehouse_code, quantity=_qty(ln.qty),
                           closed_qty=_qty(ln.closed_qty), unit=ln.unit, unit_price=int(ln.unit_price), vat_rate=ln.vat_rate,
                           line_total=int(ln.amount), vat_amount=int(ln.vat_amount))
                if cost:
                    out['unit_cost'] = costs.get((ln.order_id, ln.line_no))
                return out

            items.append(dict(
                external_id=str(o.id), number=o.number, customer_external_id=o.customer_code,
                quote_external_id=str(o.quote_id) if o.quote_id else None,
                status=ORDER_STATUS.get(o.status, o.status.lower()), status_raw=o.status,
                ordered_at=_iso(o.confirmed_at or o.created_at), confirmed_at=_iso(o.confirmed_at), delivered_at=_iso(o.delivered_at),
                fulfillment=o.fulfillment, payment_term=o.payment_term, due_days=o.due_days,
                subtotal=int(o.subtotal or 0), discount=int(o.discount_amount or 0), vat_total=int(o.vat_total or 0),
                total_with_vat=int(o.total or 0), receivable=_int(o.receivable), deposit_amount=_int(o.deposit_amount),
                delivered_net=got, returned_net=back, net_revenue=got - back,
                lead_source=o.lead_source, campaign_code=o.campaign_code, lead_ref=o.lead_ref, web_order_ref=o.web_order_ref,
                staff_external_id=_sid(o.created_by), confirmed_by_staff_external_id=_sid(o.confirmed_by),
                delivery_staff_external_id=_sid(o.delivery_assignee_id), returns=rets.get(o.id, []), refunds=refs.get(o.id, []),
                created_at=_iso(o.created_at), updated_at=_iso(o.updated_at),
                lines=[line(ln) for ln in lines.get(o.id, [])]))
        return _out(items, nxt)
    params = dict(updated_since=updated_since, cursor=bool(cursor), limit=lim, lead_ref=lead_ref,
                  customer_external_id=customer_external_id, web_order_ref=web_order_ref)
    return _serve(session, key, '/orders', params, build)


# ---------- service-tickets ----------

def _ticket_has_money():
    return or_(ServiceTicket.priced_at.is_not(None), ServiceTicket.receivable.is_not(None))


def _tickets_stmt():
    return select(ServiceTicket).where(_ticket_has_money(), _real_customer(ServiceTicket.customer_code))


@router.get('/service-tickets')
def service_tickets(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
                    key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        cols = (ServiceTicket.id, ServiceTicket.number, ServiceTicket.customer_code, ServiceTicket.kind, ServiceTicket.status,
                ServiceTicket.priced_at, ServiceTicket.done_at, ServiceTicket.subtotal, ServiceTicket.vat_total,
                ServiceTicket.receivable, ServiceTicket.created_at, ServiceTicket.updated_at, ServiceTicket.assignee_id,
                ServiceTicket.lead_source, ServiceTicket.serial)
        stmt = select(*cols, ServiceTicket.updated_at.label('sort_ts'), ServiceTicket.id.label('sort_key')).where(
            _ticket_has_money(), _real_customer(ServiceTicket.customer_code))
        rows, nxt = _incremental(session, stmt, ServiceTicket.updated_at, ServiceTicket.id, since, cur, lim)
        ids = [r.id for r in rows]
        done = dict(session.execute(select(ServiceStep.ticket_id, func.min(ServiceStep.at)).where(
            ServiceStep.ticket_id.in_(ids), ServiceStep.to_status == 'HOAN_THANH').group_by(ServiceStep.ticket_id)).all()) if ids else {}
        tlines = {}
        if ids:
            for ln in session.scalars(select(ServiceLine).where(ServiceLine.ticket_id.in_(ids)).order_by(ServiceLine.ticket_id, ServiceLine.line_no)):
                tlines.setdefault(ln.ticket_id, []).append(dict(
                    line_no=ln.line_no, kind=ln.kind, product_external_id=ln.product_code, warehouse_code=ln.warehouse_code,
                    quantity=_qty(ln.qty), unit_price=int(ln.unit_price), vat_rate=ln.vat_rate, line_total=int(ln.amount),
                    vat_amount=int(ln.vat_amount)))
        items = []
        for t in rows:
            finished = t.status in ('HOAN_THANH', 'DA_DONG')
            items.append(dict(
                external_id=str(t.id), number=t.number, customer_external_id=t.customer_code, kind=t.kind,
                status=TICKET_STATUS.get(t.status, 'open'), status_raw=t.status, priced_at=_iso(t.priced_at),
                completed_at=_iso(t.done_at or done.get(t.id)) if finished else None,
                subtotal=_int(t.subtotal), vat_total=_int(t.vat_total), receivable=_int(t.receivable),
                staff_external_id=_sid(t.assignee_id), lead_source=t.lead_source or None, equipment_external_id=t.serial,
                lines=tlines.get(t.id, []), created_at=_iso(t.created_at), updated_at=_iso(t.updated_at)))
        return _out(items, nxt)
    return _serve(session, key, '/service-tickets', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


# ---------- service-jobs (ảnh chụp phiếu đang mở) ----------

TICKET_OPEN = ('MOI', 'DA_GIAO', 'DA_NHAN', 'DA_HEN', 'DANG_LAM', 'CHO_LINH_KIEN', 'TAM_DUNG')
READY_HOLD = 'SUA_XONG_CHO_TRA'
READY_ACTIONS = ('repair_done', 'quote_decline')


@router.get('/service-jobs')
def service_jobs(cursor: str | None = None, limit: str | None = None,
                 key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    """Phiếu dịch vụ chưa xong, kể cả chưa có tiền: đang chờ gì, hẹn khi nào. Không trả triệu chứng, ghi chú, liên hệ,
    link báo giá. Phiếu xong/đóng/hủy không có ở đây (tiền xem /service-tickets)."""
    cur, lim = decode_cursor(cursor, 1), _limit(limit)
    if cur is not None and not isinstance(cur[0], int):
        raise BusinessError('BAD_CURSOR', 'cursor không đúng; dùng nguyên giá trị next_cursor đã nhận.', status=422)

    def build():
        t = ServiceTicket
        cols = (t.id, t.number, t.customer_code, t.kind, t.status, t.hold_reason, t.assignee_id, t.serial, t.appointment_at,
                t.due_at, t.promised_return_on, t.declined_at, t.quote_approved_at, t.counter_intake, t.created_at, t.updated_at)
        stmt = select(*cols).where(t.status.in_(TICKET_OPEN), _real_customer(t.customer_code))
        if cur is not None:
            stmt = stmt.where(t.id > cur[0])
        rows = list(session.execute(stmt.order_by(t.id).limit(lim + 1)))
        more = len(rows) > lim
        rows = rows[:lim]
        ids = [r.id for r in rows]
        quotes = {}
        if ids:
            v = RepairQuoteVersion
            # Lần gửi mới nhất đang chờ khách; bản chụp chỉ lấy đúng số tiền khách phải trả.
            for q in session.execute(select(v.ticket_id, v.no, v.sent_at, v.valid_until, v.opened_count,
                                            v.snapshot['chosen']['total'].as_float().label('total')).where(
                    v.ticket_id.in_(ids), v.status == 'CHO', v.sent_at.is_not(None)).order_by(v.no)):
                quotes[q.ticket_id] = q
        ready_ids = [r.id for r in rows if r.status == 'TAM_DUNG' and r.hold_reason == READY_HOLD]
        ready = {}
        if ready_ids:
            ready = dict(session.execute(select(ServiceStep.ticket_id, func.max(ServiceStep.at)).where(
                ServiceStep.ticket_id.in_(ready_ids), ServiceStep.action.in_(READY_ACTIONS)).group_by(ServiceStep.ticket_id)).all())
        items = []
        for r in rows:
            q = quotes.get(r.id)
            waiting = r.id in ready_ids
            items.append(dict(
                external_id=str(r.id), number=r.number, customer_external_id=r.customer_code, kind=r.kind, status_raw=r.status,
                hold_reason=r.hold_reason or None, staff_external_id=_sid(r.assignee_id), equipment_external_id=r.serial,
                counter_intake=r.counter_intake, appointment_at=_iso(r.appointment_at), due_at=_iso(r.due_at),
                promised_return_on=_day(r.promised_return_on), quote_approved_at=_iso(r.quote_approved_at),
                quote=dict(no=q.no, sent_at=_iso(q.sent_at), valid_until=_day(q.valid_until), opened=bool(q.opened_count),
                           total_with_vat=_int(q.total)) if q else None,
                ready=waiting, ready_since=_iso(ready.get(r.id) or r.updated_at) if waiting else None,
                repaired=r.declined_at is None if waiting else None,
                created_at=_iso(r.created_at), updated_at=_iso(r.updated_at)))
        nxt = encode_cursor(rows[-1].id) if more and rows else None
        return _out(items, nxt)
    return _serve(session, key, '/service-jobs', dict(cursor=bool(cursor), limit=lim), build)


# ---------- receipts (Báo thu) ----------

def _receipt_customer():
    return func.coalesce(SalesOrder.customer_code, ServiceTicket.customer_code, CustomerOpeningDebt.customer_code)


def _receipts_base(*cols):
    return (select(*cols).outerjoin(SalesOrder, SalesOrder.id == SalesReceipt.order_id)
            .outerjoin(ServiceTicket, ServiceTicket.id == SalesReceipt.ticket_id)
            .outerjoin(CustomerOpeningDebt, CustomerOpeningDebt.id == SalesReceipt.opening_id)
            .where(_real_customer(_receipt_customer())))


def _receipts_stmt():
    return _receipts_base(SalesReceipt.id)


@router.get('/receipts')
def receipts(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
             key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = _receipts_base(SalesReceipt, _receipt_customer().label('customer_code'), CustomerOpeningDebt.number.label('opening_number'),
                              SalesReceipt.updated_at.label('sort_ts'), SalesReceipt.id.label('sort_key'))
        rows, nxt = _incremental(session, stmt, SalesReceipt.updated_at, SalesReceipt.id, since, cur, lim)
        items = []
        for r in rows:
            b = r.SalesReceipt
            if b.order_id:
                src, src_id = 'order', str(b.order_id)
            elif b.ticket_id:
                src, src_id = 'service_ticket', str(b.ticket_id)
            else:
                src, src_id = 'opening_debt', 'DK-' + r.opening_number
            items.append(dict(
                external_id=str(b.id), number=b.number, source_type=src, source_external_id=src_id,
                customer_external_id=r.customer_code, method=RECEIPT_METHOD.get(b.method, b.method.lower()),
                amount=int(b.amount), received_at=_day(b.received_at),
                status=RECEIPT_STATUS.get(b.status, b.status.lower()), status_raw=b.status, decided_at=_iso(b.decided_at),
                replaced_by_external_id=str(b.replaced_by_id) if b.replaced_by_id else None, updated_at=_iso(b.updated_at)))
        return _out(items, nxt)
    return _serve(session, key, '/receipts', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


# ---------- receivables (ảnh chụp) ----------

def _receivables_stmt():
    from .finance_reports import _debts
    d = _debts()
    return (select(d.c.kind, d.c.id, d.c.number, d.c.customer_code, d.c.receivable, d.c.paid, d.c.due)
            .where(_real_customer(d.c.customer_code)))


def receivable_rows(session: Session, cursor=None, limit=PAGE_DEFAULT, today: date | None = None):
    """Mỗi chứng từ còn nợ (đơn DB-, phiếu dịch vụ DV-, nợ đầu kỳ DK-), cùng hàm finance_reports._debts() của màn
    Công nợ khách hàng: đã thu = Báo thu đã xác nhận (đơn bán trừ cả tiền hoàn đã chi)."""
    sq = _receivables_stmt().subquery()
    stmt = select(sq)
    if cursor is not None:
        kind, rid = cursor
        stmt = stmt.where(or_(sq.c.kind > kind, and_(sq.c.kind == kind, sq.c.id > rid)))
    rows = list(session.execute(stmt.order_by(sq.c.kind, sq.c.id).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    today = today or _now().astimezone(TZ).date()
    items = []
    for r in rows:
        amount, paid = int(r.receivable), int(r.paid or 0)
        paid = min(paid, amount)
        external = f'{r.kind}-{r.number}'
        src_id = external if r.kind == 'DK' else str(r.id)
        status = 'paid' if paid >= amount else 'open'
        overdue = max(0, (today - r.due).days) if r.due and status == 'open' else 0
        items.append(dict(external_id=external, source_type=DEBT_SOURCE[r.kind], source_external_id=src_id,
                          customer_external_id=r.customer_code, amount=amount, paid=paid, due_date=_day(r.due),
                          days_overdue=overdue, status=status))
    nxt = encode_cursor(rows[-1].kind, rows[-1].id) if more and rows else None
    return items, nxt


@router.get('/receivables')
def receivables(cursor: str | None = None, limit: str | None = None,
                key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    cur, lim = decode_cursor(cursor, 2), _limit(limit)

    def build():
        return _out(*receivable_rows(session, cur, lim))
    return _serve(session, key, '/receivables', dict(cursor=bool(cursor), limit=lim), build)


# ---------- inventory (ảnh chụp) ----------

def _inventory_stmt(kind: str | None = None):
    stmt = (select(StockBalance.product_code, StockBalance.warehouse_code, StockBalance.qty, StockBalance.value,
                   StockBalance.avg_cost, Warehouse.name.label('warehouse'), Warehouse.kind.label('warehouse_kind'))
            .join(Warehouse, Warehouse.code == StockBalance.warehouse_code)
            .join(Product, Product.code == StockBalance.product_code)
            .where(Warehouse.active.is_(True), _listed()))
    if kind:
        stmt = stmt.where(Warehouse.kind == kind)
    return stmt


@router.get('/inventory')
def inventory(cursor: str | None = None, limit: str | None = None, warehouse_kind: str | None = None,
              key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    cur, lim = decode_cursor(cursor, 2), _limit(limit)
    kind = (warehouse_kind or '').strip().upper() or None
    if kind and kind not in ('KHO', 'THO', 'LOI'):
        raise BusinessError('BAD_KIND', 'warehouse_kind là KHO, THO hoặc LOI.', status=422)

    def build():
        from .stock_reservations import quantities

        stmt = _inventory_stmt(kind)
        if cur is not None:
            stmt = stmt.where(or_(StockBalance.product_code > cur[0],
                                  and_(StockBalance.product_code == cur[0], StockBalance.warehouse_code > cur[1])))
        rows = list(session.execute(stmt.order_by(StockBalance.product_code, StockBalance.warehouse_code).limit(lim + 1)))
        more = len(rows) > lim
        rows = rows[:lim]
        keys = [(r.warehouse_code, r.product_code) for r in rows]
        q = quantities(session, keys) if keys else {}
        mins = {}
        if keys:
            mins = {(w, p): m for w, p, m in session.execute(select(
                StockMinLevel.warehouse_code, StockMinLevel.product_code, StockMinLevel.min_qty).where(
                tuple_(StockMinLevel.warehouse_code, StockMinLevel.product_code).in_(keys)))}
        cost = _has_cost(key)
        items = []
        for r in rows:
            k = (r.warehouse_code, r.product_code)
            held = q.get(k, {})
            out = dict(external_id=f'{r.product_code}@{r.warehouse_code}', product_external_id=r.product_code,
                       warehouse_code=r.warehouse_code, warehouse=r.warehouse, warehouse_kind=r.warehouse_kind,
                       quantity=_qty(r.qty), reserved=_qty(held.get('reserved', 0)),
                       available=_qty(held.get('available', r.qty)), min_level=_qty(mins.get(k, 0)))
            if cost:
                out.update(avg_cost=int(r.avg_cost or 0), value=int(r.value or 0))
            items.append(out)
        nxt = encode_cursor(rows[-1].product_code, rows[-1].warehouse_code) if more and rows else None
        return _out(items, nxt)
    return _serve(session, key, '/inventory', dict(cursor=bool(cursor), limit=lim, warehouse_kind=kind), build)


# ---------- deleted ----------

@router.get('/deleted')
def deleted(updated_since: str | None = None, cursor: str | None = None, limit: str | None = None,
            key: AiKey = Depends(read_key), session: Session = Depends(get_session)):
    since, cur, lim = _since(updated_since), _inc_cursor(cursor), _limit(limit)

    def build():
        stmt = select(OneTombstone, OneTombstone.deleted_at.label('sort_ts'), OneTombstone.id.label('sort_key'))
        rows, nxt = _incremental(session, stmt, OneTombstone.deleted_at, OneTombstone.id, since, cur, lim)
        items = [dict(entity=t.entity, external_id=t.external_id, deleted_at=_iso(t.deleted_at), reason=t.reason,
                      merged_into=t.merged_into) for t in (r.OneTombstone for r in rows)]
        return _out(items, nxt)
    return _serve(session, key, '/deleted', dict(updated_since=updated_since, cursor=bool(cursor), limit=lim), build)


from . import one_api_more  # noqa: E402,F401  (6 đường Bổ sung + 13 đường Tài chính, cùng router)
