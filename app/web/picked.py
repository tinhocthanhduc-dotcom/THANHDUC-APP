"""Read-only display data for the three entry forms."""
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from sqlalchemy import select
from ..models import Customer, SalesOrder, SalesOrderLine
from ..security import has_role


def customer_cards(session, user, customers):
    customers = [c for c in customers if c]
    exposure = {}
    permitted = has_role(user, 'finance')
    if customers and permitted:
        from ..sales_orders import credit_exposure
        exposure = credit_exposure(session, [c.code for c in customers])
    from ..sales_orders import returning_codes
    old = returning_codes(session, [c.code for c in customers])
    return {c.code: dict(code=c.code, name=c.name, address=c.address, returning=c.code in old, walk_in=bool(c.is_walk_in),
        phone=' · '.join(p.phone for p in c.phones),
        contact=c.contacts[0].name if c.contacts else '',
        debt=exposure.get(c.code, {}).get('actual_debt', 0),
        committed=exposure.get(c.code, {}).get('committed', 0),
        limit=c.credit_limit, can_debt=permitted,
        # Hạn nợ theo khách (TUẤN 11/11/2026): màn đơn bán tự chọn Công nợ N ngày khi chọn khách được nợ.
        term='CONG_NO' if c.allow_debt else 'TRA_NGAY', due_days=c.due_days) for c in customers}


def wholesale_prices(session, customer_code, products):
    """Giá sỉ một mức (TUẤN duyệt 29/12/2026). Trả về (khách có phải khách sỉ, {mã: giá sỉ chưa VAT}); mã chưa có giá sỉ không nằm trong dict."""
    customer = session.get(Customer, customer_code) if customer_code else None
    if customer is None or not customer.is_wholesale:
        return False, {}
    return True, {p.code: int(p.wholesale_price) for p in products if p is not None and int(p.wholesale_price or 0) > 0}


def last_prices(session, customer_code, products):
    codes = [p.code for p in products]
    if not customer_code or not codes:
        return {}
    # DISTINCT ON returns one row per visible product, ordered by actual confirmation.
    rows = session.execute(select(SalesOrderLine.product_code, SalesOrderLine.unit_price, SalesOrder.confirmed_at,
                                  SalesOrder.price_includes_vat, SalesOrderLine.vat_rate, SalesOrderLine.qty)
        .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
        .where(SalesOrder.customer_code == customer_code, SalesOrder.confirmed_at.is_not(None),
               SalesOrder.status.in_(['DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO']), SalesOrderLine.product_code.in_(codes))
        .distinct(SalesOrderLine.product_code)
        .order_by(SalesOrderLine.product_code, SalesOrder.confirmed_at.desc(), SalesOrder.id.desc(), SalesOrderLine.line_no.desc()))
    # Giá lần trước luôn trả về giá CHƯA VAT; đơn cũ nhập giá gồm VAT thì tách VAT ra.
    # Màn hình tự cộng lại VAT nếu chứng từ đang chọn "Đã gồm VAT".
    # qty: số lượng lần mua gần nhất, để bảng soát trước khi chốt nhắc khi số lượng lệch nhiều.
    return {code: dict(price=_ex_vat(price, rate) if inclusive else price, qty=int(qty),
                       date=stamp.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%d/%m'))
            for code, price, stamp, inclusive, rate, qty in rows}


def _ex_vat(price, rate):
    return int((Decimal(price) * 100 / (100 + rate)).quantize(Decimal(1), ROUND_HALF_UP))


def line_errors(lines, error='', code='', stock_values=None):
    """Presentation only; POST validation remains owned by the existing core."""
    import re
    from decimal import Decimal, InvalidOperation
    result = set()
    targeted = re.search(r'[Dd]òng(?: tự do)?\s+(\d+)', error or '')
    for index, line in enumerate(lines):
        goods = line.get('kind') == 'HANG'
        invalid = not (line.get('description', '').strip() or line.get('product_code'))
        invalid |= goods and (not line.get('product_code') or not line.get('warehouse_code'))
        try:
            invalid |= Decimal(str(line.get('qty', '')).replace(',', '.')) <= 0
        except InvalidOperation:
            invalid = True
        price = str(line.get('unit_price') or '').strip()
        invalid |= bool(price and not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)', price))
        invalid |= bool(targeted and int(targeted[1]) == index + 1)
        if code == 'BAD_PRODUCT' and line.get('product_code') and line['product_code'] in (error or ''): invalid = True
        if stock_values and goods:
            stock = stock_values.get((line.get('warehouse_code'), line.get('product_code')))
            if stock:
                try: invalid |= Decimal(str(line['qty']).replace(',', '.')) > stock['available']
                except InvalidOperation: pass
        if invalid: result.add(index)
    return result
