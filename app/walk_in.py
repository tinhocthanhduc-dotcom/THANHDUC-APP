"""Khách lẻ chung (TUẤN duyệt 29/12/2026, mẫu Đợt 3 nâng cấp Bán hàng).

Một bản ghi khách của hệ thống (`customers.is_walk_in`) cho khách vãng lai không lấy tên, để bán tại quầy
không phải tạo mã khách. Quy tắc:
- Chỉ đơn bán Tại quầy + Trả ngay; không báo giá, không phiếu dịch vụ, không ghi nợ, không giao sau.
- Tên / SĐT khách ghi tùy chọn ở ô người nhận của đơn; đơn có hàng theo dõi serial bắt buộc có SĐT để tra bảo hành.
- "Lưu thành khách hàng": chuyển một đơn khách lẻ (cùng phiếu xuất, phiếu thu, thiết bị đã bán) sang khách thật.
Không đụng tiền, tồn kho: chỉ đổi mã khách trên chứng từ, có ghi nhật ký.
"""
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import CashDoc, Customer, Equipment, Product, SalesDelivery, SalesDeliveryLine, SalesDeliverySerial, SalesOrder, SalesReceipt, StockDoc

NAME = 'Khách lẻ'
_LOCK_KEY = 836146


def code(session: Session) -> str | None:
    return session.scalar(select(Customer.code).where(Customer.is_walk_in.is_(True)))


def is_walk_in(session: Session, customer_code) -> bool:
    return bool(customer_code) and customer_code == code(session)


def ensure(session: Session, user) -> Customer:
    """Lấy khách lẻ chung; chưa có thì tạo (trong transaction của nơi gọi, có nhật ký)."""
    from . import customers
    session.execute(text('select pg_advisory_xact_lock(:key)'), dict(key=_LOCK_KEY))
    row = session.scalar(select(Customer).where(Customer.is_walk_in.is_(True)))
    if row is None:
        row = Customer(code=customers._next_code(session), kind='CA_NHAN', name=NAME, tax_code='', email='', address='',
                       note='Khách vãng lai mua tại quầy, không lấy tên. Bản ghi của hệ thống, không sửa.', allow_debt=False,
                       credit_limit=0, status='DANG_DUNG', old_codes=[], is_walk_in=True, created_by=user.id)
        row.search_text = customers._search_text(row)
        session.add(row)
        session.flush()
        audit.record(session, user, 'customer.create', 'customer', row.code, None, customers.snapshot(row), 'Khách lẻ chung của hệ thống')
    return row


def forbid(session: Session, customer_code, what: str):
    """Chặn dùng Khách lẻ cho chứng từ khác đơn bán tại quầy."""
    if is_walk_in(session, customer_code):
        raise BusinessError('WALK_IN_ONLY_COUNTER', f'Khách lẻ chỉ dùng cho đơn bán tại quầy, trả ngay; {what} cần chọn khách có tên.', status=409)


def check_terms(session: Session, order):
    """Đơn (hoặc body tạo đơn) của Khách lẻ: chỉ Tại quầy + Trả ngay, không gắn báo giá / phiếu dịch vụ."""
    if not is_walk_in(session, order.customer_code):
        return
    if order.fulfillment != 'TAI_QUAY' or order.payment_term != 'TRA_NGAY':
        raise BusinessError('WALK_IN_ONLY_COUNTER', 'Khách lẻ chỉ bán Tại quầy và Trả ngay. Khách mua nợ hoặc cần giao thì tạo khách có tên.', status=409)
    if getattr(order, 'quote_id', None) or getattr(order, 'service_ticket_id', None):
        raise BusinessError('WALK_IN_ONLY_COUNTER', 'Khách lẻ không dùng cho đơn từ báo giá hoặc kèm phiếu dịch vụ.', status=409)


def check_confirm(session: Session, order):
    """Hàng theo dõi serial bán cho Khách lẻ phải có SĐT để tra bảo hành."""
    if not is_walk_in(session, order.customer_code):
        return
    check_terms(session, order)
    codes = {l.product_code for l in order.lines if l.kind == 'HANG'}
    tracked = codes and session.scalar(select(Product.code).where(Product.code.in_(codes), Product.track_serial.is_(True)).limit(1))
    if tracked and len(''.join(ch for ch in (order.recipient_phone or '') if ch.isdigit())) < 9:
        raise BusinessError('WALK_IN_PHONE', 'Đơn Khách lẻ có máy theo dõi serial: ghi số điện thoại khách để tra bảo hành.',
                            {'field': 'recipient_phone'})


def assign(session: Session, user, order_id: int, version: int, customer_code: str) -> SalesOrder:
    """Lưu thành khách hàng: chuyển đơn Khách lẻ sang khách thật `customer_code` (đã có sẵn hoặc vừa tạo).

    Đổi mã khách trên đơn, phiếu xuất kho của các lần giao, phiếu thu của báo thu đã xác nhận và thiết bị đã bán
    theo serial. Tiền, tồn kho, số chứng từ giữ nguyên.
    """
    from . import quotes, sales_orders
    sales_orders.check_writer(user)
    with sales_orders._transaction(session):
        order = sales_orders._load(session, order_id, lock=True)
        sales_orders._version(order, version)
        old = order.customer_code
        if not is_walk_in(session, old):
            raise BusinessError('NOT_WALK_IN', 'Chỉ đơn của Khách lẻ mới lưu thành khách hàng được.', status=409)
        target = quotes._customer(session, (customer_code or '').strip())
        if target.is_walk_in:
            raise BusinessError('BAD_CUSTOMER', 'Chọn một khách có tên.')
        before = sales_orders.snapshot(order)
        order.customer_code = target.code
        order.version += 1
        delivery_ids = select(SalesDelivery.id).where(SalesDelivery.order_id == order.id)
        doc_ids = select(SalesDeliveryLine.stock_doc_id).where(SalesDeliveryLine.delivery_id.in_(delivery_ids),
                                                               SalesDeliveryLine.stock_doc_id.is_not(None))
        session.execute(update(StockDoc).where(StockDoc.id.in_(doc_ids), StockDoc.customer_code == old)
                        .values(customer_code=target.code).execution_options(synchronize_session=False))
        cash_ids = select(SalesReceipt.cash_doc_id).where(SalesReceipt.order_id == order.id, SalesReceipt.cash_doc_id.is_not(None))
        session.execute(update(CashDoc).where(CashDoc.id.in_(cash_ids), CashDoc.customer_code == old)
                        .values(customer_code=target.code).execution_options(synchronize_session=False))
        serials = select(SalesDeliverySerial.serial).where(SalesDeliverySerial.delivery_id.in_(delivery_ids))
        session.execute(update(Equipment).where(Equipment.serial.in_(serials), Equipment.customer_code == old)
                        .values(customer_code=target.code, site_id=None).execution_options(synchronize_session=False))
        sales_orders._record(session, user, order, 'walk_in_assign', before, f'Lưu thành khách hàng {target.code}')
    return order
