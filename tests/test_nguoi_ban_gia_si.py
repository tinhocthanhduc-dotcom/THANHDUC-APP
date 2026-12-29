"""Đợt 5 nâng cấp Bán hàng (TUẤN duyệt 29/12/2026): Người bán trên đơn (lập hộ) và giá sỉ một mức."""
from datetime import date

import pytest
from sqlalchemy import select

from app import products, sales_orders as svc, sales_reports
from app.errors import BusinessError
from app.models import AuditLog, Customer, Product, SalesOrder
from app.schemas import ProductPatch, SalesOrderIn, SalesOrderUpdate
from test_giam_sua_don_sau_chot import wholesale
from test_stock_reservations import people, purchase_people, stock
from test_web import b3_form, service_login

LINE = dict(kind='HANG', product_code='TD-0001', warehouse_code='K58', qty=1, unit_price=500000, vat_rate=0)


def err(code, fn, *args):
    with pytest.raises(BusinessError) as e:
        fn(*args)
    assert e.value.code == code
    return e.value


def new(db, user, **kw):
    return svc.create(db, user, SalesOrderIn(customer_code='KTD-000001', lines=[LINE], **kw))


def test_seller_defaults_to_creator_and_director_can_enter_for_staff(db, people):
    p = people
    own = new(db, p['sales'])
    assert own.seller_id == p['sales'].id and svc.seller_of(own) == p['sales'].id
    helped = new(db, p['director'], seller_id=p['sales'].id)
    assert helped.created_by == p['director'].id and helped.seller_id == p['sales'].id
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'sales_order.create', AuditLog.entity_id == str(helped.id))).one()
    assert log.after['seller_id'] == p['sales'].id
    # Thủ kho, kế toán không đứng tên người bán; không tạo đơn dở.
    count = db.query(SalesOrder).count()
    for role in ('warehouse', 'finance', 'technician'):
        err('BAD_SELLER', lambda: new(db, p['director'], seller_id=p[role].id))
    db.rollback()
    assert db.query(SalesOrder).count() == count
    # Đơn nháp: đổi người bán ngay khi sửa.
    svc.update_lines(db, p['director'], helped.id, SalesOrderUpdate(version=helped.version, lines=[LINE], seller_id=p['director'].id))
    assert helped.seller_id == p['director'].id


def test_after_confirm_only_director_changes_seller_with_version_and_audit(db, people):
    p = people
    stock(db, p, 5)
    o = new(db, p['director'])
    svc.confirm(db, p['director'], o.id, o.version)
    money = (o.subtotal, o.vat_total, o.total, o.receivable)
    assert err('FORBIDDEN', svc.set_seller, db, p['sales'], o.id, o.version, p['sales'].id).status == 403
    assert err('VERSION_CONFLICT', svc.set_seller, db, p['director'], o.id, o.version - 1, p['sales'].id).status == 409
    err('BAD_SELLER', svc.set_seller, db, p['director'], o.id, o.version, p['warehouse'].id)
    db.refresh(o)
    assert o.seller_id == p['director'].id
    svc.set_seller(db, p['director'], o.id, o.version, p['sales'].id)
    assert o.seller_id == p['sales'].id and (o.subtotal, o.vat_total, o.total, o.receivable) == money
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'sales_order.seller', AuditLog.entity_id == str(o.id))).one()
    assert log.before['seller_id'] == p['director'].id and log.after['seller_id'] == p['sales'].id and 'Đổi người bán' in log.reason
    # Người bán thấy đơn lập hộ trong báo cáo của mình sau khi giao.
    svc.deliver(db, p['warehouse'], o.id, o.version)
    span = (date(2000, 1, 1), date(2100, 1, 1))
    assert [r['user_id'] for r in sales_reports.by_employee(db, p['sales'], *span)] == [p['sales'].id]
    assert [r['user_id'] for r in sales_reports.by_employee(db, p['director'], *span)] == [p['sales'].id]
    assert sales_reports.totals(db, p['sales'], *span)['total'] == o.total


def test_wholesale_price_director_only_and_audit(db, people):
    p = people
    item = db.get(Product, 'TD-0001')
    assert item.wholesale_price == 0
    assert err('FORBIDDEN', products.update, db, p['warehouse'], 'TD-0001', ProductPatch(version=item.version, wholesale_price=150000)).status == 403
    db.refresh(item)
    assert item.wholesale_price == 0
    products.update(db, p['director'], 'TD-0001', ProductPatch(version=item.version, wholesale_price=150000))
    assert item.wholesale_price == 150000 and item.sale_price == 200000
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'product.update', AuditLog.entity_id == 'TD-0001')).one()
    assert log.before['wholesale_price'] == 0 and log.after['wholesale_price'] == 150000


def test_web_wholesale_customer_gets_wholesale_price_in_pickers(db, client, people):
    p = people
    item = db.get(Product, 'TD-0001')
    products.update(db, p['director'], 'TD-0001', ProductPatch(version=item.version, wholesale_price=150000))
    service_login(client, p['sales'])
    for url in ('/don-ban/tim-hang?q=&customer_code=KTD-000001&warehouse=K58', '/don-ban/san-pham?customer_code=KTD-000001&warehouse=K58'):
        page = client.get(url).text
        assert 'data-wholesale' not in page and 'data-no-wholesale' not in page and 'data-price="200000"' in page
    wholesale(db, p)
    for url in ('/don-ban/tim-hang?q=&customer_code=KTD-000001&warehouse=K58', '/don-ban/san-pham?customer_code=KTD-000001&warehouse=K58'):
        page = client.get(url).text
        assert 'data-wholesale="1" data-retail="200000" data-price="150000"' in page
        assert 'data-no-wholesale="1" data-price="0"' in page  # TD-0002 chưa có giá sỉ: dùng giá lẻ, có nhãn
    # Ô giá sỉ trên mã hàng: giám đốc sửa được, người khác chỉ xem.
    assert 'name="wholesale_price"' not in client.get('/hang-hoa/TD-0001').text
    service_login(client, p['director'])
    assert 'name="wholesale_price" value="150.000"' in client.get('/hang-hoa/TD-0001').text


def test_web_seller_pick_on_new_order_and_director_change_after_confirm(db, client, people):
    p = people
    stock(db, p, 5)
    csrf = service_login(client, p['director'])
    page = client.get('/don-ban/moi').text
    assert 'data-seller-pick' in page and f'name="seller_id" value="{p["sales"].id}"' in page
    assert f'name="seller_id" value="{p["director"].id}" checked' in page
    form = b3_form(csrf, seller_id=str(p['sales'].id), product_code=['TD-0001'], description=['Máy in'], qty=['1'], unit=['cái'], unit_price=['200.000'])
    for key in ('kind_1', 'warehouse_1', 'vat_1'):
        form.pop(key)
    r = client.post('/don-ban/moi', data=form, follow_redirects=False)
    assert r.status_code == 303, r.text
    db.expire_all()
    o = db.scalars(select(SalesOrder).order_by(SalesOrder.id.desc())).first()
    assert o.created_by == p['director'].id and o.seller_id == p['sales'].id
    svc.confirm(db, p['director'], o.id, o.version)
    page = client.get(f'/don-ban/{o.id}').text
    assert 'data-seller-name' in page and 'lập hộ' in page and 'data-seller-edit' in page
    r = client.post(f'/don-ban/{o.id}/seller', data=dict(csrf=csrf, version=o.version, seller_id=p['director'].id), follow_redirects=False)
    assert r.status_code == 303, r.text
    db.expire_all()
    assert db.get(SalesOrder, o.id).seller_id == p['director'].id
    csrf = service_login(client, p['sales'])
    o = db.get(SalesOrder, o.id)
    assert 'data-seller-edit' not in client.get(f'/don-ban/{o.id}').text
    r = client.post(f'/don-ban/{o.id}/seller', data=dict(csrf=csrf, version=o.version, seller_id=p['sales'].id), follow_redirects=False)
    assert r.status_code == 403
    db.expire_all()
    assert db.get(SalesOrder, o.id).seller_id == p['director'].id
