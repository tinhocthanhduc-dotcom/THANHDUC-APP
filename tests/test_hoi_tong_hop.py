"""Giám đốc hỏi câu tổng hợp qua Zalo, app tự tính, không cần ONE (app/hoi_tong_hop.py, TUẤN 30/12/2026)."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app import hoi_tong_hop as th, one_hoi
from app.config import get_settings
from app.models import (Customer, CustomerOpeningDebt, Equipment, RepairQuoteVersion, SalesOrder, ServiceStep, ServiceTicket, StockDoc,
                        StockLedger, StockMinLevel, Supplier, SupplierOpeningDebt, TeamTask)
from test_one_hoi import ask
from test_zalo_tro_ly import call, last_log, say, shop, zalo  # noqa: F401 - fixture

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=th.TZ)


@pytest.fixture(autouse=True)
def khong_co_one(monkeypatch):
    monkeypatch.setattr(get_settings(), 'one_outbox_key', '')
    monkeypatch.setattr(th, '_now', lambda: NOW)


@pytest.fixture
def seeded(db, shop):  # noqa: F811
    gd = shop['director']
    old = NOW - timedelta(days=60)
    db.add_all([Customer(code='KTD-000003', name='Khách quen B', search_text='khach quen b'), Supplier(code='NCC-01', name='Mực Sài Gòn')])
    db.flush()
    db.add(CustomerOpeningDebt(number='NDK-1', customer_code='KTD-000001', amount=5000000, as_of=date(2026, 10, 1), created_by=gd.id))
    db.add(SupplierOpeningDebt(supplier_code='NCC-01', amount=7000000, as_of=date(2026, 10, 1), created_by=gd.id))
    for n in (1, 2):
        db.add(SalesOrder(number=f'DB-{n}', customer_code='KTD-000003', status='DA_GIAO', subtotal=100, vat_total=0, total=100, receivable=0,
                          confirmed_at=old - timedelta(days=n), confirmed_by=gd.id, created_by=gd.id))
    db.add(SalesOrder(number='DB-3', customer_code='KTD-000001', status='DA_GIAO', subtotal=100, vat_total=0, total=100, receivable=0,
                      confirmed_at=old, confirmed_by=gd.id, created_by=gd.id))     # mới mua một lần: chưa phải khách quen
    db.add(StockMinLevel(warehouse_code='58', product_code='TD-0142', min_qty=9, updated_by=gd.id))
    doc = StockDoc(number='PN-1', kind='PN', warehouse_code='58', doc_date=date(2026, 1, 5), status='DA_GHI', created_by=gd.id)
    may = ServiceTicket(number='DV-1', customer_code='KTD-000001', kind='MANG_VE', symptom='kẹt', status='TAM_DUNG', hold_reason='SUA_XONG_CHO_TRA', assignee_id=gd.id, created_by=gd.id)
    bao = ServiceTicket(number='DV-2', customer_code='KTD-000003', kind='MANG_VE', symptom='kẹt', status='TAM_DUNG', hold_reason='CHO_SUA_XUONG', assignee_id=gd.id, created_by=gd.id)
    db.add_all([doc, may, bao])
    db.flush()
    db.add_all([
        StockLedger(warehouse_code='58', product_code='TD-0142', doc_id=doc.id, line_no=1, qty_in=Decimal(8), unit_cost=600000, amount=4800000,
                    balance_qty=Decimal(8), balance_value=4800000),
        ServiceStep(ticket_id=may.id, action='repair_done', to_status='TAM_DUNG', actor_id=gd.id, at=NOW - timedelta(days=6)),
        RepairQuoteVersion(ticket_id=bao.id, no=1, token='t1', snapshot=dict(chosen=dict(total=790000)), valid_until=date(2026, 12, 31),
                           sent_at=NOW - timedelta(days=4), created_by=gd.id),
        Equipment(customer_code='KTD-000001', serial='SN-THU-1', model_name='Máy in 2900', warranty_until=date(2027, 1, 5), created_by=gd.id)])
    db.commit()
    return shop


@pytest.mark.parametrize('topic', list(th.TOPICS))
def test_chua_co_so_lieu_van_tra_loi(db, shop, topic):  # noqa: F811
    text = th.answer(db, shop['director'], topic)
    assert text.startswith(('Không', 'Công ty không', 'Trưởng nhóm')) and 'None' not in text


@pytest.mark.parametrize(('topic', 'words'), [
    ('no_nhieu_nhat', ['1 khách đang nợ', 'Công ty An Phú: 5.000.000 đ', '/cong-no-khach-hang']),
    ('no_nha_cung_cap', ['Mực Sài Gòn: 7.000.000 đ', '/cong-no-ncc']),
    ('khach_lau_khong_mua', ['1 khách từng mua', 'Khách quen B: 61 ngày, từng mua 2 lần']),
    ('can_nhap_hang', ['1 mã', 'TD-0142', 'còn 8, tối thiểu 9 (kho 58)']),
    ('hang_ton_lau', ['1 mã', 'TD-0142', 'còn 8 (kho 58)']),
    ('bao_gia_sua_cho_khach', ['DV-2 Khách quen B: chờ 4 ngày, 790.000 đ']),
    ('may_cho_tra', ['1 máy', 'DV-1 Công ty An Phú: 6 ngày']),
    ('sap_het_bao_hanh', ['1 khách', 'Công ty An Phú: 1 máy, sớm nhất'])])
def test_dung_so(db, seeded, topic, words):
    text = th.answer(db, seeded['director'], topic)
    assert all(w in text for w in words), text
    assert '600.000' not in text and '4.800.000' not in text       # không lộ giá vốn


def test_viec_qua_han(db, shop, monkeypatch):  # noqa: F811
    from app import truong_nhom
    monkeypatch.setattr(truong_nhom, 'active', lambda s: object())
    who = shop['sales']
    db.add_all([TeamTask(item_key='web_requests', ref='1', number='q-1', title='Khách web', owner_id=who.id, due_at=NOW - timedelta(hours=3)),
                TeamTask(item_key='web_requests', ref='2', number='q-2', title='Chưa tới hạn', owner_id=who.id, due_at=NOW + timedelta(hours=3))])
    db.commit()
    text = th.answer(db, shop['director'], 'viec_qua_han')
    assert text.startswith('1 việc quá hạn') and 'q-1 Khách web' in text and who.full_name in text


def test_danh_sach_dai_chi_10_dong():
    text = th._text('Đầu:', [(f'K{i}', '1') for i in range(13)], '/x')
    assert '10. K9' in text and '11.' not in text and 'còn 3 dòng nữa' in text


def test_giam_doc_hoi_khi_khong_co_one(client, db, seeded, zalo):  # noqa: F811
    said = ask(client, db, zalo, seeded['director'], [call('tong_hop', chu_de='no_nhieu_nhat'), say('XONG')])
    assert said == th.answer(db, seeded['director'], 'no_nhieu_nhat') and '5.000.000 đ' in said
    assert 'hoi_one' not in zalo['ai'][0]['tools'] and '5.000.000' not in str(zalo['ai'])
    assert last_log(db).tools[0]['ra'] == 'App tự tính, gửi nguyên văn' and last_log(db).result == 'TRA_LOI'


@pytest.mark.parametrize('role', ['sales', 'technician', 'finance'])
def test_nguoi_khac_khong_co(client, db, shop, zalo, role):  # noqa: F811
    ask(client, db, zalo, shop[role], [call('tong_hop', chu_de='no_nhieu_nhat'), say('Em không xem được.')])
    assert 'tong_hop' not in zalo['ai'][0]['tools'] and 'tong_hop' not in zalo['ai'][0]['messages'][0]['content']


def test_gioi_han_va_chu_de_la(db, shop):  # noqa: F811
    out = []
    run = th.handler(db, shop['director'], out.append, out)
    assert 'Chủ đề chưa có' in run(dict(chu_de='luong'))['loi']
    assert ['loi' in run(dict(chu_de='can_nhap_hang')) for _ in range(4)] == [False, False, False, True]
    assert len(out) == 1 and one_hoi.DONE
