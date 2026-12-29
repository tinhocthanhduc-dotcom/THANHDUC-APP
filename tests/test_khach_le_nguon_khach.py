"""Đợt 3 nâng cấp Bán hàng (TUẤN duyệt 29/12/2026): Khách lẻ chung, Lưu thành khách hàng, nguồn khách tự điền."""
from datetime import date

import pytest
from sqlalchemy import select, text

from app import customers, customer_cleanup, quotes, sales_orders as svc, sales_receipts, sales_reports, walk_in
from app.errors import BusinessError
from app.models import AuditLog, CashDoc, Customer, Product, SalesOrder, SalesReceipt, StockBalance, StockDoc
from app.schemas import CustomerCreate, CustomerPatch, QuoteIn, SalesOrderIn, SalesOrderOptions, ServiceTicketIn
from test_counter_sales import counter, credit, draft
from test_stock_reservations import people, purchase_people, stock, fail
from test_web import b3_form, service_login

@pytest.fixture(autouse=True)
def _ktd_seq(db,people):
    # Khách mẫu của test chèn thẳng mã KTD-000001, không qua bộ đếm: đẩy bộ đếm lên để mã mới không trùng.
    db.execute(text("select setval('ktd_seq', 100)"));db.commit()


LINE=dict(kind='HANG',product_code='TD-0001',warehouse_code='K58',qty=1,unit_price=500000,vat_rate=0)


def lone(db,p,**kw):
    code=walk_in.ensure(db,p['sales']).code;db.commit()
    return svc.create(db,p['sales'],SalesOrderIn(customer_code=code,lines=[LINE],**kw))


def test_one_walk_in_customer_created_once_with_audit_and_hidden_from_search(db,people):
    p=people
    a=walk_in.ensure(db,p['sales']);db.commit()
    b=walk_in.ensure(db,p['finance']);db.commit()
    assert a.code==b.code and a.is_walk_in and a.name=='Khách lẻ' and a.allow_debt is False
    assert db.query(Customer).filter(Customer.is_walk_in.is_(True)).count()==1
    log=db.scalar(select(AuditLog).where(AuditLog.action=='customer.create',AuditLog.entity_id==a.code))
    assert log.after['is_walk_in'] is True
    assert a.code not in [c.code for c in customers.search(db,'khach le')] and a.code not in [c.code for c in customers.search(db,'')]
    # Bản ghi hệ thống: không sửa, không gộp.
    with pytest.raises(BusinessError) as e:
        customers.update(db,p['director'],a.code,CustomerPatch(version=a.version,name='Khác',phones=['0900000009']))
    assert e.value.code=='WALK_IN_LOCKED'
    with pytest.raises(BusinessError) as e:
        customer_cleanup.merge(db,p['director'],a.code,'KTD-000001',a.version,db.get(Customer,'KTD-000001').version)
    assert e.value.code in ('WALK_IN_LOCKED','MERGE_BLOCKED')
    db.rollback();assert db.get(Customer,a.code).status=='DANG_DUNG'


def test_walk_in_only_counter_and_pay_now(db,people):
    p=people;stock(db,p,5)
    code=walk_in.ensure(db,p['sales']).code;db.commit()
    for terms in (dict(payment_term='CONG_NO'),dict(fulfillment='VAN_CHUYEN'),dict(fulfillment='THO_GIAO'),dict(payment_term='DAT_COC',deposit_amount=1000)):
        with pytest.raises(BusinessError) as e:
            svc.create(db,p['sales'],SalesOrderIn(customer_code=code,lines=[LINE],**terms))
        assert e.value.code=='WALK_IN_ONLY_COUNTER' and e.value.status==409
    assert db.query(SalesOrder).count()==0
    o=lone(db,p)
    with pytest.raises(BusinessError) as e:
        svc.change_options(db,p['sales'],o.id,SalesOrderOptions(version=o.version,payment_term='CONG_NO'))
    assert e.value.code=='WALK_IN_ONLY_COUNTER'
    db.refresh(o);assert o.payment_term=='TRA_NGAY'
    # Đổi một đơn ghi nợ sang Khách lẻ cũng bị chặn.
    credit(db,p);debt=draft(db,p,payment_term='CONG_NO')
    with pytest.raises(BusinessError) as e:
        svc.change_customer(db,p['sales'],debt.id,debt.version,code)
    assert e.value.code=='WALK_IN_ONLY_COUNTER'
    db.refresh(debt);assert debt.customer_code=='KTD-000001'
    # Báo giá, phiếu dịch vụ, Mua lại không dùng Khách lẻ.
    with pytest.raises(BusinessError) as e:
        quotes.create(db,p['sales'],QuoteIn(customer_code=code,lines=[dict(product_code='TD-0001',qty=1,unit_price=1000,vat_rate=0)]))
    assert e.value.code=='WALK_IN_ONLY_COUNTER'


def test_walk_in_counter_sale_collects_full_and_leaves_no_debt(db,people,configured_finance):
    p=people;stock(db,p,5);o=lone(db,p,contact_name='Anh Thử')
    svc.counter_sale(db,p['sales'],o.id,counter(o))
    assert o.status=='DA_GIAO' and db.get(StockBalance,('K58','TD-0001')).qty==4
    r=db.query(SalesReceipt).one();assert r.amount==500000
    sales_receipts.confirm(db,p['finance'],r.id,r.version)
    assert sales_receipts.balance(o)['remaining']==0
    assert o.lead_source is None  # Khách lẻ không tự ghi Khách cũ
    with pytest.raises(BusinessError) as e:svc.reorder(db,p['sales'],o.id)
    assert e.value.code=='WALK_IN_ONLY_COUNTER'


def test_serial_goods_for_walk_in_need_phone(db,people):
    p=people;stock(db,p,5)
    db.get(Product,'TD-0001').track_serial=True;db.commit()
    o=lone(db,p)
    with pytest.raises(BusinessError) as e:svc.confirm(db,p['sales'],o.id,o.version)
    assert e.value.code=='WALK_IN_PHONE' and o.status=='NHAP'
    ok=lone(db,p,recipient_phone='0900000002')
    svc.confirm(db,p['sales'],ok.id,ok.version)
    assert ok.status=='DA_CHOT'


def test_assign_moves_order_stock_doc_and_cash_doc_to_named_customer(db,people,configured_finance):
    p=people;stock(db,p,5);o=lone(db,p)
    code=o.customer_code
    svc.counter_sale(db,p['sales'],o.id,counter(o))
    r=db.query(SalesReceipt).one();sales_receipts.confirm(db,p['finance'],r.id,r.version)
    total,receivable,qty=o.total,o.receivable,db.get(StockBalance,('K58','TD-0001')).qty
    # Chỉ người bán hàng; khách đích phải có tên; đơn không phải Khách lẻ thì từ chối.
    with pytest.raises(BusinessError) as e:walk_in.assign(db,p['warehouse'],o.id,o.version,'KTD-000001')
    assert e.value.status==403
    with pytest.raises(BusinessError) as e:walk_in.assign(db,p['sales'],o.id,o.version,code)
    assert e.value.code=='BAD_CUSTOMER'
    with pytest.raises(BusinessError) as e:walk_in.assign(db,p['sales'],o.id,o.version-1,'KTD-000001')
    assert e.value.code=='VERSION_CONFLICT'
    db.refresh(o)
    walk_in.assign(db,p['sales'],o.id,o.version,'KTD-000001')
    db.expire_all()
    assert o.customer_code=='KTD-000001' and (o.total,o.receivable)==(total,receivable)
    assert db.get(StockBalance,('K58','TD-0001')).qty==qty
    gh=svc.deliveries(db,o.id)[0]
    assert db.get(StockDoc,gh.lines[0].stock_doc_id).customer_code=='KTD-000001'
    db.refresh(r);assert db.get(CashDoc,r.cash_doc_id).customer_code=='KTD-000001'
    assert sales_receipts.balance(o)['remaining']==0
    log=db.scalars(select(AuditLog).where(AuditLog.action=='sales_order.walk_in_assign',AuditLog.entity_id==str(o.id))).one()
    assert log.before['customer_code']==code and log.after['customer_code']=='KTD-000001'
    other=draft(db,p)
    with pytest.raises(BusinessError) as e:walk_in.assign(db,p['sales'],other.id,other.version,'KTD-000001')
    assert e.value.code=='NOT_WALK_IN'


def test_returning_customer_gets_khach_cu_and_new_customer_keeps_choice(db,people):
    p=people;stock(db,p,9)
    first=draft(db,p,qty=1)
    svc.confirm(db,p['sales'],first.id,first.version)
    assert first.lead_source is None  # đơn đầu tiên: không tự ghi
    svc.deliver(db,p['warehouse'],first.id,first.version)
    second=draft(db,p,qty=1)
    svc.confirm(db,p['sales'],second.id,second.version)
    assert second.lead_source=='KHACH_CU'
    # Người bán đã chọn nguồn thì giữ nguyên, kể cả mã mới "Đi ngang cửa hàng".
    third=svc.create(db,p['sales'],SalesOrderIn(customer_code='KTD-000001',lead_source='CUA_HANG',lines=[LINE]))
    svc.confirm(db,p['sales'],third.id,third.version)
    assert third.lead_source=='CUA_HANG'
    rows={r['source']:r for r in sales_reports.by_source(db,p['director'],date(2026,10,1),date(2026,10,31))}
    assert rows['']['orders']==1 and rows['']['name']=='Chưa rõ'


def test_web_walk_in_button_form_and_assign_new_customer(db,client,people,configured_finance):
    p=people;stock(db,p,5)
    csrf=service_login(client,p['sales'])
    page=client.get('/don-ban/moi').text
    assert 'data-walk-in-pick' in page and 'formaction="/don-ban/khach-le"' in page and 'data-lead-pick' in page
    r=client.post('/don-ban/khach-le',data=b3_form(csrf),follow_redirects=False)
    assert r.status_code==303,r.text
    code=walk_in.code(db);assert code and r.headers['location']==f'/don-ban/moi?customer_code={code}'
    page=client.get(r.headers['location']).text
    assert 'data-walk-in-note' in page and 'data-walk-in ' in page and 'data-walk-in-pick' not in page and 'qf-debt' not in page
    form=b3_form(csrf,customer_code=code,contact_name='Anh Thử',recipient_phone='0900000003',lead_source='CUA_HANG',product_code=['TD-0001'],description=['Máy in'],qty=['1'],unit=['cái'],
                 unit_price=['500.000'],kind_0='HANG',warehouse_0='K58',vat_0='0',fulfillment='TAI_QUAY',payment_term='TRA_NGAY')
    bad=client.post('/don-ban/moi',data={**form,'payment_term':'CONG_NO','due_days':'30'},follow_redirects=False)
    assert bad.status_code==409 and 'Khách lẻ chỉ bán Tại quầy và Trả ngay' in bad.text and db.query(SalesOrder).count()==0
    r=client.post('/don-ban/moi',data={**b3_form(csrf),**{k:v for k,v in form.items() if k not in ('csrf','form_key')}},follow_redirects=False)
    assert r.status_code==303,r.text
    o=db.query(SalesOrder).one()
    assert o.customer_code==code and o.contact_name=='Anh Thử' and o.lead_source=='CUA_HANG'
    svc.counter_sale(db,p['sales'],o.id,counter(o))
    page=client.get(f'/don-ban/{o.id}').text
    assert 'data-walk-in-tag' in page and 'data-walk-in-assign' in page and 'data-order-reorder' not in page
    assert 'value="Anh Thử"' in page and 'value="0900000003"' in page
    # Số điện thoại đã thuộc khách khác: không tạo trùng, nhắc chọn khách có sẵn.
    credit(db,p,limit=0,allow=False)  # ghi SĐT 0900000001 cho khách mẫu
    dup=client.post(f'/don-ban/{o.id}/walk-in-assign',data=b3_form(csrf,customer_code='',version=str(o.version),new_name='Anh Thử',new_phone='0900000001'),follow_redirects=False)
    assert dup.status_code==409 and 'đã thuộc khách' in dup.text
    before=db.query(Customer).count()
    r=client.post(f'/don-ban/{o.id}/walk-in-assign',data=b3_form(csrf,customer_code='',version=str(o.version),new_name='Anh Thử',new_phone='0900000003'),follow_redirects=False)
    assert r.status_code==303,r.text
    db.expire_all()
    assert db.query(Customer).count()==before+1 and o.customer_code not in (code,'KTD-000001')
    made=db.get(Customer,o.customer_code)
    assert made.name=='Anh Thử' and [x.phone for x in made.phones]==['0900000003'] and made.is_walk_in is False
    page=client.get(f'/don-ban/{o.id}').text
    assert 'data-walk-in-assign' not in page and 'data-order-reorder' in page


def test_web_lead_auto_tag_and_source_report_tab(db,client,people):
    p=people;stock(db,p,9)
    first=draft(db,p,qty=1);svc.confirm(db,p['sales'],first.id,first.version);svc.deliver(db,p['warehouse'],first.id,first.version)
    d=draft(db,p,qty=1)
    service_login(client,p['sales'])
    page=client.get(f'/don-ban/{d.id}').text
    assert 'data-returning="1"' in page and 'data-lead-auto>' in page and 'data-review-lead' in page
    assert 'data-lead-set="CUA_HANG"' in page and 'Đi ngang cửa hàng' in page
    svc.confirm(db,p['sales'],d.id,d.version);svc.deliver(db,p['warehouse'],d.id,d.version)
    service_login(client,p['director'])
    page=client.get('/bao-cao/ban-hang?tab=nguon-khach&from=2026-10-01&to=2026-10-31').text
    assert 'data-by-source' in page and 'Khách cũ' in page and 'Chưa rõ' in page
