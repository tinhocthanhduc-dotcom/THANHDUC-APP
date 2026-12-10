# Vá 2 chỗ hở khung Giao nhận đơn bán (TUẤN 10/12/2026):
# 1) Khách lấy sau phải có ngày hẹn khi chốt; đơn cũ trống ngày được nhắc sau 3 ngày.
# 2) Đổi khỏi Thợ giao: thợ còn giữ hàng thì chặn; chưa giữ thì tự thu hồi thợ.
from datetime import timedelta

from sqlalchemy import select

from app import my_work, sales_orders
from app import technician_deliveries as svc
from app.models import AuditLog
from app.schemas import SalesOrderIn, SalesOrderOptions
from app.web.lists import _today
from test_stock_reservations import people, purchase_people, order, holds, fail
from test_technician_deliveries import setup, assigned, move

LINE = [dict(kind='HANG', product_code='TD-0001', warehouse_code='K58', qty=1, unit_price=200, vat_rate=0)]


def pickup_ids(db, user):
    return [r['id'] for r in my_work.filtered(db, user, 'orders_pickup_late')['rows']]


def test_khach_lay_sau_bat_buoc_ngay_hen_khi_chot(db, setup):
    p = setup
    o = sales_orders.create(db, p['sales'], SalesOrderIn(customer_code='KTD-000001', fulfillment='KHACH_LAY_SAU', lines=LINE))
    assert o.status == 'NHAP'  # nháp vẫn để trống ngày được
    fail('PROMISED_DATE_REQUIRED', sales_orders.confirm, db, p['sales'], o.id, o.version, below_cost_reason='thử')
    o = sales_orders.set_promised_date(db, p['sales'], o.id, _today() + timedelta(days=2), o.version)
    o = sales_orders.confirm(db, p['sales'], o.id, o.version, below_cost_reason='thử')
    assert o.status == 'DA_CHOT'
    # Đơn đã chốt không được xóa ngày hẹn.
    fail('PROMISED_DATE_REQUIRED', sales_orders.set_promised_date, db, p['sales'], o.id, None, o.version)


def test_doi_sang_khach_lay_sau_sau_chot_can_ngay_hen(db, setup):
    p = setup
    o = order(db, p, 1)
    fail('PROMISED_DATE_REQUIRED', sales_orders.change_options, db, p['sales'], o.id,
         SalesOrderOptions(version=o.version, fulfillment='KHACH_LAY_SAU'))
    db.refresh(o)
    assert o.fulfillment == 'TAI_QUAY'
    o = sales_orders.set_promised_date(db, p['sales'], o.id, _today(), o.version)
    o = sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='KHACH_LAY_SAU'))
    assert o.fulfillment == 'KHACH_LAY_SAU'
    # Đổi khỏi Khách lấy sau thì xóa ngày hẹn được.
    o = sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='TAI_QUAY'))
    o = sales_orders.set_promised_date(db, p['sales'], o.id, None, o.version)
    assert o.promised_date is None


def test_don_cu_trong_ngay_hen_duoc_nhac_sau_3_ngay(db, setup):
    p = setup
    o = order(db, p, 1)
    o = sales_orders.set_promised_date(db, p['sales'], o.id, _today(), o.version)
    o = sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='KHACH_LAY_SAU'))
    # Giả lập đơn cũ (trước bản vá) trống ngày hẹn.
    o.promised_date = None
    o.confirmed_at = my_work._now() - timedelta(days=2)  # giờ app (test có thể đóng băng)
    db.commit()
    assert o.id not in pickup_ids(db, p['sales'])
    o.confirmed_at = my_work._now() - timedelta(days=4)
    db.commit()
    assert o.id in pickup_ids(db, p['sales']) and o.id in pickup_ids(db, p['warehouse'])


def test_doi_khoi_tho_giao_chua_nhan_hang_tu_thu_hoi_tho(db, setup):
    p = setup
    o = assigned(db, p, 4)
    assert o.delivery_assignee_id == p['technician'].id
    o = sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='TAI_QUAY'))
    assert o.fulfillment == 'TAI_QUAY' and o.delivery_assignee_id is None and o.delivery_assigned_at is None
    log = db.scalar(select(AuditLog).where(AuditLog.entity == 'sales_order', AuditLog.entity_id == str(o.id))
                    .order_by(AuditLog.id.desc()).limit(1))
    assert log.before['delivery_assignee_id'] == p['technician'].id and log.after['delivery_assignee_id'] is None
    # Kho giao được ngay, không còn TECH_DELIVERY_REQUIRED.
    o = sales_orders.deliver(db, p['warehouse'], o.id, o.version)
    assert o.status == 'DA_GIAO'


def test_doi_khoi_tho_giao_khi_tho_giu_hang_bi_chan(db, setup):
    p = setup
    o = assigned(db, p, 4)
    move(db, p, o, 4)
    assert [r.warehouse_code for r in holds(db, o)] == ['K501']
    fail('TECH_HOLDS_STOCK', sales_orders.change_options, db, p['sales'], o.id,
         SalesOrderOptions(version=o.version, fulfillment='TAI_QUAY'))
    db.refresh(o)
    assert o.fulfillment == 'THO_GIAO' and o.delivery_assignee_id == p['technician'].id
    # Thợ trả hàng về kho rồi thì đổi được.
    move(db, p, o, 4, 'return')
    db.refresh(o)
    o = sales_orders.change_options(db, p['sales'], o.id, SalesOrderOptions(version=o.version, fulfillment='VAN_CHUYEN'))
    assert o.fulfillment == 'VAN_CHUYEN' and o.delivery_assignee_id is None
    assert [r.warehouse_code for r in holds(db, o)] == ['K58']
