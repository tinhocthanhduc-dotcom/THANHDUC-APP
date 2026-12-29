"""Đợt 1 bán nhanh cho khách quen (TUẤN duyệt 29/12/2026): Chốt và giao luôn đơn tại quầy ghi nợ + Mua lại."""
import pytest
from sqlalchemy import select

from app import sales_orders as svc, sales_receipts
from app.errors import BusinessError
from app.models import (AuditLog, Customer, FundLedger, Product, SalesDelivery, SalesOrder, SalesReceipt,
                        StockBalance, StockDoc, StockReservation)
from app.schemas import SalesDeliverNow, SalesOrderIn, SalesOrderUpdate
from test_counter_sales import credit, draft
from test_stock_reservations import people, purchase_people, stock, fail
from test_web import b3_form, service_login
from web_forms import key_for


def now(o,**kw):
    return SalesDeliverNow(version=o.version,**kw)


def debt_draft(db,p,**kw):
    return draft(db,p,payment_term='CONG_NO',due_days=15,**kw)


def test_deliver_now_confirms_delivers_and_books_debt_without_receipt(db,people,configured_finance):
    p=people;stock(db,p,5);credit(db,p);o=debt_draft(db,p)
    svc.deliver_now(db,p['sales'],o.id,now(o))
    assert o.status=='DA_GIAO' and o.receivable==500000 and o.confirmed_at is not None
    gh=svc.deliveries(db,o.id);assert len(gh)==1 and gh[0].total==500000 and gh[0].status=='DA_GIAO'
    px=db.get(StockDoc,gh[0].lines[0].stock_doc_id)
    assert px.status=='DA_GHI' and px.kind=='PX' and px.lines[0].qty==2
    assert db.get(StockBalance,('K58','TD-0001')).qty==3
    # Không báo thu, không ghi quỹ: tiền vẫn là công nợ của khách.
    assert db.query(SalesReceipt).count()==0 and db.query(FundLedger).count()==0
    balance=sales_receipts.balance(o)
    assert balance['remaining']==500000 and balance['paid']==0 and balance['pending']==0
    assert db.query(StockReservation).filter_by(order_id=o.id,status='GIU').count()==0
    actions=list(db.scalars(select(AuditLog.action).where(AuditLog.entity=='sales_order',AuditLog.entity_id==str(o.id)).order_by(AuditLog.id)))
    assert actions[-3:]==['sales_order.confirm','sales_order.deliver','sales_order.deliver_now']
    assert svc.summaries(db,[o])[o.id]['due_date'] is not None


def test_deliver_now_only_for_counter_debt_orders_and_writers(db,people):
    p=people;stock(db,p,9)
    cash=draft(db,p)
    with pytest.raises(BusinessError) as e:svc.deliver_now(db,p['sales'],cash.id,now(cash))
    assert e.value.code=='BAD_DELIVER_NOW' and e.value.status==409 and cash.status=='NHAP'
    ship=draft(db,p,payment_term='CONG_NO',fulfillment='VAN_CHUYEN',delivery_address='Địa chỉ thử')
    with pytest.raises(BusinessError) as e:svc.deliver_now(db,p['sales'],ship.id,now(ship))
    assert e.value.code=='BAD_DELIVER_NOW' and ship.status=='NHAP'
    o=debt_draft(db,p)
    for role in ('warehouse','finance'):
        with pytest.raises(BusinessError) as e:svc.deliver_now(db,p[role],o.id,now(o))
        assert e.value.status==403
    with pytest.raises(BusinessError) as e:svc.deliver_now(db,p['sales'],o.id,SalesDeliverNow(version=o.version+1))
    assert e.value.code=='VERSION_CONFLICT'
    with pytest.raises(BusinessError) as e:
        svc.deliver_now(db,p['sales'],o.id,now(o,delivery_lines=[dict(order_line_no=1,qty=1)]))
    assert e.value.code=='BAD_DELIVER_NOW'
    assert o.status=='NHAP' and db.query(SalesDelivery).count()==0 and db.get(StockBalance,('K58','TD-0001')).qty==9


def test_deliver_now_short_stock_rolls_back_everything(db,people):
    p=people;stock(db,p,1);o=debt_draft(db,p);version=o.version
    with pytest.raises(BusinessError):svc.deliver_now(db,p['sales'],o.id,now(o))
    db.expire_all();o=db.get(SalesOrder,o.id)
    assert o.status=='NHAP' and o.version==version and o.receivable in (None,0)
    assert db.query(SalesDelivery).count()==0 and db.query(StockReservation).count()==0
    assert db.get(StockBalance,('K58','TD-0001')).qty==1 and db.query(StockDoc).filter_by(kind='PX').count()==0


def test_deliver_now_over_limit_only_warns_and_keeps_trace(db,people):
    p=people;stock(db,p,5);credit(db,p,limit=100000);o=debt_draft(db,p)
    svc.deliver_now(db,p['sales'],o.id,now(o,credit_override_reason='Khách hẹn trả cuối tuần'))
    assert o.status=='DA_GIAO' and o.credit_override_by==p['sales'].id and o.credit_override_reason=='Khách hẹn trả cuối tuần'
    log=db.scalar(select(AuditLog).where(AuditLog.entity_id==str(o.id),AuditLog.action=='sales_order.confirm'))
    assert 'vượt hạn mức nợ' in log.reason


def test_web_deliver_now_button_one_click_and_print_step(db,client,people):
    p=people;stock(db,p,5);credit(db,p);o=debt_draft(db,p)
    csrf=service_login(client,p['sales'])
    page=client.get(f'/don-ban/{o.id}')
    assert 'value="deliver_now"' in page.text and '>Chốt và giao luôn</button>' in page.text and 'Chỉ lưu và chốt, giao sau' in page.text
    assert 'data-debt-box' in page.text and 'Công nợ của khách' in page.text and 'data-limit="10000000"' in page.text
    form=b3_form(csrf,product_code=['TD-0001'],description=['Máy in'],qty=['2'],unit=['cái'],unit_price=['250.000'],kind_0='HANG',warehouse_0='K58',vat_0='0',
                 fulfillment='TAI_QUAY',payment_term='CONG_NO',due_days='15',version=o.version,then='deliver_now')
    for key in ('kind_1','warehouse_1','vat_1'):form.pop(key)
    path=f'/don-ban/{o.id}';form['form_key']=key_for(client,path)
    a=client.post(path,data=form,follow_redirects=False);b=client.post(path,data=form,follow_redirects=False)
    assert a.status_code==b.status_code==303 and a.headers['location']==f'/don-ban/{o.id}?da_luu=1&xong=deliver-now'
    db.expire_all();o=db.get(SalesOrder,o.id)
    assert o.status=='DA_GIAO' and db.query(SalesDelivery).count()==1 and db.query(SalesReceipt).count()==0
    assert db.get(StockBalance,('K58','TD-0001')).qty==3
    page=client.get(a.headers['location'])
    gh=db.query(SalesDelivery).one()
    assert 'Đã chốt và giao 1 dòng từ K58' in page.text and gh.number in page.text and 'ghi nợ 500.000 đ' in page.text
    assert 'data-print-first' in page.text and page.text.count('data-next-primary')==1 and 'data-order-reorder' in page.text
    # Mở lại sau này: bước chính quay về Báo thu như cũ.
    later=client.get(f'/don-ban/{o.id}')
    assert 'data-print-first' not in later.text and later.text.count('data-next-primary')==1 and 'id="receipt-report"' in later.text


def test_web_new_order_deliver_now_and_cash_order_keeps_counter_button(db,client,people):
    p=people;stock(db,p,5);credit(db,p)
    csrf=service_login(client,p['sales'])
    page=client.get('/don-ban/moi?customer_code=KTD-000001')
    assert 'data-debt-alt' in page.text and 'data-debt-now' in page.text
    form=b3_form(csrf,product_code=['TD-0001'],description=['Máy in'],qty=['2'],unit=['cái'],unit_price=['250.000'],kind_0='HANG',warehouse_0='K58',vat_0='0',
                 fulfillment='TAI_QUAY',payment_term='CONG_NO',due_days='15',then='deliver_now')
    for key in ('kind_1','warehouse_1','vat_1'):form.pop(key)
    r=client.post('/don-ban/moi',data=form,follow_redirects=False)
    assert r.status_code==303 and r.headers['location'].endswith('xong=deliver-now')
    o=db.query(SalesOrder).one();assert o.status=='DA_GIAO' and o.receivable==500000 and db.query(SalesReceipt).count()==0
    cash=draft(db,p)
    text=client.get(f'/don-ban/{cash.id}').text
    assert '>Bán tại quầy</button>' in text and 'value="counter"' in text and 'value="deliver_now"' not in text


def test_web_deliver_now_failure_keeps_saved_draft_with_reason(db,client,people):
    p=people;stock(db,p,5);credit(db,p);o=debt_draft(db,p)
    csrf=service_login(client,p['sales'])
    form=b3_form(csrf,product_code=['TD-0001'],description=['Máy in'],qty=['2'],unit=['cái'],unit_price=['250.000'],kind_0='HANG',warehouse_0='K58',vat_0='0',
                 fulfillment='THO_GIAO',delivery_address='Địa chỉ thử',payment_term='CONG_NO',due_days='15',version=o.version,then='deliver_now')
    for key in ('kind_1','warehouse_1','vat_1'):form.pop(key)
    r=client.post(f'/don-ban/{o.id}',data=form)
    assert r.status_code==409 and 'chưa chốt và giao được' in r.text and 'data-error-code="BAD_DELIVER_NOW"' in r.text
    db.expire_all();o=db.get(SalesOrder,o.id)
    assert o.status=='NHAP' and o.fulfillment=='THO_GIAO' and db.query(SalesDelivery).count()==0


def test_reorder_copies_delivered_order_keeps_old_price_and_source(db,people):
    p=people;stock(db,p,9);credit(db,p);old=debt_draft(db,p)
    svc.deliver_now(db,p['sales'],old.id,now(old,delivery_lines=[dict(order_line_no=1,qty=2,serials=[])]))
    product=db.get(Product,'TD-0001');product.sale_price=300000;db.commit()
    new=svc.reorder(db,p['sales'],old.id)
    assert new.id!=old.id and new.status=='NHAP' and new.customer_code==old.customer_code
    assert (new.fulfillment,new.payment_term,new.due_days)==('TAI_QUAY','CONG_NO',15)
    assert [(l.product_code,l.qty,l.unit_price,l.warehouse_code) for l in new.lines]==[('TD-0001',2,250000,'K58')]
    assert new.total==500000 and new.quote_id is None and new.receivable in (None,0)
    assert old.status=='DA_GIAO' and db.get(StockBalance,('K58','TD-0001')).qty==7
    assert db.query(StockReservation).filter_by(order_id=new.id).count()==0
    log=db.scalar(select(AuditLog).where(AuditLog.action=='sales_order.copy_from',AuditLog.entity_id==str(new.id)))
    assert log.reason=='Mua lại từ '+old.number and svc.reorder_source(db,new).id==old.id
    assert svc.reorder_source(db,old) is None


def test_reorder_rules_status_roles_and_inactive_products(db,people):
    p=people;stock(db,p,9);o=draft(db,p)
    with pytest.raises(BusinessError) as e:svc.reorder(db,p['sales'],o.id)
    assert e.value.code=='BAD_STATUS'
    svc.confirm(db,p['sales'],o.id,o.version)
    for role in ('warehouse','finance'):
        with pytest.raises(BusinessError) as e:svc.reorder(db,p[role],o.id)
        assert e.value.status==403
    svc.cancel(db,p['sales'],o.id,'Khách đổi ý',o.version)
    with pytest.raises(BusinessError) as e:svc.reorder(db,p['sales'],o.id)
    assert e.value.code=='BAD_STATUS'
    done=draft(db,p);svc.confirm(db,p['sales'],done.id,done.version)
    db.get(Product,'TD-0001').active=False;db.commit()
    count=db.query(SalesOrder).count()
    with pytest.raises(BusinessError) as e:svc.reorder(db,p['sales'],done.id)
    assert e.value.code=='EMPTY_REORDER' and db.query(SalesOrder).count()==count


def test_web_reorder_from_order_and_customer_page_shows_price_and_stock_warnings(db,client,people):
    p=people;stock(db,p,2);stock(db,p,6,warehouse='K145');credit(db,p);old=debt_draft(db,p)
    svc.deliver_now(db,p['sales'],old.id,now(old))
    db.get(Product,'TD-0001').sale_price=300000;db.commit()
    csrf=service_login(client,p['sales'])
    page=client.get(f'/khach-hang/KTD-000001')
    assert 'data-recent-orders' in page.text and f'/don-ban/{old.id}/reorder' in page.text and '>Mua lại</button>' in page.text
    path=f'/don-ban/{old.id}/reorder'
    assert client.post(path,data=dict(version=old.version)).status_code==403
    r=client.post(path,data=dict(csrf=csrf,form_key=key_for(client,path),version=old.version),follow_redirects=False)
    assert r.status_code==303
    new=db.query(SalesOrder).order_by(SalesOrder.id.desc()).first()
    assert r.headers['location']==f'/don-ban/{new.id}?da_luu=1&xong=reorder' and new.status=='NHAP'
    text=client.get(r.headers['location']).text
    assert 'data-reorder-box' in text and f'Đã chép 1 dòng từ đơn <a href="/don-ban/{old.id}">{old.number}</a>' in text
    assert 'data-reorder-price' in text and 'data-reorder-set="250.000"' in text and 'data-reorder-set="300.000"' in text
    # K58 hết hàng (đã giao 2/2), K145 còn 6: gợi ý đổi kho hoặc bỏ dòng.
    assert 'data-reorder-stock' in text and 'data-reorder-wh="K145"' in text and 'data-reorder-drop' in text
    assert 'Đã tạo đơn nháp' in text and 'Mua lại' in text
    # Đơn nháp thường không có khung Mua lại.
    plain=draft(db,p)
    assert 'data-reorder-box' not in client.get(f'/don-ban/{plain.id}').text
    # Kho không có quyền sửa đơn: không thấy nút Mua lại ở trang khách.
    service_login(client,p['warehouse'])
    assert 'data-recent-orders' not in client.get('/khach-hang/KTD-000001').text
