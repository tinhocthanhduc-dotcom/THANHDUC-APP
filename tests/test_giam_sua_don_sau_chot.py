"""Đợt 2 giảm sửa đơn sau chốt (TUẤN duyệt 29/12/2026): Khách sỉ, dòng Tặng kèm, lý do bấm một chạm, bảng soát trước khi chốt."""
import pytest
from sqlalchemy import select

from app import below_cost, customers, sales_orders as svc
from app.errors import BusinessError
from app.models import AuditLog, Customer, SalesOrder, StockBalance
from app.schemas import CustomerPatch, SalesOrderIn
from test_counter_sales import draft
from test_stock_reservations import people, purchase_people, stock, fail
from test_web import b3_form, service_login
from web_forms import key_for


def cheap(db,p,price=50,**kw):
    # Giá vốn nhập 100 đ/cái (xem stock), bán 50 đ là dưới vốn.
    return svc.create(db,p['sales'],SalesOrderIn(customer_code='KTD-000001',lines=[dict(
        kind='HANG',product_code='TD-0001',warehouse_code='K58',qty=2,unit_price=price,vat_rate=0,**kw)]))


def wholesale(db,p,value=True,who='director'):
    c=db.get(Customer,'KTD-000001')
    return customers.update(db,p[who],c.code,CustomerPatch(version=c.version,is_wholesale=value,phones=['0900000001']))


def test_only_director_marks_wholesale_and_audit(db,people):
    p=people
    for role in ('finance','sales'):
        with pytest.raises(BusinessError) as e:wholesale(db,p,who=role)
        assert e.value.status==403 and e.value.code=='FIELD_FORBIDDEN'
    db.rollback()
    assert db.get(Customer,'KTD-000001').is_wholesale is False
    wholesale(db,p)
    c=db.get(Customer,'KTD-000001');assert c.is_wholesale is True
    log=db.scalars(select(AuditLog).where(AuditLog.entity=='customer',AuditLog.entity_id==c.code).order_by(AuditLog.id.desc())).first()
    assert log.after['is_wholesale'] is True and log.before['is_wholesale'] is False
    # Kế toán sửa việc khác không làm mất dấu Khách sỉ.
    customers.update(db,p['finance'],c.code,CustomerPatch(version=c.version,note='Ghi chú thử',phones=['0900000001']))
    assert db.get(Customer,'KTD-000001').is_wholesale is True


def test_below_cost_needs_reason_unless_wholesale_and_still_logged(db,people):
    p=people;stock(db,p,9);o=cheap(db,p)
    with pytest.raises(BusinessError) as e:svc.confirm(db,p['sales'],o.id,o.version)
    assert e.value.code==below_cost.REASON_REQUIRED and o.status=='NHAP'
    wholesale(db,p)
    svc.confirm(db,p['sales'],o.id,o.version)
    assert o.status=='DA_CHOT'
    log=db.scalar(select(AuditLog).where(AuditLog.action==below_cost.ACTION,AuditLog.entity_id==str(o.id)))
    assert log.reason=='Khách sỉ' and log.after['loss']==100
    # Nhân viên tự gõ lý do thì giữ lý do đó.
    other=cheap(db,p);svc.confirm(db,p['sales'],other.id,other.version,below_cost_reason='Xả hàng cũ')
    assert db.scalar(select(AuditLog.reason).where(AuditLog.action==below_cost.ACTION,AuditLog.entity_id==str(other.id)))=='Xả hàng cũ'


def test_gift_line_is_free_ships_stock_and_needs_no_reason(db,people):
    p=people;stock(db,p,9)
    o=svc.create(db,p['sales'],SalesOrderIn(customer_code='KTD-000001',lines=[
        dict(kind='HANG',product_code='TD-0001',warehouse_code='K58',qty=1,unit_price=500000,vat_rate=0),
        dict(kind='HANG',product_code='TD-0001',warehouse_code='K58',qty=2,unit_price=999,vat_rate=0,is_gift=True)]))
    gift=o.lines[1]
    assert gift.is_gift is True and gift.unit_price==0 and gift.amount==0 and o.lines[0].is_gift is False and o.total==500000
    summary=below_cost.summary(db,o)
    assert summary['below']==[] and summary['lines'][2]['gift'] is True and summary['lines'][2]['margin']==-200
    assert summary['margin']==500000-100-200  # giá vốn hàng tặng vẫn trừ vào lãi đơn
    svc.confirm(db,p['sales'],o.id,o.version)
    assert db.scalar(select(AuditLog.id).where(AuditLog.action==below_cost.ACTION,AuditLog.entity_id==str(o.id))) is None
    svc.deliver(db,p['warehouse'],o.id,o.version)
    assert o.status=='DA_GIAO' and o.receivable==500000 and db.get(StockBalance,('K58','TD-0001')).qty==6
    again=svc.reorder(db,p['sales'],o.id)
    assert [l.is_gift for l in again.lines]==[False,True] and again.lines[1].unit_price==0


def test_gift_only_on_goods_lines(db,people):
    p=people
    with pytest.raises(BusinessError) as e:
        svc.create(db,p['sales'],SalesOrderIn(customer_code='KTD-000001',lines=[dict(kind='KHAC',description='Công lắp',qty=1,unit_price=0,vat_rate=0,is_gift=True)]))
    assert e.value.code=='BAD_LINE' and db.query(SalesOrder).count()==0


def test_web_gift_checkbox_saves_and_shows_on_order_and_print(db,client,people):
    p=people;stock(db,p,9)
    csrf=service_login(client,p['sales'])
    form=b3_form(csrf,product_code=['TD-0001','TD-0001'],description=['Máy in','Hộp mực kèm máy'],qty=['1','1'],unit=['cái','hộp'],unit_price=['500.000','70.000'],
                 kind_0='HANG',kind_1='HANG',warehouse_0='K58',warehouse_1='K58',vat_0='0',vat_1='0',gift_1='1',then='confirm')
    r=client.post('/don-ban/moi',data=form,follow_redirects=False)
    assert r.status_code==303,r.text
    o=db.query(SalesOrder).one()
    assert o.status=='DA_CHOT' and [l.is_gift for l in o.lines]==[False,True] and o.lines[1].unit_price==0 and o.total==500000
    page=client.get(f'/don-ban/{o.id}').text
    assert page.count('data-gift')==1 and 'Tặng kèm' in page
    svc.deliver(db,p['warehouse'],o.id,o.version)
    printed=client.get(f'/don-ban/{o.id}/in-giao').text
    assert 'Hộp mực kèm máy (Tặng kèm)' in printed
    d=draft(db,p)
    text=client.get(f'/don-ban/{d.id}').text
    assert 'name="gift_0"' in text and 'data-order-gift' in text and 'name="gift_new"' in text


def test_web_wholesale_tick_only_for_director_and_tag_on_order(db,client,people):
    p=people;stock(db,p,9)
    service_login(client,p['finance'])
    assert 'name="is_wholesale"' not in client.get('/khach-hang/KTD-000001/sua').text
    csrf=service_login(client,p['director'])
    page=client.get('/khach-hang/KTD-000001/sua').text
    assert 'name="is_wholesale"' in page and 'Khách sỉ' in page
    wholesale(db,p)
    o=cheap(db,p)
    csrf=service_login(client,p['sales'])
    draft_page=client.get(f'/don-ban/{o.id}').text
    assert 'khách sỉ, tự ghi lý do' in draft_page and 'data-condition="wholesale-below-1"' in draft_page
    svc.confirm(db,p['sales'],o.id,o.version)
    assert 'data-wholesale' in client.get(f'/don-ban/{o.id}').text


def test_web_reason_chips_and_review_dialog_markup(db,client,people):
    p=people;stock(db,p,9);o=draft(db,p)
    service_login(client,p['sales'])
    page=client.get(f'/don-ban/{o.id}').text
    assert 'data-review' in page and 'data-review-ok' in page and 'Soát lại trước khi chốt' in page
    assert 'data-sale-price=' in page
    assert 'data-reason="Khách sỉ"' in page  # nút lý do dưới giá vốn trên đơn nháp
    svc.confirm(db,p['sales'],o.id,o.version)
    page=client.get(f'/don-ban/{o.id}').text
    assert 'data-reason="Nhầm giá"' in page and 'data-reason="Khách đổi ý"' in page and page.count('data-reason-box')>=2
    assert 'data-review' not in page
