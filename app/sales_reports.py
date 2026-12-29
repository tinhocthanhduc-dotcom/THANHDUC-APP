"""B5: báo cáo chỉ đọc, tổng hợp tại PostgreSQL và phân quyền trong từng truy vấn."""
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Numeric, case, cast, exists, func, literal, select, true, union_all
from sqlalchemy.orm import Session

from . import sales_receipts, sales_orders
from .errors import BusinessError
from .models import (Customer, Product, Quote, SalesOrder, SalesOrderLine, SalesReceipt, User, SalesDelivery, SalesDeliveryLine,
                     SalesReturn, SalesReturnLine)
from .security import can_see_cost, has_role

TZ = ZoneInfo('Asia/Ho_Chi_Minh')
BUCKETS = {'0_7':'Chưa quá hạn / quá 1–7 ngày', '8_30':'Quá hạn 8–30 ngày', '31_60':'Quá hạn 31–60 ngày', 'over_60':'Quá hạn trên 60 ngày'}


def _today():
    return datetime.now(TZ).date()


def check_reader(user):
    if not has_role(user, 'sales', 'finance'):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh, kế toán hoặc giám đốc được xem báo cáo bán hàng.', status=403)


def _scope(user, column):
    check_reader(user)
    return true() if has_role(user, 'finance') else column == user.id


def date_range(start: date | None=None, end: date | None=None):
    today = _today()
    start = start or today.replace(day=1)
    end = end or today.replace(day=monthrange(today.year,today.month)[1])
    if start > end:
        raise BusinessError('BAD_DATE_RANGE', 'Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.')
    return start,end


def _window(column, start, end):
    conditions = [column >= datetime.combine(start,time.min,TZ)]
    if end < date.max:
        conditions.append(column < datetime.combine(end+timedelta(days=1),time.min,TZ))
    return conditions


def _rows(session, statement):
    # Kể cả caller đang có đối tượng dirty, báo cáo cũng không tự flush ghi dữ liệu.
    with session.no_autoflush:
        return [dict(row) for row in session.execute(statement).mappings()]


def _money_rows(rows):
    for row in rows:
        for key in ('orders','subtotal','vat_total','total','receivable','paid','pending','remaining','cost'):
            if key in row:
                row[key] = int(row[key])
    return rows


def _events(user,start,end):
    # Người bán trên đơn (TUẤN duyệt 29/12/2026): đơn lập hộ tính cho người bán; cột vẫn tên created_by để các bảng cũ dùng lại.
    seller=func.coalesce(SalesOrder.seller_id,SalesOrder.created_by)
    sources=[]
    for kind,model,stamp,status,sign in (('GH',SalesDelivery,SalesDelivery.delivered_at,'DA_GIAO',1),('TH',SalesReturn,SalesReturn.returned_at,'DA_NHAN',-1)):
        sources.append(select(literal(kind).label('kind'),model.id.label('doc_id'),model.order_id,seller.label('created_by'),SalesOrder.customer_code,
            cast(func.timezone('Asia/Ho_Chi_Minh',stamp),Date).label('day'),
            (sign*model.subtotal).label('subtotal'),(sign*model.vat_total).label('vat_total'),(sign*model.total).label('total')).join(
                SalesOrder,SalesOrder.id==model.order_id).where(model.status==status,_scope(user,seller),*_window(stamp,start,end)))
    return union_all(*sources).subquery()


def _money(events):
    return (func.count(func.distinct(events.c.order_id)).label('orders'),
        *[func.coalesce(func.sum(events.c[k]),0).label(k) for k in ('subtotal','vat_total','total')])


def _doc_costs(start,end):
    """Giá vốn từng lần giao/trả (sổ kho) + chi phí phát sinh gắn đơn; cùng nguồn với Báo cáo mua hàng › Lãi gộp."""
    from .purchase_reports import _margin_sources
    _,costs=_margin_sources(start,end)
    return costs


def _with_cost(session,user,start,end,events,keys,labels,order_by,limit=None):
    """Tổng doanh thu theo khóa, kèm giá vốn khi người xem được thấy giá vốn (TUẤN 29/12/2026)."""
    if not can_see_cost(user):
        stmt=select(*labels,*_money(events)).group_by(*keys).order_by(*order_by)
        rows=_money_rows(_rows(session,stmt.limit(limit) if limit else stmt))
        for r in rows:
            r.update(cost=None,profit=None,rate=None)
        return rows
    costs=_doc_costs(start,end)
    doc_cost=select(costs.c.kind,costs.c.id,func.sum(costs.c.cost).label('cost')).group_by(costs.c.kind,costs.c.id).subquery()
    stmt=(select(*labels,*_money(events),func.coalesce(func.sum(doc_cost.c.cost),0).label('cost'))
        .select_from(events).outerjoin(doc_cost,(doc_cost.c.kind==events.c.kind)&(doc_cost.c.id==events.c.doc_id))
        .group_by(*keys).order_by(*order_by))
    rows=_money_rows(_rows(session,stmt.limit(limit) if limit else stmt))
    for r in rows:
        _margin(r)
    return rows


def _margin(row,revenue='subtotal'):
    row['profit']=row[revenue]-row['cost']
    row['rate']=round(row['profit']*100/row[revenue],1) if row[revenue] else None
    return row


def daily(session: Session,user,start: date | None=None,end: date | None=None):
    start,end=date_range(start,end);events=_events(user,start,end)
    return _with_cost(session,user,start,end,events,(events.c.day,),(events.c.day,),(events.c.day,))


def totals(session: Session,user,start: date | None=None,end: date | None=None):
    start,end=date_range(start,end);events=_events(user,start,end)
    return _with_cost(session,user,start,end,events,(),(),())[0]


def by_employee(session: Session,user,start: date | None=None,end: date | None=None):
    start,end=date_range(start,end);events=_events(user,start,end)
    named=select(events,User.full_name.label('name')).join(User,User.id==events.c.created_by).subquery()
    return _with_cost(session,user,start,end,named,(named.c.created_by,named.c.name),(named.c.created_by.label('user_id'),named.c.name),
        (func.sum(named.c.total).desc(),named.c.created_by))


def by_customer(session: Session,user,start: date | None=None,end: date | None=None):
    start,end=date_range(start,end);events=_events(user,start,end)
    named=select(events,Customer.name.label('name')).join(Customer,Customer.code==events.c.customer_code).subquery()
    return _with_cost(session,user,start,end,named,(named.c.customer_code,named.c.name),(named.c.customer_code,named.c.name),
        (func.sum(named.c.total).desc(),named.c.customer_code),limit=20)


def by_source(session: Session,user,start: date | None=None,end: date | None=None):
    """Doanh thu theo nguồn khách của đơn (TUẤN duyệt 29/12/2026). Đơn Khách lẻ chưa chọn nguồn gom riêng một dòng."""
    from .web.lead import LABELS
    start,end=date_range(start,end);events=_events(user,start,end)
    source=case((SalesOrder.lead_source.is_not(None),SalesOrder.lead_source),(Customer.is_walk_in.is_(True),literal('_KHACH_LE')),else_=literal(''))
    named=(select(events,source.label('source')).join(SalesOrder,SalesOrder.id==events.c.order_id)
           .join(Customer,Customer.code==SalesOrder.customer_code).subquery())
    rows=_with_cost(session,user,start,end,named,(named.c.source,),(named.c.source,),(func.sum(named.c.total).desc(),named.c.source))
    for r in rows:
        r['name']={'':'Chưa rõ','_KHACH_LE':'Khách lẻ, chưa rõ'}.get(r['source']) or LABELS.get(r['source'],r['source'])
    return rows


OTHER_LINES = 'Dòng ngoài danh mục (phí, công…)'


def by_product(session: Session,user,start: date | None=None,end: date | None=None):
    """Doanh thu, số lượng, giá vốn, lãi gộp và % bù đắp chi phí theo mã hàng (TUẤN 29/12/2026).
    Doanh thu trước VAT = dòng giao trừ dòng trả; giá vốn = sổ kho của PX giao/PN trả. Chi phí phát sinh gắn đơn
    không theo mã nên trả riêng (expenses). Người không được thấy giá vốn chỉ nhận SL + doanh thu."""
    start,end=date_range(start,end);events=_events(user,start,end)
    docs=select(events.c.kind,events.c.doc_id).subquery()
    sold=(select(SalesOrderLine.product_code.label('code'),SalesDeliveryLine.qty.label('qty'),SalesDeliveryLine.amount.label('revenue'),
                 literal(0).label('cost'))
        .select_from(SalesDeliveryLine).join(SalesOrderLine,(SalesOrderLine.order_id==SalesDeliveryLine.order_id)&
            (SalesOrderLine.line_no==SalesDeliveryLine.order_line_no))
        .join(docs,(docs.c.kind=='GH')&(docs.c.doc_id==SalesDeliveryLine.delivery_id)))
    returned=(select(SalesOrderLine.product_code,-SalesReturnLine.qty,-SalesReturnLine.amount,literal(0))
        .select_from(SalesReturnLine).join(SalesOrderLine,(SalesOrderLine.order_id==SalesReturnLine.order_id)&
            (SalesOrderLine.line_no==SalesReturnLine.order_line_no))
        .join(docs,(docs.c.kind=='TH')&(docs.c.doc_id==SalesReturnLine.return_id)))
    sources=[sold,returned]
    expenses=None
    if can_see_cost(user):
        costs=_doc_costs(start,end)
        sources.append(select(costs.c.product_code,literal(0),literal(0),costs.c.cost).join(
            docs,(docs.c.kind==costs.c.kind)&(docs.c.doc_id==costs.c.id)).where(costs.c.product_code.is_not(None)))
        expenses=int(_rows(session,select(func.coalesce(func.sum(costs.c.cost),0).label('v')).select_from(costs).join(
            docs,(docs.c.kind==costs.c.kind)&(docs.c.doc_id==costs.c.id)).where(costs.c.product_code.is_(None)))[0]['v'])
    lines=union_all(*sources).subquery()
    stmt=(select(lines.c.code,Product.name,Product.group_name,func.sum(lines.c.qty).label('qty'),
                 func.sum(lines.c.revenue).label('revenue'),func.sum(lines.c.cost).label('cost'))
        .select_from(lines).outerjoin(Product,Product.code==lines.c.code)
        .group_by(lines.c.code,Product.name,Product.group_name))
    rows=[]
    for r in _rows(session,stmt):
        qty=r['qty'] or Decimal(0)
        row=dict(code=r['code'],name=r['name'] if r['code'] else OTHER_LINES,group=(r['group_name'] or 'Chưa xếp nhóm') if r['code'] else OTHER_LINES,
                 qty=int(qty) if qty==int(qty) else qty,revenue=int(r['revenue'] or 0),cost=None,profit=None,rate=None,zero_cost=False)
        if expenses is not None:
            row['cost']=int(r['cost'] or 0)
            _margin(row,'revenue')
            row['zero_cost']=bool(r['code'] and qty>0 and row['cost']==0 and row['revenue']>0)
        if row['revenue'] or row['cost'] or qty:
            rows.append(row)
    return dict(rows=rows,expenses=expenses)


def product_summary(data):
    """Tổng, số mã bán lỗ / giá vốn 0 và tỷ trọng góp vào tổng lãi; tính trên mọi dòng (không phân trang)."""
    rows=data['rows'];show=data['expenses'] is not None
    total=dict(qty=sum(r['qty'] for r in rows if r['code']),revenue=sum(r['revenue'] for r in rows),cost=None,profit=None,rate=None)
    if show:
        total['cost']=sum(r['cost'] for r in rows)+data['expenses']
        _margin(total,'revenue')
        for r in rows:
            r['share']=round(r['profit']*100/total['profit'],1) if total['profit'] else None
    loss=[r for r in rows if show and r['code'] and r['profit']<0]
    zero=[r for r in rows if r['zero_cost']]
    return dict(total=total,loss=len(loss),loss_amount=sum(r['profit'] for r in loss),zero=len(zero))


def by_product_group(rows):
    groups={}
    for r in rows:
        g=groups.setdefault(r['group'],dict(code=None,name=r['group'],group=r['group'],qty=0,revenue=0,cost=None if r['cost'] is None else 0,
                                            products=0,zero_cost=False,share=None))
        g['qty']+=r['qty'] if r['code'] else 0;g['revenue']+=r['revenue'];g['products']+=1 if r['code'] else 0
        g['zero_cost']=g['zero_cost'] or r['zero_cost']
        if g['cost'] is not None:
            g['cost']+=r['cost']
            g['share']=(g['share'] or 0)+(r.get('share') or 0)
    out=list(groups.values())
    for g in out:
        if g['cost'] is not None:
            _margin(g,'revenue');g['share']=round(g['share'],1)
        else:
            g.update(profit=None,rate=None)
    return out


def previous_range(start: date,end: date):
    """Kỳ liền trước cùng độ dài; trọn tháng thì so với trọn tháng trước."""
    if start.day==1 and end==start.replace(day=monthrange(start.year,start.month)[1]):
        last=start-timedelta(days=1)
        return last.replace(day=1),last
    days=(end-start).days+1
    return start-timedelta(days=days),start-timedelta(days=1)


def _debts(user,as_of):
    # Cùng định nghĩa đã thu/chờ của B4, tổng hợp GROUP BY trước khi nối đơn để không nhân dòng.
    receipts=sales_receipts.totals()
    paid = func.coalesce(receipts.c.paid,0)
    pending = func.coalesce(receipts.c.pending,0)
    days = func.greatest(0,literal(as_of,type_=Date)-sales_orders.due_date_sql())
    bucket = case((days<=7,'0_7'),(days<=30,'8_30'),(days<=60,'31_60'),else_='over_60')
    return (select(SalesOrder.id.label('id'),SalesOrder.number.label('number'),SalesOrder.customer_code.label('customer_code'),
                   SalesOrder.created_by.label('created_by'),sales_orders.first_delivery().label('confirmed_at'),sales_orders.due_date_sql().label('due_date'),days.label('days'),
                   SalesOrder.receivable.label('receivable'),paid.label('paid'),pending.label('pending'),
                   (SalesOrder.receivable-paid).label('remaining'),bucket.label('bucket'))
            .outerjoin(receipts,receipts.c.parent_id==SalesOrder.id)
            .where(SalesOrder.status.in_(('DA_CHOT','GIAO_MOT_PHAN','DA_GIAO')),SalesOrder.receivable>paid,_scope(user,SalesOrder.created_by)).subquery())


def aging(session: Session,user,as_of: date | None=None):
    debts = _debts(user,as_of or _today())
    rows = _money_rows(_rows(session,select(debts.c.bucket,func.count().label('orders'),
        func.sum(debts.c.remaining).label('remaining'),func.sum(debts.c.pending).label('pending')).group_by(debts.c.bucket)))
    grouped = {row['bucket']:row for row in rows}
    # Chỉ thêm nhóm rỗng để hiển thị đủ bốn ô; không cộng số liệu trong Python.
    return [dict(label=label,**grouped.get(key,dict(bucket=key,orders=0,remaining=0,pending=0))) for key,label in BUCKETS.items()]


def aging_orders(session: Session,user,bucket: str,as_of: date | None=None):
    check_reader(user)
    if bucket not in BUCKETS:
        raise BusinessError('BAD_BUCKET','Nhóm tuổi nợ không hợp lệ.')
    debts = _debts(user,as_of or _today())
    stmt = (select(debts,Customer.name.label('customer_name'),User.full_name.label('employee_name'))
            .join(Customer,Customer.code==debts.c.customer_code).join(User,User.id==debts.c.created_by)
            .where(debts.c.bucket==bucket).order_by(debts.c.confirmed_at,debts.c.id))
    return _money_rows(_rows(session,stmt))


def quote_reject_reasons(session: Session,user,start: date | None=None,end: date | None=None):
    """Vì sao khách từ chối báo giá (TUẤN duyệt 29/12/2026): gom theo lý do đã bấm; phần ghi thêm sau dấu · không tách nhóm."""
    start,end = date_range(start,end)
    reason = func.coalesce(func.nullif(func.btrim(func.split_part(Quote.cancel_reason,' · ',1)),''),'Chưa ghi lý do')
    stmt = (select(reason.label('reason'),func.count(Quote.id).label('quotes'),func.coalesce(func.sum(Quote.total),0).label('total'))
        .where(*_window(Quote.created_at,start,end),Quote.status=='TU_CHOI',_scope(user,Quote.created_by))
        .group_by(reason).order_by(func.count(Quote.id).desc(),reason))
    return [dict(reason=r['reason'],quotes=int(r['quotes']),total=int(r['total'])) for r in _rows(session,stmt)]


def quote_conversion(session: Session,user,start: date | None=None,end: date | None=None):
    start,end = date_range(start,end)
    active_order = exists(select(SalesOrder.id).where(SalesOrder.quote_id==Quote.id,SalesOrder.status!='DA_HUY',
                                                      _scope(user,SalesOrder.created_by)))
    count = func.count(Quote.id)
    converted = func.count(Quote.id).filter(active_order)
    rate = func.coalesce(func.round(cast(converted,Numeric)*100/func.nullif(count,0),2),Decimal('0.00'))
    stmt = select(count.label('quotes'),converted.label('converted'),rate.label('rate')).where(
        *_window(Quote.created_at,start,end),Quote.replaced_by_id.is_(None),_scope(user,Quote.created_by))
    return _rows(session,stmt)[0]
