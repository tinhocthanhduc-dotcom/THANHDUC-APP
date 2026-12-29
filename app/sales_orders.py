"""B2: đơn bán; giao/hủy PX qua lõi kho trong transaction của đơn."""
from contextlib import contextmanager
from zoneinfo import ZoneInfo
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Date, and_, case, cast, func, literal, or_, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from . import audit, quotes, stock_docs, stock_posting, stock_reservations
from .config import get_settings
from .customers import like_pattern
from .doc_numbers import lock_counter, next_number
from .errors import BusinessError
from decimal import Decimal

from .models import SalesDelivery, SalesDeliveryLine, SalesReturn, Customer, SalesOrder, SalesOrderLine, SalesReceipt, Product, SALES_ORDER_STATUSES, Warehouse
from .schemas import (QuoteLineIn, SalesOrderFromQuote, SalesOrderIn, SalesOrderLineIn,
                      SalesOrderOut, SalesOrderUpdate, StockDocIn, StockDocLineIn)
from .security import has_role
from .text import fold
from . import search as tim

WRITERS = ('sales',)
DELIVERERS = ('sales', 'warehouse')
VIEWERS = ('sales', 'warehouse', 'finance')


def _today():
    return quotes._today()


def check_reader(user):
    if not has_role(user, *VIEWERS):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh, kho, kế toán hoặc giám đốc được xem đơn bán.', status=403)


def check_writer(user):
    if not has_role(user, *WRITERS):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh hoặc giám đốc được sửa đơn bán.', status=403)


def _quote_used():
    return BusinessError('QUOTE_USED', 'Báo giá đã có đơn bán chưa hủy.', status=409)


@contextmanager
def _transaction(session):
    try:
        yield
        session.commit()
    except StaleDataError:
        session.rollback()
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa đơn bán, hãy tải lại.', status=409)
    except IntegrityError as exc:
        session.rollback()
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', '') == 'uq_sales_orders_active_quote':
            raise _quote_used() from exc
        raise
    except Exception:
        session.rollback()
        raise


def snapshot(order):
    return SalesOrderOut.model_validate(order).model_dump(mode='json')


def _load(session, order_id, lock=False):
    stmt = select(SalesOrder).where(SalesOrder.id == order_id).options(selectinload(SalesOrder.lines))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(stmt)
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy đơn bán.', status=404)
    return row


def load(session: Session, user, order_id):
    check_reader(user)
    return _load(session, order_id)


def search(session: Session, user, q='', status=None, customer_code=None, from_date=None, to_date=None, holding=False, fulfillment=None, overdue=False, today=None, cap=True):
    """cap=False: danh sách có phân trang lấy đủ kết quả (không cắt ngầm 100 đơn)."""
    check_reader(user)
    if status and status not in SALES_ORDER_STATUSES:
        raise BusinessError('BAD_STATUS', 'Trạng thái đơn bán không hợp lệ.')
    if fulfillment and fulfillment not in ('TAI_QUAY','KHACH_LAY_SAU','THO_GIAO','VAN_CHUYEN'):
        raise BusinessError('BAD_FULFILLMENT','Cách nhận hàng không hợp lệ.')
    stmt = select(SalesOrder).options(selectinload(SalesOrder.lines)).join(Customer, SalesOrder.customer_code == Customer.code)
    if holding:
        from .models import StockReservation
        stmt = stmt.where(select(StockReservation.id).where(StockReservation.order_id == SalesOrder.id, StockReservation.status == 'GIU').exists())
    if fulfillment:
        stmt=stmt.where(SalesOrder.fulfillment==fulfillment)
    if overdue:
        from . import sales_receipts
        paid=func.coalesce(sales_receipts.paid_sql(),0)
        stmt=stmt.where(SalesOrder.status.in_(('GIAO_MOT_PHAN','DA_GIAO')),SalesOrder.receivable>paid,due_date_sql()<literal(today or _today(),type_=Date))
    needle = fold(q)
    if needle:
        stmt = stmt.where(or_(SalesOrder.number.ilike(like_pattern(needle)), and_(*tim.like_all(Customer.search_text, q))))
    for column, value in ((SalesOrder.status, status), (SalesOrder.customer_code, customer_code)):
        if value:
            stmt = stmt.where(column == value)
    # Khoảng ngày theo giờ Việt Nam, cùng cách cấp số DB.
    if from_date is not None or to_date is not None:
        tz = ZoneInfo('Asia/Ho_Chi_Minh')
        if from_date is not None and to_date is not None and from_date > to_date:
            raise BusinessError('BAD_DATE_RANGE', 'Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.')
        if from_date is not None:
            stmt = stmt.where(SalesOrder.created_at >= datetime.combine(from_date, time.min, tz))
        if to_date is not None and to_date < date.max:
            stmt = stmt.where(SalesOrder.created_at < datetime.combine(to_date + timedelta(days=1), time.min, tz))
    stmt = stmt.order_by(SalesOrder.id.desc())
    return list(session.scalars(stmt.limit(get_settings().search_limit * 5) if cap else stmt))


def _version(order, version):
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise BusinessError('VERSION_REQUIRED', 'Phải gửi phiên bản đơn bán, hãy tải lại.')
    if order.version != version:
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa đơn bán, hãy tải lại.', {'current': order.version}, status=409)


def _status(order, allowed):
    if order.status not in allowed:
        raise BusinessError('BAD_STATUS', 'Không thực hiện được ở trạng thái đơn bán hiện tại.', {'status': order.status}, status=409)


def _lines(session, lines, require_warehouse=False, *, price_includes_vat=False, discount_amount=0):
    for i, line in enumerate(lines, 1):
        if line.kind == 'HANG':
            if not line.product_code:
                raise BusinessError('BAD_LINE', 'Dòng hàng phải có mã hàng.', {'line_no': i})
            if require_warehouse and not line.warehouse_code:
                raise BusinessError('WAREHOUSE_REQUIRED', 'Dòng hàng phải chọn kho xuất.', {'line_no': i})
        elif line.product_code or line.warehouse_code:
            raise BusinessError('BAD_LINE', 'Dòng khác không có mã hàng hoặc kho.', {'line_no': i})
        elif line.is_gift:
            raise BusinessError('BAD_LINE', 'Tặng kèm chỉ dùng cho dòng hàng có mã.', {'line_no': i})
    # Dòng tặng kèm luôn giá 0, dù form gửi số nào.
    lines = [line.model_copy(update={'unit_price': 0}) if line.is_gift else line for line in lines]
    codes = sorted({line.warehouse_code for line in lines if line.kind == 'HANG' and line.warehouse_code})
    from .pending_liquidation import supply_query
    pool=supply_query().subquery()
    valid = set(session.scalars(select(Warehouse.code).where(Warehouse.code.in_(codes), Warehouse.active.is_(True), or_(Warehouse.kind == 'KHO',Warehouse.code.in_(select(pool.c.warehouse_code).where(pool.c.qty>0))))
                               .order_by(Warehouse.code).with_for_update(read=True)))
    if set(codes) - valid:
        raise BusinessError('BAD_WAREHOUSE', 'Kho không tồn tại hoặc đã ngừng sử dụng.', {'codes': sorted(set(codes) - valid)})
    for line in lines:
        if line.warehouse_code and session.get(Warehouse,line.warehouse_code).kind=='LOI':
            if not session.scalar(select(pool.c.qty).where(pool.c.warehouse_code==line.warehouse_code,pool.c.product_code==line.product_code,pool.c.qty>0)):
                raise BusinessError('BAD_WAREHOUSE','Mã hàng không có hồ sơ Thanh lý còn chờ ở kho đã chọn.')
    # Dùng nguyên phần tính dòng B1 (_round/_money_limit, VAT, giá bán và kiểm mã hàng).
    priced = quotes._lines(session, [QuoteLineIn(**line.model_dump(exclude={'kind', 'warehouse_code', 'serials', 'is_gift'})) for line in lines],price_includes_vat,discount_amount)
    serials = _line_serials(session, lines)
    return [SalesOrderLine(kind=source.kind, warehouse_code=source.warehouse_code, serials=serials[i], is_gift=source.is_gift,
                          **{field: getattr(line, field) for field in ('line_no', 'product_code', 'description', 'qty',
                             'unit', 'unit_price', 'vat_rate', 'amount', 'vat_amount')})
            for i, (source, line) in enumerate(zip(lines, priced))]


def _line_serials(session, lines):
    """Serial ghi sẵn trên dòng: chỉ mã theo dõi serial, không quá số lượng, không trùng trong đơn."""
    from . import equipment
    out, seen = [], set()
    track = dict(session.execute(select(Product.code, Product.track_serial).where(Product.code.in_({l.product_code for l in lines if l.product_code}))).all())
    for i, line in enumerate(lines, 1):
        values = [equipment.normalize_serial(s) for s in (line.serials or [])]
        values = [s for s in values if s]
        if values and not (line.kind == 'HANG' and track.get(line.product_code)):
            raise BusinessError('SERIAL_REQUIRED', f'Dòng {i}: chỉ ghi serial cho mã hàng có theo dõi serial.', {'line_no': i})
        if any(len(s) > 64 for s in values):
            raise BusinessError('SERIAL_REQUIRED', f'Dòng {i}: mỗi serial tối đa 64 ký tự.', {'line_no': i})
        if len(values) > line.qty:
            raise BusinessError('SERIAL_REQUIRED', f'Dòng {i}: số serial nhiều hơn số lượng.', {'line_no': i})
        if len(set(values)) != len(values) or seen & set(values):
            raise BusinessError('SERIAL_DUPLICATE', f'Dòng {i}: serial bị trùng.', {'line_no': i})
        seen.update(values)
        out.append(values)
    return out


def _record(session, user, order, action, before, reason=''):
    session.flush()
    audit.record(session, user, 'sales_order.' + action, 'sales_order', str(order.id), before, snapshot(order), reason)


ORDER_LEAD_FIELDS = quotes.LEAD_FIELDS + ('web_order_ref',)
SHIP_TO_FIELDS = {'delivery_site_id', 'recipient_phone', 'save_site', 'site_name'}


def _lead_from_quote(quote, body):
    """Đơn từ báo giá kế thừa 3 ô nguồn khách; ô người lập đơn gửi lên (kể cả để trống) thắng."""
    out = quotes.lead_values(quote)
    out['web_order_ref'] = None
    for f in ORDER_LEAD_FIELDS:
        if f in body.model_fields_set:
            out[f] = getattr(body, f)
    return out


def _ship_to(session, user, order, body):
    """Giao tới (TUẤN duyệt 23/12/2026): gắn địa điểm đã lưu của khách, SĐT người nhận; tick lưu thì địa chỉ gõ tay
    thành địa điểm mới của khách (cùng giao dịch). Chỉ ghi chỗ giao, không đụng tiền, kho, công nợ."""
    from .models import CustomerSite
    if body.recipient_phone is not None:
        order.recipient_phone = ' '.join(body.recipient_phone.split())
    fields = body.model_fields_set
    if body.save_site and body.delivery_site_id is None:
        address = (order.delivery_address or '').strip()
        if len(address) < 5:
            raise BusinessError('BAD_SITE', 'Địa chỉ khác: nhập địa chỉ giao (ít nhất 5 ký tự) để lưu thành địa điểm.')
        name = ' '.join((body.site_name or '').split()) or address[:200]
        site = CustomerSite(customer_code=order.customer_code, name=name[:200], address=address[:2000],
                            contact_name=(order.contact_name or '')[:200], contact_phone=(order.recipient_phone or '')[:32],
                            note='Lưu từ đơn bán', created_by=user.id)
        session.add(site)
        session.flush()
        from .customer_sites import snapshot as site_snapshot
        audit.record(session, user, 'customer_site.create', 'customer_site', str(site.id), None, site_snapshot(site))
        order.delivery_site_id = site.id
    elif 'delivery_site_id' in fields or 'save_site' in fields:
        if body.delivery_site_id is not None and body.delivery_site_id != order.delivery_site_id:
            site = session.get(CustomerSite, body.delivery_site_id)
            if site is None or site.customer_code != order.customer_code or not site.active:
                raise BusinessError('BAD_SITE', 'Địa điểm giao không thuộc khách này hoặc đã ngừng dùng.')
        order.delivery_site_id = body.delivery_site_id


def sellers(session):
    """Người có thể đứng tên Người bán: tài khoản chính đang dùng có vai trò kinh doanh hoặc giám đốc."""
    from .models import User
    from .nhan_vien_ao import SYSTEM_USERNAME
    rows = session.scalars(select(User).where(User.active.is_(True), User.main_user_id.is_(None), User.username != SYSTEM_USERNAME)
                           .order_by(User.full_name, User.id)).all()
    return [u for u in rows if {'sales', 'director'} & set(u.roles or [])]


def _seller(session, seller_id, fallback):
    if seller_id is None or seller_id == fallback:
        return fallback
    if seller_id not in {u.id for u in sellers(session)}:
        raise BusinessError('BAD_SELLER', 'Người bán phải là nhân viên kinh doanh hoặc giám đốc đang làm việc.')
    return seller_id


def seller_of(order):
    return order.seller_id or order.created_by


def set_seller(session: Session, user, order_id, version, seller_id):
    """Đổi người bán sau khi chốt (TUẤN duyệt 29/12/2026): chỉ giám đốc, có nhật ký. Đơn nháp thì đổi ngay trên form."""
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được đổi người bán trên đơn đã chốt.', status=403)
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        if order.status == 'DA_HUY':
            raise BusinessError('BAD_STATUS', 'Đơn đã hủy, không đổi người bán.', status=409)
        new = _seller(session, seller_id, order.created_by)
        if new == seller_of(order):
            return order
        from .models import User
        before = snapshot(order)
        old_name, new_name = (session.get(User, i).full_name for i in (seller_of(order), new))
        order.seller_id = new
        order.version += 1
        _record(session, user, order, 'seller', before, f'Đổi người bán: {old_name} → {new_name}')
    return order


def _new(session, user, body, quote_id=None, action='create'):
    from .pending_liquidation import check_fulfillment
    check_fulfillment(session,body)
    from . import walk_in
    walk_in.check_terms(session,body)
    if quote_id is not None:
        walk_in.forbid(session,body.customer_code,'đơn từ báo giá')
    # Save-and-confirm must take the exclusive customer lock from the start;
    # upgrading two concurrent FOR SHARE locks later would deadlock.
    customer = quotes._customer(session, body.customer_code, for_update=body.payment_term=='CONG_NO')
    lines = _lines(session, body.lines, price_includes_vat=body.price_includes_vat,discount_amount=body.discount_amount)
    order = SalesOrder(number=next_number(session, 'DB', _today()), customer_code=body.customer_code,
                       quote_id=quote_id, contact_name=body.contact_name, promised_date=body.promised_date,
                       delivery_address=customer.address if body.delivery_address is None else body.delivery_address,
                       note=body.note, status='NHAP', cancel_reason='', created_by=user.id,
                       seller_id=_seller(session, getattr(body, 'seller_id', None), user.id), lines=lines,
                       price_includes_vat=body.price_includes_vat,discount_amount=body.discount_amount,
                       **quotes.lead_values(body, ORDER_LEAD_FIELDS))
    quotes._totals(order)
    _apply_terms(order,body)
    _ship_to(session, user, order, body)
    from .pending_liquidation import check_fulfillment
    check_fulfillment(session,order)
    if getattr(body,'service_ticket_id',None) is not None:
        from .models import ServiceTicket
        ticket=session.scalar(select(ServiceTicket).where(ServiceTicket.id==body.service_ticket_id).with_for_update(read=True))
        if ticket is None or ticket.customer_code!=order.customer_code or ticket.status not in ('MOI','DA_GIAO','DA_NHAN','DA_HEN','DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):
            raise BusinessError('BAD_SERVICE_TICKET','Phiếu dịch vụ cùng chuyến phải đang mở và cùng khách.')
        order.service_ticket_id=ticket.id
    session.add(order)
    _record(session, user, order, action, None)
    return order


def create(session: Session, user, body: SalesOrderIn):
    check_writer(user)
    with _transaction(session):
        order = _new(session, user, body)
    return order


def create_from_quote(session: Session, user, quote_id, body: SalesOrderFromQuote):
    check_writer(user)
    with _transaction(session):
        # Khóa nguồn để hai yêu cầu cùng lúc không dùng cùng báo giá.
        quote = quotes._load(session, quote_id, lock=True)
        quotes._version(quote, body.version)
        if quote.status != 'CHAP_NHAN':
            raise BusinessError('BAD_STATUS', 'Chỉ lập đơn bán từ báo giá đã được khách chấp nhận.', status=409)
        if session.scalar(select(SalesOrder.id).where(SalesOrder.quote_id == quote_id, SalesOrder.status != 'DA_HUY')) is not None:
            raise _quote_used()
        goods = {line.line_no for line in quote.lines if line.product_code}
        if set(body.warehouses) - goods:
            raise BusinessError('BAD_LINE', 'Chỉ chọn kho cho các dòng hàng trong báo giá.', {'line_nos': sorted(set(body.warehouses)-goods)})
        lines = [SalesOrderLineIn(kind='HANG' if line.product_code else 'KHAC',
                 warehouse_code=body.warehouses.get(line.line_no),
                 **{field: getattr(line, field) for field in ('product_code','description','qty','unit','unit_price','vat_rate')})
                 for line in quote.lines]
        order = _new(session, user, SalesOrderIn(customer_code=quote.customer_code,
                     price_includes_vat=quote.price_includes_vat,discount_amount=quote.discount_amount,
                     contact_name=quote.contact_name if body.contact_name is None else body.contact_name,
                     delivery_address=body.delivery_address, note=quote.note if body.note is None else body.note,
                     lines=lines, promised_date=body.promised_date, **{k:getattr(body,k) for k in TERM_FIELDS},
                     **{k:getattr(body,k) for k in body.model_fields_set & SHIP_TO_FIELDS},
                     **_lead_from_quote(quote, body)), quote_id, 'create_from_quote')
    return order


def update_lines(session: Session, user, order_id, body: SalesOrderUpdate):
    check_writer(user)
    with _transaction(session):
        return update_in_tx(session,user,order_id,body)


def update_in_tx(session: Session, user, order_id, body: SalesOrderUpdate):
    check_writer(user)
    order = _load(session, order_id, lock=True)
    _version(order, body.version)
    if order.status != 'NHAP':
        raise BusinessError('PRICE_LOCKED', 'Đơn bán đã chốt hoặc đã hủy, không sửa dòng được.', status=409)
    quotes._customer(session, order.customer_code,
                     for_update=(body.payment_term if 'payment_term' in body.model_fields_set else order.payment_term)=='CONG_NO')
    lines = _lines(session, body.lines, price_includes_vat=body.price_includes_vat,discount_amount=body.discount_amount)
    before = snapshot(order)
    order.lines.clear()
    session.flush()
    order.lines = lines
    order.price_includes_vat, order.discount_amount = body.price_includes_vat, body.discount_amount
    for field in ('contact_name', 'delivery_address', 'note'):
        value = getattr(body, field)
        if value is not None:
            setattr(order, field, value)
    if 'promised_date' in body.model_fields_set:
        order.promised_date = body.promised_date
    if body.seller_id is not None:
        order.seller_id = _seller(session, body.seller_id, order.created_by)
    _ship_to(session, user, order, body)
    quotes.apply_lead(order, body, ORDER_LEAD_FIELDS)
    order.version += 1
    quotes._totals(order)
    _apply_terms(order,body,partial=True)
    from .pending_liquidation import check_fulfillment
    check_fulfillment(session,order)
    from . import walk_in
    walk_in.check_terms(session,order)
    from .sales_receipts import balance
    paid=balance(order)['paid']
    if paid > order.total:
        raise BusinessError('BELOW_PAID', 'Tổng đơn không được thấp hơn số tiền khách đã trả.', {'paid': paid, 'total': order.total}, status=409)
    _record(session, user, order, 'update_lines', before)
    return order


def returning_codes(session, customer_codes) -> set:
    """Trong các mã khách này, mã nào đã là khách cũ (dùng cho ô chọn khách)."""
    from .models import ServiceTicket
    codes = [c for c in customer_codes if c]
    if not codes:
        return set()
    done = set(session.scalars(select(SalesOrder.customer_code).where(SalesOrder.customer_code.in_(codes), SalesOrder.delivered_at.is_not(None),
                                                                     SalesOrder.status != 'DA_HUY').distinct()))
    done |= set(session.scalars(select(ServiceTicket.customer_code).where(ServiceTicket.customer_code.in_(codes),
                                                                         ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG'))).distinct()))
    return done


def returning_customer(session, customer_code, exclude_order_id=None) -> bool:
    """Khách cũ: đã có đơn bán giao xong hoặc phiếu dịch vụ hoàn thành trước đơn này."""
    from .models import ServiceTicket
    stmt = select(SalesOrder.id).where(SalesOrder.customer_code == customer_code, SalesOrder.delivered_at.is_not(None),
                                       SalesOrder.status != 'DA_HUY')
    if exclude_order_id is not None:
        stmt = stmt.where(SalesOrder.id != exclude_order_id)
    if session.scalar(stmt.limit(1)) is not None:
        return True
    return session.scalar(select(ServiceTicket.id).where(ServiceTicket.customer_code == customer_code,
                                                         ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG'))).limit(1)) is not None


def confirm(session: Session, user, order_id, version, credit_override_reason='', below_cost_reason=''):
    check_writer(user)
    with _transaction(session):
        return confirm_in_tx(session,user,order_id,version,credit_override_reason,below_cost_reason)


def confirm_in_tx(session, user, order_id, version, credit_override_reason='', below_cost_reason=''):
    check_writer(user)
    order = _load(session, order_id, lock=True)
    _version(order, version)
    _status(order, ('NHAP',))
    if not order.lines:
        raise BusinessError('EMPTY_LINES', 'Đơn bán phải có ít nhất một dòng trước khi chốt.')
    quotes._customer(session, order.customer_code, for_update=order.payment_term=='CONG_NO')
    if order.fulfillment=='KHACH_LAY_SAU' and order.promised_date is None:
        raise BusinessError('PROMISED_DATE_REQUIRED','Đơn Khách lấy sau phải có ngày hẹn lấy hàng trước khi chốt.')
    from .pending_liquidation import check_fulfillment
    check_fulfillment(session,order)
    from . import walk_in
    walk_in.check_confirm(session,order)
    _lines(session, [SalesOrderLineIn.model_validate(line, from_attributes=True) for line in order.lines], require_warehouse=True,
           price_includes_vat=order.price_includes_vat,discount_amount=order.discount_amount)
    stock_posting._lock_balances(session,{(l.warehouse_code,l.product_code) for l in order.lines if l.kind=='HANG'})
    from .pending_liquidation import check_prices
    check_prices(session,user,order)
    before = snapshot(order)
    quotes._totals(order)
    # Bán dưới giá vốn (TUẤN 11/11/2026): thiếu lý do thì chặn, trừ giám đốc; ghi nhật ký cho báo cáo sáng.
    from . import below_cost
    below_cost.check_confirm(session,user,order,below_cost_reason)
    _apply_terms(order,order)
    # Nguồn khách tự điền (TUẤN duyệt 29/12/2026): khách đã từng mua / sửa thì ghi Khách cũ, không hỏi.
    if not order.lead_source and not walk_in.is_walk_in(session,order.customer_code) and returning_customer(session,order.customer_code,order.id):
        order.lead_source='KHACH_CU'
    credit_note=_check_credit(session,user,order,credit_override_reason)
    order.status, order.receivable = 'DA_CHOT', 0
    order.confirmed_at, order.confirmed_by = datetime.now(UTC), user.id
    stock_reservations.keep_in_tx(session, user, order)
    _record(session, user, order, 'confirm', before, credit_note)
    # Đơn kèm phiếu đã có thợ: tự giao cho thợ của phiếu (TUẤN 07/11/2026).
    from . import delivery_claim
    delivery_claim.follow_on_confirm(session, user, order)
    return order


def delivery_sums(session, order_id):
    return {r.order_line_no: dict(qty=r.qty, amount=int(r.amount), vat_amount=int(r.vat_amount))
            for r in session.execute(select(SalesDeliveryLine.order_line_no,
                func.sum(SalesDeliveryLine.qty).label('qty'), func.sum(SalesDeliveryLine.amount).label('amount'),
                func.sum(SalesDeliveryLine.vat_amount).label('vat_amount')).join(SalesDelivery)
                .where(SalesDelivery.order_id == order_id, SalesDelivery.status == 'DA_GIAO')
                .group_by(SalesDeliveryLine.order_line_no))}


def first_delivery():
    return select(func.min(SalesDelivery.delivered_at)).where(
        SalesDelivery.order_id == SalesOrder.id, SalesDelivery.status == 'DA_GIAO').correlate(SalesOrder).scalar_subquery()


def delivery_discount(session, order, target):
    """Read-only print allocation; reconcile discount on the last shipment."""
    if not order.discount_amount:return 0
    originals={line.line_no:line for line in order.lines}
    allocated={}
    shipments=(g for g in deliveries(session,order.id) if g.status=='DA_GIAO' or g.id==target.id)
    for shipment in sorted(shipments,key=lambda g:(g.delivered_at,g.id)):
        discount=0
        for piece in shipment.lines:
            line=originals[piece.order_line_no]
            old_qty,old_discount=allocated.get(line.line_no,(Decimal(0),0))
            full=quotes.entered_line_total(line)-(line.amount+line.vat_amount if order.price_includes_vat else line.amount)
            share=full-old_discount if old_qty+piece.qty==line.qty else min(full-old_discount,quotes.proportion(full,piece.qty,line.qty))
            allocated[line.line_no]=(old_qty+piece.qty,old_discount+share)
            discount+=share
        if shipment.id==target.id:return discount
    return 0


def remaining_lines(session, order):
    sums = delivery_sums(session, order.id)
    return {line.line_no: dict(delivered=sums.get(line.line_no, {}).get('qty', Decimal(0)),
            remaining=line.qty-line.closed_qty-sums.get(line.line_no, {}).get('qty', Decimal(0))) for line in order.lines}



def returned_total_sql():
    return func.coalesce(select(func.sum(SalesReturn.total)).where(SalesReturn.order_id==SalesOrder.id,
        SalesReturn.status=='DA_NHAN').correlate(SalesOrder).scalar_subquery(),0)


def effective_total(order):
    """Trần còn hiệu lực: dòng nguyên giữ giá gốc; dòng đóng giữ đúng tiền các GH.

    Bù làm tròn có thể lệch một đồng so với nhân tỷ lệ. Khi đóng không
    tính lại tiền đã giao, kể cả đã chia thành nhiều GH.
    """
    from sqlalchemy.orm import object_session
    from .models import SalesReturn
    returned=object_session(order).scalar(select(func.coalesce(func.sum(SalesReturn.total),0)).where(SalesReturn.order_id==order.id,SalesReturn.status=='DA_NHAN'))
    if not any(line.closed_qty for line in order.lines):
        return order.total-returned
    sums = delivery_sums(object_session(order), order.id)
    total = 0
    for line in order.lines:
        if not line.closed_qty:
            total += line.amount+line.vat_amount
            continue
        old = sums.get(line.line_no,dict(qty=0,amount=0,vat_amount=0))
        remaining = line.qty-line.closed_qty-old['qty']
        if quotes.adjusted_pricing(order):
            piece=quotes.proportion(line.amount,remaining,line.qty)+quotes.proportion(line.vat_amount,remaining,line.qty)
            value=min(line.amount+line.vat_amount-old['amount']-old['vat_amount'],piece)
        else:
            amount=quotes._round(remaining*line.unit_price)
            value=amount+quotes._round(Decimal(amount)*line.vat_rate/100)
        total += old['amount']+old['vat_amount']+value
    return total-returned


def _recompute(session, order):
    sums = delivery_sums(session, order.id)
    done = all(sums.get(l.line_no, {}).get('qty', Decimal(0)) + l.closed_qty == l.qty for l in order.lines)
    last = session.execute(select(SalesDelivery.delivered_at, SalesDelivery.delivered_by)
        .where(SalesDelivery.order_id == order.id, SalesDelivery.status == 'DA_GIAO')
        .order_by(SalesDelivery.delivered_at.desc(), SalesDelivery.id.desc()).limit(1)).first()
    order.status = 'DA_GIAO' if done else 'GIAO_MOT_PHAN' if sums else 'DA_CHOT'
    order.delivered_at, order.delivered_by = last if last else (None, None)
    order.version += 1


def delivery_snapshot(delivery):
    fields = ('id','number','order_id','delivered_at','delivered_by','receiver_name','carrier_name','tracking_code','note','subtotal','vat_total',
              'total','status','void_reason','voided_by','voided_at','version')
    data = {}
    for key in fields:
        value = getattr(delivery,key)
        data[key] = value.isoformat() if isinstance(value,date) else value
    data['lines'] = [dict(order_line_no=l.order_line_no,qty=str(l.qty),amount=l.amount,vat_amount=l.vat_amount,
                          warehouse_code=l.warehouse_code,stock_doc_id=l.stock_doc_id) for l in delivery.lines]
    return data


def deliveries(session, order_id):
    return list(session.scalars(select(SalesDelivery).options(selectinload(SalesDelivery.lines))
        .where(SalesDelivery.order_id == order_id).order_by(SalesDelivery.delivered_at, SalesDelivery.id)))


def deliver(session: Session, user, order_id, version, lines=None, receiver_name='', note='', carrier_name='', tracking_code=''):
    if not has_role(user, *DELIVERERS):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh, kho hoặc giám đốc được giao đơn bán.', status=403)
    with _transaction(session):
        return deliver_in_tx(session,user,order_id,version,lines,receiver_name,note,carrier_name,tracking_code)


def deliver_in_tx(session, user, order_id, version, lines=None, receiver_name='', note='', carrier_name='', tracking_code='', *, _stamp=None, _technician=False):
    if not _technician and not has_role(user,*DELIVERERS):
        raise BusinessError('FORBIDDEN','Chỉ kinh doanh, kho hoặc giám đốc được giao đơn bán.',status=403)
    from .schemas import SalesDeliveryIn
    order = _load(session, order_id, lock=True)
    from .pending_liquidation import check_fulfillment
    check_fulfillment(session,order,for_technician=_technician)
    actual_warehouse = None
    if _technician:
        from .technician_deliveries import check_assignee, warehouse
        check_assignee(user, order)
        actual_warehouse = warehouse(session, order.delivery_assignee_id).code
    elif order.delivery_assignee_id is not None:
        raise BusinessError('TECH_DELIVERY_REQUIRED','Đơn đã giao thợ phải xuất từ kho thợ qua giao đơn.',status=409)
    _version(order, version)
    _status(order, ('DA_CHOT', 'GIAO_MOT_PHAN'))
    body = SalesDeliveryIn(version=version, lines=lines, receiver_name=receiver_name, note=note, carrier_name=carrier_name, tracking_code=tracking_code)
    if order.fulfillment!='VAN_CHUYEN' and (body.carrier_name.strip() or body.tracking_code.strip()):
        raise BusinessError('BAD_FULFILLMENT','Chỉ đơn gửi vận chuyển mới có đơn vị vận chuyển hoặc mã vận đơn.')
    sums = delivery_sums(session, order.id)
    remaining = remaining_lines(session, order)
    quantities = {n: state['remaining'] for n,state in remaining.items()} if body.lines is None else {}
    if body.lines is not None:
        for part in body.lines:
            if part.order_line_no in quantities or part.order_line_no not in remaining:
                raise BusinessError('OVER_DELIVERY', 'Dòng giao hàng không thuộc đơn hoặc bị trùng.', status=409)
            quantities[part.order_line_no] = part.qty
    if any(q < 0 or q > remaining[n]['remaining'] for n,q in quantities.items()):
        raise BusinessError('OVER_DELIVERY', 'Số giao vượt số lượng còn lại của đơn.', status=409)
    parts = [l for l in order.lines if quantities.get(l.line_no, 0) > 0]
    if not parts:
        raise BusinessError('EMPTY_DELIVERY', 'Phải có ít nhất một dòng giao lớn hơn 0.')
    _lines(session, [SalesOrderLineIn.model_validate(l, from_attributes=True) for l in parts], require_warehouse=True)
    if _technician:
        for line in parts:
            if line.kind == 'HANG':
                held = session.scalar(select(func.coalesce(func.sum(stock_reservations.StockReservation.qty),0)).where(
                    stock_reservations.StockReservation.order_id==order.id,
                    stock_reservations.StockReservation.order_line_id==line.line_no,
                    stock_reservations.StockReservation.warehouse_code==actual_warehouse,
                    stock_reservations.StockReservation.status=='GIU'))
                if quantities[line.line_no] > held:
                    raise BusinessError('OVER_DELIVERY','Số giao vượt hàng giữ của đơn tại kho thợ.',status=409)
    before = snapshot(order)
    stamp = _stamp or datetime.now(UTC)
    gh = SalesDelivery(number=next_number(session,'GH',stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()),
        order_id=order.id, delivered_at=stamp, delivered_by=user.id, receiver_name=body.receiver_name, note=body.note,
        carrier_name=body.carrier_name.strip(), tracking_code=body.tracking_code.strip(),
        subtotal=0, vat_total=0, total=0, status='DA_GIAO', void_reason='', lines=[])
    by_wh = {}
    for line in parts:
        qty = quantities[line.line_no]
        old = sums.get(line.line_no, dict(qty=0, amount=0, vat_amount=0))
        # Chỉ bù tiền khi giao đủ toàn bộ dòng, không thu phần đã đóng.
        final = old['qty'] + qty == line.qty
        if quotes.adjusted_pricing(order):
            amount=line.amount-old['amount'] if final else min(line.amount-old['amount'],quotes.proportion(line.amount,qty,line.qty))
            vat=line.vat_amount-old['vat_amount'] if final else min(line.vat_amount-old['vat_amount'],quotes.proportion(line.vat_amount,qty,line.qty))
        else:
            amount = line.amount-old['amount'] if final else quotes._round(qty*line.unit_price)
            vat = line.vat_amount-old['vat_amount'] if final else quotes._round(Decimal(amount)*line.vat_rate/100)
        piece = SalesDeliveryLine(order_id=order.id, order_line_no=line.line_no, qty=qty,
            amount=amount, vat_amount=vat, warehouse_code=(actual_warehouse or line.warehouse_code) if line.kind=='HANG' else None)
        gh.lines.append(piece)
        gh.subtotal += amount
        gh.vat_total += vat
        if line.kind == 'HANG':
            by_wh.setdefault(actual_warehouse or line.warehouse_code, []).append((line,piece))
    gh.total = gh.subtotal+gh.vat_total
    session.add(gh)
    session.flush()
    from .sales_warranty import enroll_in_tx
    enroll_in_tx(session,user,order,gh,parts,quantities,body.lines)
    # Lấy số PX trước khóa tồn, cùng thứ tự với các luồng xuất kho khác.
    # Nếu khóa tồn rồi chờ doc_counters.PX, có thể deadlock với xuất DV.
    docs = []
    liquidation=[]
    if any(session.get(Warehouse,w).kind=='LOI' for w in by_wh):
        lock_counter(session,'XL',stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date())
        lock_counter(session,'PX',stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date())
    for wh in sorted(by_wh):
        pairs = by_wh[wh]
        if session.get(Warehouse,wh).kind=='LOI':
            liquidation.extend((wh,line,piece) for line,piece in pairs);continue
        doc = stock_docs.insert(session,user,StockDocIn(kind='PX', warehouse_code=wh,
            doc_date=stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date(), customer_code=order.customer_code,
            reason=f'Giao {gh.number} cho {order.number}', lines=[StockDocLineIn(product_code=l.product_code,
                qty=p.qty, note=f'{order.number} dòng {l.line_no}; {gh.number}') for l,p in pairs]), source_kind='SALES_DELIVERY')
        docs.append((doc,pairs))
    stock_posting._lock_balances(session, {(actual_warehouse or l.warehouse_code,l.product_code) for l in parts if l.kind=='HANG'})
    for doc,pairs in docs:
        stock_posting.post_in_tx(session,user,doc.id,None,for_order_id=order.id)
        for line,piece in pairs:
            piece.stock_doc_id = doc.id
            line.stock_doc_id = doc.id  # liên kết gần nhất để giữ tương thích API cũ
            stock_reservations.split_in_tx(session,user,order,line,piece.qty,gh.number,piece.warehouse_code)
    from .pending_liquidation import deliver_in_tx as liquidate
    for wh,line,piece in liquidation:
        rows=liquidate(session,user,gh,line,piece.qty,wh)
        piece.stock_doc_id=line.stock_doc_id=rows[0].stock_doc_id
        stock_reservations.split_in_tx(session,user,order,line,piece.qty,gh.number,piece.warehouse_code)
    session.flush()
    _recompute(session,order)
    order.receivable = (order.receivable or 0)+gh.total
    audit.record(session,user,'sales_delivery.create','sales_delivery',str(gh.id),None,delivery_snapshot(gh))
    _record(session,user,order,'deliver',before)
    return order


def close_remaining(session, user, order_id, reason, version):
    with _transaction(session):
        order = _load(session,order_id,lock=True)
        if not (has_role(user,'director') or (has_role(user,'sales') and user.id in (order.created_by,order.seller_id))):
            raise BusinessError('FORBIDDEN','Chỉ người lập đơn hoặc giám đốc được đóng phần còn lại.',status=403)
        _version(order,version)
        _status(order,('GIAO_MOT_PHAN',))
        reason = (reason or '').strip()
        if not reason:
            raise BusinessError('REASON_REQUIRED','Phải nhập lý do đóng phần còn lại.')
        from . import sales_receipts
        current=sales_receipts.balance(order)
        paid=current['paid']+current['pending']
        if paid > order.receivable:
            raise BusinessError('OVER_PAID','Khách đã trả nhiều hơn phần giao; xử lý hoàn tiền trước',status=409)
        before = snapshot(order)
        state = remaining_lines(session,order)
        for line in order.lines:
            line.closed_qty += state[line.line_no]['remaining']
        stock_reservations.close_in_tx(session,user,order,reason=reason)
        _recompute(session,order)
        _record(session,user,order,'close_remaining',before,reason)
    return order


def void_delivery(session, user, delivery_id, reason, version):
    if not has_role(user,'director'):
        raise BusinessError('FORBIDDEN','Chỉ giám đốc được hủy lần giao.',status=403)
    with _transaction(session):
        order_id = session.scalar(select(SalesDelivery.order_id).where(SalesDelivery.id==delivery_id))
        if order_id is None:
            raise BusinessError('NOT_FOUND','Không tìm thấy lần giao.',status=404)
        order = _load(session,order_id,lock=True)
        gh = session.scalar(select(SalesDelivery).options(selectinload(SalesDelivery.lines)).where(
            SalesDelivery.id==delivery_id).with_for_update().execution_options(populate_existing=True))
        _version(gh,version)
        _status(gh,('DA_GIAO',))
        if gh.delivered_at.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()!=datetime.now(UTC).astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date():
            raise BusinessError('USE_RETURN','Dùng phiếu trả hàng.',status=409)
        from .models import SalesReturn, SalesReturnLine
        if session.scalar(select(SalesReturn.id).join(SalesReturnLine).where(SalesReturnLine.delivery_id==gh.id,SalesReturn.status=='DA_NHAN').limit(1)) is not None:
            raise BusinessError('HAS_RETURNS','Lần giao đã có phiếu trả còn hiệu lực.',status=409)
        reason=(reason or '').strip()
        if not reason:
            raise BusinessError('REASON_REQUIRED','Phải nhập lý do hủy lần giao.')
        before, old = snapshot(order), delivery_snapshot(gh)
        from .pending_liquidation import delivery_rows,void_delivery_in_tx
        from .sales_warranty import void_delivery_in_tx as void_serials
        void_serials(session,user,gh)
        liquid_docs={r.stock_doc_id for r in delivery_rows(session,gh.id)}
        void_delivery_in_tx(session,user,gh.id,f'{gh.number}: {reason}')
        for doc_id in sorted({l.stock_doc_id for l in gh.lines if l.stock_doc_id}-liquid_docs):
            stock_posting.void_in_tx(session,user,doc_id,f'{gh.number}: {reason}',None)
        gh.status, gh.void_reason = 'DA_HUY', reason
        gh.voided_by, gh.voided_at = user.id, datetime.now(UTC)
        session.flush()
        _recompute(session,order)
        order.receivable -= gh.total
        audit.record(session,user,'sales_delivery.void','sales_delivery',str(gh.id),old,delivery_snapshot(gh),reason)
        _record(session,user,order,'void_delivery',before,reason)
    return order


def cancel(session: Session, user, order_id, reason, version):
    check_writer(user)
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        _status(order, ('NHAP', 'DA_CHOT'))
        reason = (reason or '').strip()
        if not reason:
            raise BusinessError('REASON_REQUIRED', 'Phải nhập lý do hủy đơn bán.')
        if session.scalar(select(SalesReceipt.id).where(SalesReceipt.order_id == order.id,
                          SalesReceipt.status=='CHO_XAC_NHAN').limit(1)) is not None:
            raise BusinessError('HAS_RECEIPTS', 'Tài chính phải từ chối hoặc hủy báo thu trước', status=409)
        before = snapshot(order)
        stock_reservations.close_in_tx(session, user, order, reason=reason)
        order.status, order.cancel_reason = 'DA_HUY', reason
        if order.receivable is not None:
            order.receivable = 0
        # Giữ tổng và liên kết PX để xem lại lịch sử sau hủy; không còn số phải thu.
        from . import sales_refunds
        sales_refunds.for_cancel_in_tx(session,user,order,reason)
        _record(session, user, order, 'cancel', before, reason)
    return order


def reopen(session: Session, user, order_id, reason, version):
    """Đưa đơn Đã chốt về Nháp để sửa dòng/giá (TUẤN 03/11/2026).

    Chỉ khi chưa giao lần nào, chưa phân công thợ giao, không còn báo thu chờ xác nhận
    và không có phiếu hoàn tiền. Hàng đang giữ được thả; chốt lại sẽ giữ hàng và kiểm hạn mức lại.
    Tiền khách đã ứng (báo thu đã xác nhận) vẫn nằm trên đơn.
    """
    check_writer(user)
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        _status(order, ('DA_CHOT',))
        reason = (reason or '').strip()
        if len(reason) < 3:
            raise BusinessError('REASON_REQUIRED', 'Phải ghi lý do mở lại đơn bán.')
        # Lần giao đã hủy vẫn trỏ tới dòng đơn, nên đơn từng giao (kể cả đã hủy) không mở lại.
        if session.scalar(select(SalesDelivery.id).where(SalesDelivery.order_id == order.id).limit(1)) is not None:
            raise BusinessError('HAS_DELIVERIES', 'Đơn đã có lần giao hàng (kể cả lần đã hủy), không mở lại được.', status=409)
        if order.delivery_assignee_id is not None:
            raise BusinessError('HAS_ASSIGNEE', 'Đơn đã phân công thợ giao, không mở lại được.', status=409)
        if session.scalar(select(SalesReceipt.id).where(SalesReceipt.order_id == order.id,
                          SalesReceipt.status == 'CHO_XAC_NHAN').limit(1)) is not None:
            raise BusinessError('HAS_RECEIPTS', 'Tài chính phải xác nhận hoặc từ chối báo thu trước.', status=409)
        from .models import SalesRefund
        if session.scalar(select(SalesRefund.id).where(SalesRefund.order_id == order.id,
                          SalesRefund.status.in_(('CHO_DUYET', 'DA_CHI'))).limit(1)) is not None:
            raise BusinessError('HAS_REFUNDS', 'Đơn có phiếu hoàn tiền, không mở lại được.', status=409)
        before = snapshot(order)
        stock_reservations.close_in_tx(session, user, order, reason='Mở lại để sửa: ' + reason)
        order.status, order.receivable = 'NHAP', None
        order.confirmed_at = order.confirmed_by = None
        order.version += 1
        _record(session, user, order, 'reopen', before, reason)
    return order


def copy_cancelled(session, user, order_id):
    """Lập đơn bán Nháp mới chép khách, giao nhận, thanh toán và dòng hàng từ đơn đã hủy (TUẤN 03/11/2026).

    Giá chép nguyên giá cũ, vẫn sửa được trước khi chốt. Không chép báo giá, thợ giao hay phiếu dịch vụ.
    """
    from .schemas import SalesOrderIn
    check_writer(user)
    with _transaction(session):
        old = _load(session, order_id)
        if old.status != 'DA_HUY':
            raise BusinessError('BAD_STATUS', 'Chỉ lập lại từ đơn bán đã hủy.', status=409)
        body = SalesOrderIn(customer_code=old.customer_code, contact_name=old.contact_name, delivery_address=old.delivery_address,
                            recipient_phone=old.recipient_phone,
                            delivery_site_id=old.delivery_site_id if old.delivery_site and old.delivery_site.active else None,
                            note=old.note, fulfillment=old.fulfillment, payment_term=old.payment_term, due_days=old.due_days,
                            deposit_amount=old.deposit_amount if old.payment_term == 'DAT_COC' else None,
                            price_includes_vat=old.price_includes_vat, discount_amount=old.discount_amount,
                            **quotes.lead_values(old, ORDER_LEAD_FIELDS),
                            lines=[SalesOrderLineIn.model_validate(line, from_attributes=True) for line in old.lines])
        order = _new(session, user, body, action='copy')
        audit.record(session, user, 'sales_order.copy_from', 'sales_order', str(order.id), None, snapshot(order), 'Lập lại từ ' + old.number)
    return order


def change_customer(session, user, order_id, version, customer_code):
    """Đổi khách của đơn còn Nháp (TUẤN 03/11/2026): chọn nhầm khách không phải bỏ đơn lập lại.

    Đơn lập từ báo giá giữ khách của báo giá; đơn đã có báo thu không đổi khách.
    Người nhận và địa chỉ giao điền lại theo khách mới; hạn mức nợ kiểm lại khi chốt.
    """
    check_writer(user)
    code = (customer_code or '').strip()
    if not code:
        raise BusinessError('BAD_CUSTOMER', 'Chọn khách mới trong danh sách tìm.')
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        _status(order, ('NHAP',))
        if order.quote_id is not None:
            raise BusinessError('FROM_QUOTE', 'Đơn lập từ báo giá giữ khách của báo giá, không đổi được.', status=409)
        if session.scalar(select(SalesReceipt.id).where(SalesReceipt.order_id == order.id,
                          SalesReceipt.status.in_(('CHO_XAC_NHAN', 'DA_XAC_NHAN'))).limit(1)) is not None:
            raise BusinessError('HAS_RECEIPTS', 'Đơn đã có báo thu, không đổi khách được.', status=409)
        if code == order.customer_code:
            return order
        customer = quotes._customer(session, code)
        before = snapshot(order)
        order.customer_code = customer.code
        order.contact_name, order.delivery_address = '', customer.address or ''
        order.delivery_site_id, order.recipient_phone = None, ''
        order.credit_override_by, order.credit_override_reason = None, ''
        from . import walk_in
        walk_in.check_terms(session, order)
        order.version += 1
        _record(session, user, order, 'change_customer', before)
    return order


DELIVERY_INFO_FIELDS = ('contact_name', 'delivery_address', 'note')


def change_delivery_info(session, user, order_id, version, contact_name, delivery_address, note, ship_to=None):
    """Sửa người nhận, địa chỉ giao, ghi chú sau khi chốt, tới khi giao đủ (TUẤN 03/11/2026).

    ship_to (SalesOrderShipTo, 23/12/2026): địa điểm giao, SĐT người nhận, lưu địa chỉ mới thành địa điểm.
    Không đụng hàng, giá, tiền hay kho; nhật ký giữ giá trị cũ và mới.
    """
    check_writer(user)
    values = {'contact_name': (contact_name or '').strip(), 'delivery_address': (delivery_address or '').strip(),
              'note': (note or '').strip()}
    if len(values['contact_name']) > 200 or len(values['delivery_address']) > 2000 or len(values['note']) > 4000:
        raise BusinessError('BAD_FORM', 'Người nhận tối đa 200 ký tự, địa chỉ tối đa 2000, ghi chú tối đa 4000 ký tự.')
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        _status(order, ('DA_CHOT', 'GIAO_MOT_PHAN'))
        if ship_to is not None:
            # Chỉ so sánh trước; đổi thật sau khi chụp nhật ký.
            same_ship = (not ship_to.save_site and ('delivery_site_id' not in ship_to.model_fields_set or ship_to.delivery_site_id == order.delivery_site_id)
                         and (ship_to.recipient_phone is None or ' '.join(ship_to.recipient_phone.split()) == order.recipient_phone))
        else:
            same_ship = True
        if same_ship and all(getattr(order, k) == v for k, v in values.items()):
            return order
        before = snapshot(order)
        for k, v in values.items():
            setattr(order, k, v)
        if ship_to is not None:
            _ship_to(session, user, order, ship_to)
        order.version += 1
        _record(session, user, order, 'delivery_info', before)
    return order


def change_lead(session, user, order_id, version, body):
    """Giám đốc sửa nguồn khách sau khi chốt (TUẤN duyệt 16/11/2026). Không đụng hàng, giá, tiền, kho; có nhật ký."""
    if 'director' not in user.roles:
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc sửa nguồn khách sau khi chốt.', status=403)
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        if order.status == 'NHAP':
            raise BusinessError('BAD_STATUS', 'Đơn còn nháp: sửa ngay trên đơn.', status=409)
        values = {f: getattr(body, f) for f in ORDER_LEAD_FIELDS}
        if all(getattr(order, k) == v for k, v in values.items()):
            return order
        before = snapshot(order)
        for k, v in values.items():
            setattr(order, k, v)
        order.version += 1
        _record(session, user, order, 'lead', before)
    return order


def set_promised_date(session, user, order_id, promised_date, version):
    check_writer(user)
    with _transaction(session):
        order = _load(session, order_id, lock=True)
        _version(order, version)
        _status(order, ('NHAP','DA_CHOT','GIAO_MOT_PHAN'))
        before = snapshot(order)
        order.promised_date = promised_date
        check_pickup_date(order)
        order.version += 1
        _record(session, user, order, 'promise', before)
    return order


def check_pickup_date(order):
    """Khách lấy sau phải có ngày hẹn từ lúc chốt, để mục "Khách hẹn lấy quá ngày" nhắc được (TUẤN 10/12/2026)."""
    if order.status!='NHAP' and order.fulfillment=='KHACH_LAY_SAU' and order.promised_date is None:
        raise BusinessError('PROMISED_DATE_REQUIRED','Đơn Khách lấy sau phải có ngày hẹn lấy hàng.')


def _drop_technician(session,order):
    """Bỏ Thợ giao sau chốt: thợ còn giữ hàng của đơn thì chặn; chưa giữ thì tự thu hồi thợ (TUẤN 10/12/2026)."""
    if order.delivery_assignee_id is None:
        return
    from .technician_deliveries import held_by_tech
    if held_by_tech(session,order):
        raise BusinessError('TECH_HOLDS_STOCK','Thợ đang giữ hàng của đơn. Cho thợ trả hàng về kho trước rồi mới đổi cách nhận hàng.',status=409)
    order.delivery_assignee_id,order.delivery_assigned_at=None,None


TERM_FIELDS = ('fulfillment','payment_term','due_days','deposit_amount')


def _apply_terms(order, body, partial=False):
    old_term=order.payment_term
    for key in TERM_FIELDS:
        if not partial or key in body.model_fields_set:
            value=getattr(body,key)
            if value is None and key!='deposit_amount':
                raise BusinessError('BAD_TERMS','Cách nhận hàng hoặc điều kiện thanh toán chưa hợp lệ.')
            setattr(order,key,value)
    if partial and old_term!='CONG_NO' and order.payment_term=='CONG_NO' and 'due_days' not in body.model_fields_set:
        order.due_days=30
    if order.payment_term!='CONG_NO':
        order.due_days=0
    if order.payment_term=='DAT_COC':
        if not order.deposit_amount or not 0<order.deposit_amount<=order.total:
            raise BusinessError('BAD_DEPOSIT','Tiền cọc dự kiến phải lớn hơn 0 và không vượt tổng đơn.')
    else:
        order.deposit_amount=None


def credit_breakdown(state,customer,total):
    def money(value):
        return format(value,',').replace(',','.')
    return (f"Nợ thực tế: {money(state['actual_debt'])}; đơn chốt chưa giao: {money(state['committed'])}; "
            f'đơn này: {money(total)}; hạn mức: {money(customer.credit_limit)}.')


def credit_warning(session,customer,total,*,exclude_order_id=None):
    """Cảnh báo công nợ (không chặn, TUẤN 2026-10-26): '' khi khách được nợ và còn trong hạn mức."""
    if customer is None:
        return ''
    state=credit_state(session,customer,total,exclude_order_id=exclude_order_id)
    if state['allowed']:
        return ''
    head='Khách chưa được nợ' if not customer.allow_debt else 'Khách vượt hạn mức nợ'
    return f'{head}. {credit_breakdown(state,customer,total)} Vẫn chốt được, đơn sẽ ghi dấu chốt vượt hạn mức để theo dõi.'


def _check_credit(session,user,order,reason):
    """Chỉ cảnh báo: khách chưa được nợ hay vượt hạn mức vẫn chốt được (mọi vai trò).
    Đơn ghi người chốt + ghi chú (không bắt buộc) vào credit_override_*; audit ghi số liệu lúc chốt."""
    reason=(reason or '').strip()
    if order.payment_term!='CONG_NO':
        return ''
    customer=quotes._customer(session,order.customer_code,for_update=True)
    state=credit_state(session,customer,order.total,exclude_order_id=order.id)
    if state['allowed']:
        return ''
    order.credit_override_by,order.credit_override_reason=user.id,reason
    head='chưa được nợ' if not customer.allow_debt else 'vượt hạn mức nợ'
    note=f'Chốt khi khách {head}. {credit_breakdown(state,customer,order.total)}'
    return note+(f' Ghi chú: {reason}' if reason else '')


def change_options(session,user,order_id,body):
    check_writer(user)
    with _transaction(session):
        order=_load(session,order_id,lock=True)
        _version(order,body.version)
        _status(order,('NHAP','DA_CHOT','GIAO_MOT_PHAN'))
        changed=set(body.model_fields_set)-{'version'}
        if order.status!='NHAP' and changed-{'fulfillment'}:
            raise BusinessError('PRICE_LOCKED','Sau chốt chỉ được đổi cách nhận hàng khi chưa giao đủ.',status=409)
        before=snapshot(order)
        was_tech=order.fulfillment=='THO_GIAO'
        _apply_terms(order,body,partial=True)
        from .pending_liquidation import check_fulfillment
        check_fulfillment(session,order)
        from . import walk_in
        walk_in.check_terms(session,order)
        if was_tech and order.fulfillment!='THO_GIAO':
            _drop_technician(session,order)
        check_pickup_date(order)
        order.version+=1
        _record(session,user,order,'change_options',before)
    return order


def due_date_sql():
    # Ngày đầu giao hàng còn hiệu lực, theo giờ Việt Nam; trả ngay/đặt cọc là 0 ngày.
    day=cast(func.timezone('Asia/Ho_Chi_Minh',first_delivery()),Date)
    return day+case((SalesOrder.payment_term=='CONG_NO',SalesOrder.due_days),else_=0)


def counter_sale(session,user,order_id,body):
    check_writer(user)
    from . import sales_receipts
    with _transaction(session):
        order=_load(session,order_id,lock=True)
        _version(order,body.version)
        _status(order,('NHAP',))
        if order.fulfillment!='TAI_QUAY' or order.payment_term!='TRA_NGAY':
            raise BusinessError('BAD_COUNTER_SALE','Bán tại quầy chỉ dùng cho đơn tại quầy, trả ngay.',status=409)
        if body.amount!=order.total:
            raise BusinessError('BAD_AMOUNT','Bán tại quầy phải thu đúng tổng đơn; thu thiếu dùng luồng thường.')
        if body.delivery_lines is not None:
            quantities={p.order_line_no:p.qty for p in body.delivery_lines}
            if len(quantities)!=len(body.delivery_lines) or set(quantities)!={l.line_no for l in order.lines} or any(quantities[l.line_no]!=l.qty for l in order.lines):
                raise BusinessError('BAD_COUNTER_SALE','Bán tại quầy phải giao đủ các dòng; giao một phần dùng luồng thường.',status=409)
        before=snapshot(order)
        stamp=datetime.now(UTC)
        day=stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()
        # Chốt giữ tồn: khóa GH/PX trước để không đảo thứ tự của luồng xuất kho.
        lock_counter(session,'GH',day)
        if any(line.kind=='HANG' and session.get(Warehouse,line.warehouse_code).kind=='LOI' for line in order.lines):
            lock_counter(session,'XL',day)
        if any(line.kind=='HANG' for line in order.lines):
            lock_counter(session,'PX',day)
        confirm_in_tx(session,user,order.id,order.version,below_cost_reason=getattr(body,'below_cost_reason',''))
        deliver_in_tx(session,user,order.id,order.version,lines=body.delivery_lines,receiver_name=order.contact_name,_stamp=stamp)
        sales_receipts.report_in_tx(session,user,order.id,body.model_copy(update={'version':order.version}))
        _record(session,user,order,'counter_sale',before)
    return order


def deliver_now(session,user,order_id,body):
    """Chốt và giao luôn (TUẤN duyệt 29/12/2026): khách quen lấy hàng tại quầy, ghi nợ.

    Một giao dịch = chốt (kiểm hạn mức, giá vốn, giữ hàng) + giao đủ mọi dòng. Không lập báo thu:
    tiền vẫn là công nợ, chỉ Báo thu sau này mới giảm nợ.
    """
    check_writer(user)
    with _transaction(session):
        order=_load(session,order_id,lock=True)
        _version(order,body.version)
        _status(order,('NHAP',))
        if order.fulfillment!='TAI_QUAY' or order.payment_term!='CONG_NO':
            raise BusinessError('BAD_DELIVER_NOW','Chốt và giao luôn chỉ dùng cho đơn tại quầy, ghi công nợ.',status=409)
        if body.delivery_lines is not None:
            quantities={p.order_line_no:p.qty for p in body.delivery_lines}
            if len(quantities)!=len(body.delivery_lines) or set(quantities)!={l.line_no for l in order.lines} or any(quantities[l.line_no]!=l.qty for l in order.lines):
                raise BusinessError('BAD_DELIVER_NOW','Chốt và giao luôn phải giao đủ các dòng; giao một phần dùng luồng thường.',status=409)
        before=snapshot(order)
        stamp=datetime.now(UTC)
        day=stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()
        # Cùng thứ tự khóa với Bán tại quầy: GH, XL, PX trước khi chốt giữ tồn.
        lock_counter(session,'GH',day)
        if any(line.kind=='HANG' and session.get(Warehouse,line.warehouse_code).kind=='LOI' for line in order.lines):
            lock_counter(session,'XL',day)
        if any(line.kind=='HANG' for line in order.lines):
            lock_counter(session,'PX',day)
        confirm_in_tx(session,user,order.id,order.version,body.credit_override_reason,body.below_cost_reason)
        deliver_in_tx(session,user,order.id,order.version,lines=body.delivery_lines,receiver_name=order.contact_name,_stamp=stamp)
        _record(session,user,order,'deliver_now',before)
    return order


REORDER_PREFIX='Mua lại từ '


def reorder(session, user, order_id):
    """Mua lại (TUẤN duyệt 29/12/2026): đơn Nháp mới chép khách, giao nhận, thanh toán và dòng hàng từ đơn đã chốt/đã giao.

    Giữ giá lần trước của khách (màn đơn nháp cảnh báo nếu giá bán hiện tại khác). Bỏ dòng mã hàng đã ngừng dùng.
    Không chép ghi chú, báo giá, thợ giao hay phiếu dịch vụ. Đơn cũ giữ nguyên.
    """
    from .schemas import SalesOrderIn
    check_writer(user)
    with _transaction(session):
        old = _load(session, order_id)
        if old.status not in ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO'):
            raise BusinessError('BAD_STATUS', 'Chỉ mua lại từ đơn bán đã chốt hoặc đã giao.', status=409)
        from . import walk_in
        walk_in.forbid(session, old.customer_code, 'Mua lại')
        def usable(line):
            if line.kind != 'HANG':
                return True
            product, wh = session.get(Product, line.product_code), session.get(Warehouse, line.warehouse_code) if line.warehouse_code else None
            # Hàng thanh lý (kho lỗi) bán theo từng lô, không chép sang đơn mới.
            return product is not None and product.active and (wh is None or (wh.active and wh.kind == 'KHO'))
        kept = [line for line in old.lines if usable(line)]
        if not kept:
            raise BusinessError('EMPTY_REORDER', 'Các mã hàng của đơn cũ đã ngừng dùng nên không chép được dòng nào.', status=409)
        body = SalesOrderIn(customer_code=old.customer_code, contact_name=old.contact_name, delivery_address=old.delivery_address,
                            recipient_phone=old.recipient_phone,
                            delivery_site_id=old.delivery_site_id if old.delivery_site and old.delivery_site.active else None,
                            # Khách lấy sau cần ngày hẹn mới; đặt cọc cần số tiền mới: đơn chép về cách đơn giản nhất, sửa được trước khi chốt.
                            fulfillment='TAI_QUAY' if old.fulfillment == 'KHACH_LAY_SAU' else old.fulfillment,
                            payment_term='TRA_NGAY' if old.payment_term == 'DAT_COC' else old.payment_term, due_days=old.due_days,
                            price_includes_vat=old.price_includes_vat, discount_amount=old.discount_amount if len(kept) == len(old.lines) else 0,
                            **quotes.lead_values(old, ORDER_LEAD_FIELDS),
                            lines=[SalesOrderLineIn.model_validate(line, from_attributes=True).model_copy(update={'serials': []}) for line in kept])
        order = _new(session, user, body, action='copy')
        audit.record(session, user, 'sales_order.copy_from', 'sales_order', str(order.id), None, snapshot(order), REORDER_PREFIX + old.number)
    return order


def reorder_source(session, order):
    """Đơn nháp này chép từ đơn nào bằng Mua lại; None nếu không phải."""
    from .models import AuditLog
    reason = session.scalar(select(AuditLog.reason).where(AuditLog.action == 'sales_order.copy_from', AuditLog.entity == 'sales_order',
                            AuditLog.entity_id == str(order.id)).order_by(AuditLog.id.desc()).limit(1))
    if not reason or not reason.startswith(REORDER_PREFIX):
        return None
    return session.scalar(select(SalesOrder).where(SalesOrder.number == reason[len(REORDER_PREFIX):]))



def summaries(session, orders, today=None):
    """Một truy vấn cho nhãn tiền/hạn của cả danh sách; không cộng nợ bằng ORM."""
    ids=[o.id for o in orders]
    if not ids:return {}
    from . import sales_receipts
    receipts=sales_receipts.totals()
    has_returns=select(SalesReturn.id).where(SalesReturn.order_id==SalesOrder.id,SalesReturn.status=='DA_NHAN').exists()
    rows=session.execute(select(SalesOrder.id,func.coalesce(receipts.c.paid,0),func.coalesce(receipts.c.pending,0),func.coalesce(receipts.c.refunded,0),has_returns,due_date_sql()).outerjoin(
        receipts,receipts.c.parent_id==SalesOrder.id).where(SalesOrder.id.in_(ids))).all()
    state={}
    headers={o.id:o for o in orders}
    holders=sales_receipts.pending_holders(session,'order_id',ids)
    today=today or _today()
    for oid,paid,pending,refunded,has_return,due in rows:
        o=headers[oid]
        remaining=max(0,(o.receivable or 0)-int(paid))
        advance=max(0,int(paid)-(o.receivable or 0))
        # Khách còn phải trả = còn nợ trên sổ trừ phần NV đã báo thu chờ xác nhận; chỉ để hiển thị.
        unpaid=max(0,remaining-int(pending))
        overdue=max(0,(today-due).days) if due and remaining else 0
        state[oid]=dict(has_returns=has_return,paid=int(paid),pending=int(pending),refunded=int(refunded),remaining=remaining,advance=advance,due_date=due,
            overdue_days=overdue,unpaid=unpaid,late_days=overdue if unpaid else 0,
            holders=sales_receipts.holder_text(holders.get(oid)),
            delivery_label='Đã giao đủ' if o.status=='DA_GIAO' else 'Giao một phần' if o.status=='GIAO_MOT_PHAN' else 'Chưa giao',
            money_label=_money_label(o.status,o.receivable or 0,int(paid),int(pending),remaining,advance))
    return state


def _money_label(status, receivable, paid, pending, remaining, advance):
    """Nhãn tiền trên danh sách; chỉ đổi chữ, không đổi cách tính nợ (nợ = đã giao − đã thu)."""
    if status=='NHAP':return 'Chưa phát sinh'
    if remaining and pending>=remaining:return 'Đã thu · chờ KT xác nhận'
    if remaining:return 'Khách còn nợ' if pending else 'Còn nợ'
    if advance:return 'Khách ứng trước'
    if pending:return f'Chờ xác nhận thu {pending:,}'.replace(',','.')
    if not receivable and not paid:
        # Chưa giao gì thì chưa phát sinh tiền phải thu, không được ghi là "đã thu đủ".
        return 'Đã hủy · không phát sinh' if status=='DA_HUY' else 'Chưa giao · chưa thu'
    return 'Đã thu đủ' if status=='DA_GIAO' else 'Đã thu đủ phần đã giao'


def save_and_confirm(session,user,body,order_id=None,credit_override_reason='',below_cost_reason=''):
    check_writer(user)
    with _transaction(session):
        order = update_in_tx(session,user,order_id,body) if order_id is not None else _new(session,user,body)
        return confirm_in_tx(session,user,order.id,order.version,credit_override_reason,below_cost_reason)


def _credit_commitments(customer_codes, exclude_order_id=None):
    """Unshipped credit orders, net of confirmed advances, grouped in SQL.

    Use original delivery amounts (including VAT) so partial-delivery rounding
    and returns do not charge the delivered portion twice. A closed line keeps
    only the rounded value of its still deliverable quantity, as effective_total.
    """
    from . import sales_receipts
    delivered=(select(SalesDeliveryLine.order_id,SalesDeliveryLine.order_line_no,
        func.sum(SalesDeliveryLine.qty).label('qty'),
        func.sum(SalesDeliveryLine.amount+SalesDeliveryLine.vat_amount).label('total'))
        .join(SalesDelivery,SalesDelivery.id==SalesDeliveryLine.delivery_id)
        .where(SalesDelivery.status=='DA_GIAO')
        .group_by(SalesDeliveryLine.order_id,SalesDeliveryLine.order_line_no).subquery())
    line=SalesOrderLine
    qty=func.greatest(0,line.qty-line.closed_qty-func.coalesce(delivered.c.qty,0))
    amount=func.round(qty*line.unit_price)
    adjusted=or_(SalesOrder.price_includes_vat.is_(True),SalesOrder.discount_amount>0)
    net_left=line.amount+line.vat_amount-func.coalesce(delivered.c.total,0)
    proportional=func.round(line.amount*qty/line.qty)+func.round(line.vat_amount*qty/line.qty)
    closed_value=case((adjusted,func.least(net_left,proportional)),else_=amount+func.round(amount*line.vat_rate/100))
    unshipped=case((line.closed_qty>0,closed_value),
                  else_=line.amount+line.vat_amount-func.coalesce(delivered.c.total,0))
    orders=(select(SalesOrder.id,SalesOrder.customer_code,SalesOrder.receivable,
        func.sum(func.greatest(0,unshipped)).label('unshipped'))
        .join(line,line.order_id==SalesOrder.id)
        .outerjoin(delivered,(delivered.c.order_id==line.order_id)&(delivered.c.order_line_no==line.line_no))
        .where(SalesOrder.customer_code.in_(customer_codes),SalesOrder.payment_term=='CONG_NO',
               SalesOrder.status.in_(('DA_CHOT','GIAO_MOT_PHAN')))
        .group_by(SalesOrder.id))
    if exclude_order_id is not None:
        orders=orders.where(SalesOrder.id!=exclude_order_id)
    orders=orders.subquery()
    receipts=sales_receipts.totals()
    advance=func.greatest(0,func.coalesce(receipts.c.paid,0)-func.coalesce(orders.c.receivable,0))
    return (select(orders.c.customer_code,func.sum(func.greatest(0,orders.c.unshipped-advance)).label('committed'))
        .outerjoin(receipts,receipts.c.parent_id==orders.c.id).group_by(orders.c.customer_code))


def credit_exposure(session,customer_codes,*,exclude_order_id=None):
    """Shared, batched read for the credit check and customer cards."""
    from . import finance_reports
    debts=finance_reports._debts()
    actual=(select(debts.c.customer_code,func.sum(debts.c.remaining).label('actual_debt'),literal(0).label('committed'))
        .where(debts.c.customer_code.in_(customer_codes)).group_by(debts.c.customer_code))
    committed=_credit_commitments(customer_codes,exclude_order_id).subquery()
    rows=union_all(actual,select(committed.c.customer_code,literal(0),committed.c.committed)).subquery()
    # One statement/snapshot: a concurrent delivery moves exposure from the
    # commitment to actual debt without falling between two separate reads.
    found={code:dict(actual_debt=int(debt),committed=int(commitment)) for code,debt,commitment in
        session.execute(select(rows.c.customer_code,func.sum(rows.c.actual_debt),func.sum(rows.c.committed))
            .group_by(rows.c.customer_code))}
    return {code:found.get(code,dict(actual_debt=0,committed=0)) for code in customer_codes}


def credit_state(session,customer,total,*,exclude_order_id=None):
    state=credit_exposure(session,[customer.code],exclude_order_id=exclude_order_id)[customer.code]
    remaining=state['actual_debt']+state['committed']
    return dict(**state,remaining=remaining,allowed=customer.allow_debt and remaining+total<=customer.credit_limit)
