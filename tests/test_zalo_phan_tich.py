"""Trợ lý Zalo · phân tích tự do (TUẤN duyệt 27/12/2026): so kỳ, xếp hạng, quyền theo vai trò, chỉ đọc."""
import json
from datetime import date, datetime

import pytest

from app import zalo_phan_tich as pt
from app.models import (Customer, Product, SalesDelivery, SalesDeliveryLine, SalesOrder, SalesOrderLine, ServiceStep,
                        ServiceTicket, StockBalance, Warehouse, ZaloTroLy)
from test_zalo_tin_nhan import H, event
from test_zalo_tro_ly import call, last_log, linked, say, texts, zalo  # noqa: F401 - fixture


def at(s):
    return datetime.fromisoformat(s + '+07:00')


@pytest.fixture
def ppl(db, make_user):
    p = {r: make_user('pt.' + r, r) for r in ('technician', 'sales', 'director', 'finance', 'dispatcher', 'warehouse')}
    p['sales2'] = make_user('pt.sales2', 'sales')
    p['technician'].full_name = 'Đoàn Cảnh Phong'
    db.add_all([Customer(code='KTD-000001', name='Công ty An Phú'), Customer(code='KTD-000002', name='Công ty Bình Minh'),
                Warehouse(code='58', name='Kho 58'),
                Product(code='TD-0001', name='Máy in HP M404dn', group_name='Máy in mới', unit='cái'),
                Product(code='TD-0002', name='Hộp mực 12A', group_name='Mực', unit='hộp'),
                Product(code='TD-0003', name='Máy in cũ Canon', group_name='Máy in cũ', unit='cái')])
    db.commit()
    return p


_n = [0]


def sale(db, who, when, code, qty, amount, customer='KTD-000001'):
    _n[0] += 1
    n = _n[0]
    o = SalesOrder(number=f'DB-26-{n:05}', customer_code=customer, created_by=who.id, status='DA_GIAO', created_at=at(when),
                   confirmed_at=at(when), confirmed_by=who.id, delivered_at=at(when), delivered_by=who.id,
                   subtotal=amount, vat_total=0, total=amount, receivable=amount)
    o.lines = [SalesOrderLine(line_no=1, kind='HANG', product_code=code, description=code, qty=qty, unit='cái',
                              unit_price=amount // qty, vat_rate=0, amount=amount, vat_amount=0)]
    db.add(o)
    db.flush()
    db.add(SalesDelivery(number=f'GH-26-{n:05}', order_id=o.id, delivered_at=at(when), delivered_by=who.id, subtotal=amount,
                         vat_total=0, total=amount, status='DA_GIAO',
                         lines=[SalesDeliveryLine(order_id=o.id, order_line_no=1, qty=qty, amount=amount, vat_amount=0)]))
    db.commit()


def done_ticket(db, p, number, created, done, kind='SUA_TAI_CHO', who='technician', subtotal=300000, **kw):
    t = ServiceTicket(number=number, customer_code='KTD-000001', kind=kind, symptom='Kẹt giấy', status='HOAN_THANH',
                      assignee_id=p[who].id if who else None, created_by=p['dispatcher'].id, created_at=at(created),
                      billing='THU_TIEN', subtotal=subtotal, vat_total=0, total=subtotal, receivable=subtotal, priced_at=at(done), **kw)
    db.add(t)
    db.flush()
    db.add(ServiceStep(ticket_id=t.id, action='transition', to_status='HOAN_THANH', actor_id=p['technician'].id, at=at(done)))
    db.commit()
    return t


def names(user, db):
    return [t['function']['name'] for t in pt.build(db, user)[0]]


def test_cong_cu_theo_vai_tro(db, ppl):
    assert names(ppl['director'], db) == ['phan_tich_doanh_thu', 'phan_tich_phieu', 'phan_tich_hang']
    assert names(ppl['finance'], db) == ['phan_tich_doanh_thu', 'phan_tich_phieu', 'phan_tich_hang']
    assert names(ppl['sales'], db) == ['phan_tich_doanh_thu', 'phan_tich_hang']
    assert names(ppl['dispatcher'], db) == ['phan_tich_phieu']
    assert names(ppl['warehouse'], db) == ['phan_tich_phieu', 'phan_tich_hang']
    assert names(ppl['technician'], db) == ['phan_tich_phieu']
    assert pt.rights(ppl['director'])['profit'] and not pt.rights(ppl['sales'])['profit']


def test_ky_va_ky_so_sanh():
    today = date(2026, 12, 27)
    assert pt.parse_period('thang_nay', today)[:2] == (date(2026, 12, 1), today)
    assert pt.parse_period('tuan_truoc', today)[:2] == (date(2026, 12, 14), date(2026, 12, 20))
    assert pt.parse_period('2026-11', today)[:2] == (date(2026, 11, 1), date(2026, 11, 30))
    assert pt.parse_period('2026-12', today)[:2] == (date(2026, 12, 1), today)
    assert pt.parse_period('2026-10-05..2026-10-09', today)[:2] == (date(2026, 10, 5), date(2026, 10, 9))
    assert pt.parse_period('2026-13', today) is None and pt.parse_period('2025-01-01..2026-12-01', today) is None
    # tháng đang chạy: cùng ngày tháng trước; tháng đủ: cả tháng trước; 31/3 → 28/2
    assert pt.compare_period(date(2026, 12, 1), date(2026, 12, 27), 'tu_dong')[:2] == (date(2026, 11, 1), date(2026, 11, 27))
    assert pt.compare_period(date(2026, 11, 1), date(2026, 11, 30), 'tu_dong')[:2] == (date(2026, 10, 1), date(2026, 10, 31))
    assert pt.compare_period(date(2026, 3, 1), date(2026, 3, 31), 'tu_dong')[:2] == (date(2026, 2, 1), date(2026, 2, 28))
    assert pt.compare_period(date(2026, 12, 21), date(2026, 12, 27), 'tu_dong')[:2] == (date(2026, 12, 14), date(2026, 12, 20))
    assert pt.compare_period(date(2026, 12, 1), date(2026, 12, 27), 'cung_ky_nam_truoc')[:2] == (date(2025, 12, 1), date(2025, 12, 27))
    assert pt.compare_period(date(2026, 12, 1), date(2026, 12, 27), 'khong') is None


def test_doanh_thu_so_ky_theo_loai_nhom_khach(db, ppl):
    s = ppl['sales']
    sale(db, s, '2026-10-05T10:00', 'TD-0001', 2, 10_000_000)
    sale(db, s, '2026-10-06T10:00', 'TD-0002', 5, 2_000_000, customer='KTD-000002')
    sale(db, s, '2026-11-05T10:00', 'TD-0001', 1, 5_000_000)
    sale(db, ppl['sales2'], '2026-11-06T10:00', 'TD-0002', 10, 4_000_000, customer='KTD-000002')
    sale(db, s, '2026-11-30T23:30', 'TD-0003', 1, 3_000_000)  # 23:30 giờ VN vẫn là ngày 30/11
    done_ticket(db, ppl, 'DV-1', '2026-11-02T08:00', '2026-11-02T11:00', subtotal=500_000)
    done_ticket(db, ppl, 'DV-2', '2026-10-02T08:00', '2026-10-02T09:00', kind='MUC_DINH_KY', subtotal=200_000)
    r = pt.rights(ppl['finance'])
    out = pt.tool_money(db, ppl['finance'], r, '2026-11', 'tu_dong', 'loai')
    assert (out['tu'], out['den'], out['so_voi_tu'], out['so_voi_den']) == ('01/11/2026', '30/11/2026', '01/10/2026', '31/10/2026')
    assert out['tong'] == dict(ky_nay=12_500_000, ky_so_sanh=12_200_000, chenh=300_000, phan_tram=2.5)
    assert out['so_chung_tu'] == dict(ky_nay=4, ky_so_sanh=3)
    rows = {x['ten']: x for x in out['lon_nhat_ky_nay']}
    assert rows['Bán hàng']['ky_nay_tien'] == 12_000_000 and rows['Sửa tại chỗ']['ky_nay_tien'] == 500_000
    assert [x['ten'] for x in out['giam_nhieu_nhat']] == ['Mực định kỳ'] and out['giam_nhieu_nhat'][0]['chenh'] == -200_000
    assert 'lai_gop' in out and out['lai_gop']['ky_nay']['doanh_thu'] == 12_000_000  # lãi gộp: dịch vụ theo dòng phiếu (test không có dòng)
    by_group = pt.tool_money(db, ppl['finance'], r, '2026-11', 'tu_dong', 'nhom_hang')
    down = {x['ten']: x['chenh'] for x in by_group['giam_nhieu_nhat']}
    up = {x['ten']: x['chenh'] for x in by_group['tang_nhieu_nhat']}
    assert down['Máy in mới'] == -5_000_000 and up['Mực'] == 2_000_000 and up['Máy in cũ'] == 3_000_000
    assert up['Dịch vụ · Sửa tại chỗ'] == 500_000
    by_customer = pt.tool_money(db, ppl['finance'], r, '2026-11', 'khong', 'khach')
    assert 'ky_so_sanh' not in json.dumps(by_customer['tong']) or by_customer['tong']['ky_so_sanh'] is None
    assert {x['ten'] for x in by_customer['lon_nhat_ky_nay']} == {'Công ty An Phú', 'Công ty Bình Minh'}
    staff = pt.tool_money(db, ppl['director'], pt.rights(ppl['director']), '2026-11', 'tu_dong', 'nhan_vien')
    assert {x['ten'] for x in staff['lon_nhat_ky_nay']} >= {ppl['sales'].full_name, ppl['sales2'].full_name, 'Đoàn Cảnh Phong'}


def test_kinh_doanh_chi_don_cua_minh_khong_lai_khong_dich_vu(db, ppl):
    sale(db, ppl['sales'], '2026-11-05T10:00', 'TD-0001', 1, 5_000_000)
    sale(db, ppl['sales2'], '2026-11-06T10:00', 'TD-0002', 10, 4_000_000)
    done_ticket(db, ppl, 'DV-1', '2026-11-02T08:00', '2026-11-02T11:00', subtotal=500_000)
    r = pt.rights(ppl['sales'])
    out = pt.tool_money(db, ppl['sales'], r, '2026-11', 'tu_dong', 'loai')
    assert out['tong']['ky_nay'] == 5_000_000 and 'lai_gop' not in out and 'của tôi' in out['pham_vi']
    assert 'loi' in pt.tool_money(db, ppl['sales'], r, '2026-11', 'tu_dong', 'nhan_vien')
    assert 'loi' in pt.tool_money(db, ppl['technician'], pt.rights(ppl['technician']), '2026-11', '', 'loai')
    assert 'loi' in pt.tool_money(db, ppl['finance'], pt.rights(ppl['finance']), 'tháng gì đó', '', 'loai')


def test_phieu_theo_tho_va_tho_chi_xem_cua_minh(db, ppl):
    p = ppl
    p['binh'] = p['dispatcher']  # người khác cũng làm phiếu
    first = done_ticket(db, p, 'DV-1', '2026-11-02T08:00', '2026-11-02T10:00')
    done_ticket(db, p, 'DV-2', '2026-11-03T08:00', '2026-11-03T12:00')
    done_ticket(db, p, 'DV-3', '2026-11-04T08:00', '2026-11-04T09:00', who='binh')
    done_ticket(db, p, 'DV-4', '2026-10-04T08:00', '2026-10-04T09:00')
    db.add(ServiceTicket(number='DV-5', customer_code='KTD-000001', kind='BAO_HANH', symptom='Kẹt lại', status='MOI',
                         created_by=p['dispatcher'].id, warranty_of_id=first.id, warranty_basis='PHIEU_TRUOC'))
    db.commit()
    out = pt.tool_tickets(db, p['dispatcher'], pt.rights(p['dispatcher']), '2026-11', 'tu_dong', 'tho')
    rows = {x['ten']: x for x in out['chi_tiet']}
    phong = rows['Đoàn Cảnh Phong']
    assert (phong['phieu_xong'], phong['phieu_xong_ky_so_sanh'], phong['khach_bao_lai']) == (2, 1, 1)
    assert phong['gio_xu_ly_trung_vi'] == 4.0  # 2 giờ và 4 giờ → phần tử giữa
    assert out['tong_phieu_xong'] == dict(ky_nay=3, ky_so_sanh=1, phan_tram=200.0)
    assert out['dang_mo_hien_tai']['phieu'] == 1
    mine = pt.tool_tickets(db, p['technician'], pt.rights(p['technician']), '2026-11', 'tu_dong', 'tho')
    assert mine['theo'] == 'loại phiếu' and mine['tong_phieu_xong']['ky_nay'] == 2 and mine['pham_vi'] == 'phiếu của tôi'
    assert 'loi' in pt.tool_tickets(db, p['sales'], pt.rights(p['sales']), '2026-11', '', 'tho')


def test_hang_ban_so_luong_va_ban_cham(db, ppl):
    sale(db, ppl['sales'], '2026-10-05T10:00', 'TD-0002', 4, 800_000)
    sale(db, ppl['sales'], '2026-11-05T10:00', 'TD-0002', 10, 2_000_000)
    sale(db, ppl['sales'], '2026-11-06T10:00', 'TD-0001', 1, 5_000_000)
    db.add_all([StockBalance(warehouse_code='58', product_code='TD-0003', qty=3, value=0, avg_cost=0),
                StockBalance(warehouse_code='58', product_code='TD-0002', qty=20, value=0, avg_cost=0)])
    db.commit()
    r = pt.rights(ppl['warehouse'])
    out = pt.tool_goods(db, ppl['warehouse'], r, '2026-11', 'tu_dong', 'ma_hang')
    assert out['tong'] == dict(ky_nay=11, ky_so_sanh=4)
    assert out['tang_nhieu_nhat'][0]['ten'] == 'TD-0002 Hộp mực 12A' and out['tang_nhieu_nhat'][0]['chenh'] == 6
    assert 'tien' not in json.dumps(out)
    slow = pt.tool_goods(db, ppl['warehouse'], r, '2026-11', '', 'nhom_hang', ban_cham=True)
    assert [x['ma'] for x in slow['ket_qua']] == ['TD-0003']
    assert 'loi' in pt.tool_goods(db, ppl['technician'], pt.rights(ppl['technician']), '2026-11', '', 'ma_hang')


def test_qua_zalo_giam_doc_hoi_phan_tich(client, db, ppl, zalo):
    db.add(ZaloTroLy(id=1, enabled=True, draft_user_id=ppl['sales'].id))
    db.commit()
    sale(db, ppl['sales'], '2026-11-05T10:00', 'TD-0001', 1, 5_000_000)
    linked(client, db, user=ppl['director'])
    zalo['script'] = [call('phan_tich_doanh_thu', ky='2026-11', so_voi='tu_dong', theo='loai'),
                      call('phan_tich_doanh_thu', ky='2026-11', so_voi='tu_dong', theo='nhom_hang'),
                      say('Tháng 11 doanh thu 5.000.000đ, tăng do máy in mới.')]
    client.post('/zalo/webhook', json=event(mid='m1', text='Tháng 11 so tháng 10 thế nào'), headers=H)
    first = zalo['ai'][0]
    assert {'phan_tich_doanh_thu', 'phan_tich_phieu', 'phan_tich_hang'} <= set(first['tools'])
    system = first['messages'][0]['content']
    assert 'phân tích tự do' in system and 'Giá vốn, lãi chỉ nói số tổng' in system
    log = last_log(db)
    assert [t['ten'] for t in log.tools] == ['phan_tich_doanh_thu', 'phan_tich_doanh_thu'] and log.result == 'TRA_LOI'
    assert json.loads(zalo['ai'][1]['messages'][-1]['content'])['tong']['ky_nay'] == 5_000_000
    assert texts(zalo)[-1].startswith('Tháng 11 doanh thu')


def test_qua_zalo_tho_khong_thay_doanh_thu(client, db, ppl, zalo):
    db.add(ZaloTroLy(id=1, enabled=True, draft_user_id=ppl['sales'].id))
    db.commit()
    linked(client, db, user=ppl['technician'])
    zalo['script'] = [call('phan_tich_doanh_thu', ky='thang_nay', so_voi='tu_dong', theo='loai'), say('Em không xem được doanh thu.')]
    client.post('/zalo/webhook', json=event(mid='m1', text='Doanh thu tháng này'), headers=H)
    assert 'phan_tich_doanh_thu' not in zalo['ai'][0]['tools'] and 'phan_tich_phieu' in zalo['ai'][0]['tools']
    assert 'Không bao giờ nói giá vốn, lãi' in zalo['ai'][0]['messages'][0]['content']
    assert json.loads(zalo['ai'][1]['messages'][-1]['content']) == dict(loi='Không có công cụ này.')
