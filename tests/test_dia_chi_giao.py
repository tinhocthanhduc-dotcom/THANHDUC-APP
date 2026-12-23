"""Đơn bán giao tới địa điểm khác địa chỉ khách + SĐT người nhận (TUẤN duyệt mẫu 23/12/2026)."""
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app import sales_orders
from app.models import AuditLog, Customer, CustomerSite, SalesOrder
from app.schemas import SalesOrderShipTo
from test_sales_orders import people, stocked, body, failure
from test_web import csrf_of, service_login


def _site(db, user, code='KTD-000001', name='Kho Bình Tân', active=True):
    site = CustomerSite(customer_code=code, name=name, address='45 Đường số 7, Bình Tân', contact_name='Chị Hoa',
                        contact_phone='0908111222', active=active, created_by=user.id)
    db.add(site); db.commit()
    return site


def test_create_with_saved_site_and_recipient_phone(db, people):
    s = people['sales']
    site = _site(db, s)
    o = sales_orders.create(db, s, body(delivery_site_id=site.id, delivery_address=site.address, recipient_phone=' 0908  111 222 '))
    assert (o.delivery_site_id, o.recipient_phone, o.delivery_address) == (site.id, '0908 111 222', site.address)
    log = db.scalar(select(AuditLog).where(AuditLog.action == 'sales_order.create', AuditLog.entity_id == str(o.id)))
    assert log.after['delivery_site_id'] == site.id and log.after['recipient_phone'] == '0908 111 222'


def test_site_of_other_customer_or_stopped_rejected(db, people):
    s = people['sales']
    db.add(Customer(code='KTD-000002', name='Khác', address='1 Lê Lợi', search_text='khac')); db.commit()
    other = _site(db, s, code='KTD-000002')
    stopped = _site(db, s, name='Ngừng', active=False)
    failure('BAD_SITE', sales_orders.create, db, s, body(delivery_site_id=other.id))
    failure('BAD_SITE', sales_orders.create, db, s, body(delivery_site_id=stopped.id))
    assert db.scalar(select(SalesOrder.id)) is None


def test_save_new_address_as_customer_site(db, people):
    s = people['sales']  # bán hàng không có quyền sửa danh mục địa điểm vẫn lưu được từ đơn
    o = sales_orders.create(db, s, body(delivery_address='88 Lê Văn Việt, Thủ Đức', contact_name='Anh Hùng',
                                        recipient_phone='0912345678', save_site=True, site_name='Công trình Thủ Đức'))
    site = db.get(CustomerSite, o.delivery_site_id)
    assert (site.customer_code, site.name, site.address, site.contact_name, site.contact_phone) == \
        ('KTD-000001', 'Công trình Thủ Đức', '88 Lê Văn Việt, Thủ Đức', 'Anh Hùng', '0912345678')
    assert db.scalar(select(AuditLog).where(AuditLog.action == 'customer_site.create', AuditLog.entity_id == str(site.id)))
    failure('BAD_SITE', sales_orders.create, db, s, body(delivery_address='', save_site=True))


def test_bad_phone_rejected():
    with pytest.raises(ValidationError):
        SalesOrderShipTo(recipient_phone='gọi chị Lan')
    with pytest.raises(ValidationError):
        SalesOrderShipTo(recipient_phone='0' * 33)


def test_change_delivery_info_after_confirm_with_site_and_phone(db, stocked):
    s = stocked['sales']
    site = _site(db, s)
    o = sales_orders.create(db, s, body()); sales_orders.confirm(db, s, o.id, o.version)
    o = sales_orders.change_delivery_info(db, s, o.id, o.version, 'Chị Hoa', site.address, 'Gọi trước',
                                          SalesOrderShipTo(delivery_site_id=site.id, recipient_phone='0908111222'))
    assert (o.delivery_site_id, o.recipient_phone, o.contact_name) == (site.id, '0908111222', 'Chị Hoa')
    log = db.scalar(select(AuditLog).where(AuditLog.action == 'sales_order.delivery_info'))
    assert log.before['recipient_phone'] == '' and log.after['delivery_site_id'] == site.id
    # Chỉ đổi SĐT cũng lưu; gửi lại y hệt thì không tăng phiên bản.
    o = sales_orders.change_delivery_info(db, s, o.id, o.version, 'Chị Hoa', site.address, 'Gọi trước', SalesOrderShipTo(recipient_phone='0908999000'))
    v = o.version
    o = sales_orders.change_delivery_info(db, s, o.id, o.version, 'Chị Hoa', site.address, 'Gọi trước',
                                          SalesOrderShipTo(delivery_site_id=site.id, recipient_phone='0908999000'))
    assert o.recipient_phone == '0908999000' and o.version == v
    # Địa điểm ngừng dùng sau khi gắn: lưu lại khung không bị chặn.
    site.active = False; db.commit()
    o = sales_orders.change_delivery_info(db, s, o.id, o.version, 'Chị Hoa', site.address, 'Đổi ghi chú',
                                          SalesOrderShipTo(delivery_site_id=site.id, recipient_phone='0908999000'))
    assert o.note == 'Đổi ghi chú' and o.delivery_site_id == site.id


def test_change_customer_clears_site_and_phone(db, people):
    s = people['sales']
    db.add(Customer(code='KTD-000002', name='Khác', address='1 Lê Lợi', search_text='khac')); db.commit()
    site = _site(db, s)
    o = sales_orders.create(db, s, body(delivery_site_id=site.id, recipient_phone='0908111222'))
    o = sales_orders.change_customer(db, s, o.id, o.version, 'KTD-000002')
    assert (o.delivery_site_id, o.recipient_phone, o.delivery_address) == (None, '', '1 Lê Lợi')


def test_web_new_order_save_new_site_and_box(client, db, stocked):
    s = stocked['sales']
    site = _site(db, s)
    service_login(client, s)
    box = client.get('/don-ban/giao-toi?customer_code=KTD-000001').text
    assert 'data-ship-to' in box and 'Kho Bình Tân' in box and '+ Địa chỉ khác' in box and 'data-phone="0908111222"' in box
    html = client.get('/don-ban/moi?khach=KTD-000001').text
    assert 'name="recipient_phone"' in html
    data = dict(csrf=csrf_of(html), customer_code='KTD-000001', contact_name='Anh Hùng', delivery_address='88 Lê Văn Việt, Thủ Đức',
                note='', promised_date='', version='', fulfillment='THO_GIAO', payment_term='TRA_NGAY', due_days='30',
                delivery_site_id='NEW', save_site='1', site_name='Công trình Thủ Đức', recipient_phone='0912 345 678',
                product_code='TD-0001', description='', qty='1', unit='hộp', unit_price='350.000', kind_0='HANG', warehouse_0='K58', vat_0='10')
    r = client.post('/don-ban/moi', data=data, follow_redirects=False)
    assert r.status_code == 303, r.text[:3000]
    o = db.scalar(select(SalesOrder))
    new_site = db.get(CustomerSite, o.delivery_site_id)
    assert new_site.name == 'Công trình Thủ Đức' and o.recipient_phone == '0912 345 678' and new_site.id != site.id
    page = client.get(f'/don-ban/{o.id}').text
    assert 'Công trình Thủ Đức' in page


def test_print_and_delivery_screen_show_site_and_recipient_phone(client, db, stocked):
    s = stocked['sales']
    site = _site(db, s)
    o = sales_orders.create(db, s, body(fulfillment='THO_GIAO', delivery_site_id=site.id, delivery_address=site.address,
                                        contact_name='Chị Hoa', recipient_phone='0908 111 222'))
    sales_orders.confirm(db, s, o.id, o.version)
    service_login(client, s)
    out = client.get(f'/don-ban/{o.id}/xuat-kho/in').text
    assert 'Kho Bình Tân' in out and '58 Mã Lò' in out and '45 Đường số 7' in out and '0908 111 222' in out
    gd = client.get(f'/giao-don/{o.id}/in')
    assert gd.status_code == 200 and 'Kho Bình Tân' in gd.text and 'Địa chỉ khách' in gd.text and '0908 111 222' in gd.text
    screen = client.get(f'/giao-don/{o.id}').text
    assert 'Tới: Kho Bình Tân' in screen and 'tel:0908111222' in screen
