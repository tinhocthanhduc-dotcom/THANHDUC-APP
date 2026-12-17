"""TUẤN 17/12/2026: đơn bán đã ghi serial (lúc lập đơn hoặc kho bàn giao) thì thợ/kho giao không phải nhập lại."""
import re

import pytest
from sqlalchemy import select

from app import products, sales_orders, technician_deliveries as svc
from app.errors import BusinessError
from app.models import Equipment, Product, SalesDeliverySerial
from app.schemas import ProductPatch, SalesDeliveryLineIn, SalesDeliveryMove, SalesOrderIn, TechnicianDeliveryIn
from test_stock_reservations import people, purchase_people, stock  # noqa: F401
from test_technician_deliveries import setup, assigned  # noqa: F401
from test_web import d5_image, service_login
from web_forms import Forms


@pytest.fixture
def machine(db, setup):
    p = setup
    products.update(db, p['director'], 'TD-0001', ProductPatch(version=db.get(Product, 'TD-0001').version, warranty_months=12, track_serial=True))
    return p


def _order_with_serials(db, p, qty, serials):
    line = dict(kind='HANG', product_code='TD-0001', warehouse_code='K58', qty=qty, unit_price=200, vat_rate=0, serials=serials)
    o = sales_orders.create(db, p['sales'], SalesOrderIn(customer_code='KTD-000001', lines=[line]))
    sales_orders.confirm(db, p['sales'], o.id, o.version, below_cost_reason='Giá thử')
    return o


def _tho_form(client, o):
    page = client.get(f'/giao-don/{o.id}?return_to=tho')
    assert page.status_code == 200
    form = next(f for f in Forms(page.text, page.url).forms if f['path'].endswith('/deliver'))['fields']
    for name in ('collect', 'method'):
        form[name] = re.search(rf'name="{name}" value="(\w+)" checked', page.text).group(1)
    return page, form


def test_serial_on_order_is_saved_validated_and_reused_by_technician(db, machine):
    p = machine
    o = _order_with_serials(db, p, 2, [' sn-a ', 'SN-B'])
    assert o.lines[0].serials == ['SN-A', 'SN-B']
    from app.models import SalesOrder
    from app.schemas import SalesDeliveryAssign, SalesOrderOptions
    sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='THO_GIAO'))
    svc.assign(db, p['dispatcher'], o.id, SalesDeliveryAssign(version=o.version, assignee_id=p['technician'].id))
    svc.move(db, p['warehouse'], o.id, 'transfer', SalesDeliveryMove(version=o.version, lines=[dict(order_line_no=1, qty=2)]))
    # Thợ không gửi serial: app dùng serial đã ghi trên đơn.
    svc.deliver(db, p['technician'], o.id, TechnicianDeliveryIn(version=o.version, lines=[dict(order_line_no=1, qty=2)]), [('g.png', d5_image())])
    db.expire_all()
    assert db.get(SalesOrder, o.id).status == 'DA_GIAO'
    assert {e.serial for e in db.scalars(select(Equipment))} >= {'SN-A', 'SN-B'}
    assert db.get(Equipment, 'SN-A').customer_code == 'KTD-000001'


@pytest.mark.parametrize('serials,code', [(['A', 'B', 'C'], 'SERIAL_REQUIRED'), (['A', 'a'], 'SERIAL_DUPLICATE')])
def test_order_serial_rules(db, machine, serials, code):
    with pytest.raises(BusinessError) as e:
        _order_with_serials(db, machine, 2, serials)
    assert e.value.code == code


def test_order_serial_only_for_tracked_product(db, setup):
    with pytest.raises(BusinessError) as e:
        _order_with_serials(db, setup, 1, ['X'])
    assert e.value.code == 'SERIAL_REQUIRED' and 'theo dõi serial' in e.value.message


def test_missing_serial_message_names_line_and_count(db, machine):
    p = machine
    o = assigned(db, p, 2)
    svc.move(db, p['warehouse'], o.id, 'transfer', SalesDeliveryMove(version=o.version, lines=[dict(order_line_no=1, qty=2)]))
    with pytest.raises(BusinessError) as e:
        svc.deliver(db, p['technician'], o.id, TechnicianDeliveryIn(version=o.version, lines=[dict(order_line_no=1, qty=2)]), [('g.png', d5_image())])
    assert e.value.code == 'SERIAL_REQUIRED' and 'cần 2 serial, mới có 0' in e.value.message


def test_warehouse_handover_serial_prefills_technician_screen(db, machine, client):
    p = machine
    o = assigned(db, p, 2)
    csrf = service_login(client, p['warehouse'])
    page = client.get(f'/giao-don/{o.id}')
    assert 'bàn giao cho thợ' in page.text
    r = client.post(f'/giao-don/{o.id}/transfer', data=dict(csrf=csrf, version=o.version, qty_1='2', serials_1='kho-1\nKHO-2'), follow_redirects=False)
    assert r.status_code == 303, r.text[:2000]
    db.expire_all()
    assert sales_orders.load(db, p['director'], o.id).lines[0].serials == ['KHO-1', 'KHO-2']
    service_login(client, p['technician'])
    page, form = _tho_form(client, o)
    box = re.search(r'<textarea name="serials_1"[^>]*>([^<]*)</textarea>', page.text)
    assert box and box.group(1) == 'KHO-1\nKHO-2' and 'data-serial-from-order' in page.text
    # Thợ đổi một máy khác: dòng đơn ghi đúng serial đã giao.
    form['serials_1'] = 'KHO-1\nTHO-9'
    r = client.post(f'/giao-don/{o.id}/deliver', data=form, files={'photos': ('g.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text[:3000]
    db.expire_all()
    assert sorted(db.scalars(select(SalesDeliverySerial.serial))) == ['KHO-1', 'THO-9']
    assert sales_orders.load(db, p['director'], o.id).lines[0].serials == ['KHO-1', 'THO-9']


def test_partial_delivery_keeps_remaining_serial_for_next_time(db, machine):
    p = machine
    o = _order_with_serials(db, p, 2, ['P-1', 'P-2'])
    sales_orders.deliver(db, p['warehouse'], o.id, o.version, lines=[SalesDeliveryLineIn(order_line_no=1, qty=1)])
    db.expire_all()
    from app.sales_warranty import pending_serials
    o = sales_orders.load(db, p['director'], o.id)
    assert pending_serials(db, o) == {1: ['P-2']}
    sales_orders.deliver(db, p['warehouse'], o.id, o.version, lines=[SalesDeliveryLineIn(order_line_no=1, qty=1)])
    db.expire_all()
    assert sorted(db.scalars(select(SalesDeliverySerial.serial))) == ['P-1', 'P-2']


def test_order_form_saves_serial_box(db, machine, client):
    p = machine
    csrf = service_login(client, p['sales'])
    r = client.post('/don-ban/moi', data=dict(csrf=csrf, customer_code='KTD-000001', product_code='TD-0001', description='Máy', qty='1', unit='cái',
                                          unit_price='200', kind_0='HANG', warehouse_0='K58', vat_0='0', counter_serials='form-sn'), follow_redirects=False)
    assert r.status_code == 303, r.text[:3000]
    oid = int(r.headers['location'].split('/')[2].split('?')[0])
    db.expire_all()
    assert sales_orders.load(db, p['director'], oid).lines[0].serials == ['FORM-SN']
    page = client.get(f'/don-ban/{oid}')
    assert 'FORM-SN' in page.text and 'Serial máy (ghi sẵn nếu biết)' in page.text
