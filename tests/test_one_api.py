"""Cổng chỉ đọc /one/v1 cho Office AI ONE (TUẤN 11/12/2026). Nghiệm thu theo tài liệu "Yêu cầu kỹ thuật: API dữ liệu
bán hàng Thành Đức cho ONE": bảo mật, đọc tăng dần, đúng số liệu (so từng dòng với view one_export cũ), không N+1."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event, select, text

from app import ai_agent, finance_reports, one_api
from app.config import get_settings
from app.models import (AuditLog, RepairQuoteVersion, ServiceStep, Customer, CustomerOpeningDebt, CustomerPhone, Product, Quote, QuoteLine, SalesDelivery,
                        SalesDeliveryLine, SalesOrder, SalesOrderLine, SalesReceipt, SalesReturn, ServiceTicket, StockBalance,
                        StockDoc, StockLedger, StockMinLevel, StockReservation, Warehouse)

BASE = ('/meta', '/customers', '/products', '/product-costs', '/quotes', '/orders', '/service-tickets', '/service-jobs',
        '/receipts', '/receivables', '/inventory', '/deleted')
LISTS = BASE[1:]
# Đủ 31 đường: 12 chính + 6 bổ sung + 13 tài chính (tests/test_one_api_more.py kiểm số liệu của 19 đường sau).
PATHS = BASE + ('/staff', '/kpi-targets', '/equipment', '/contracts', '/ink-calls', '/quick-quotes',
                '/suppliers', '/purchase-orders', '/supplier-payments', '/payables', '/funds', '/cash-categories', '/cash-docs',
                '/service-expenses', '/stock-movements', '/pl-monthly', '/day-closings', '/payroll-monthly', '/commissions')
SECRET_KEYS = {'email', 'address', 'delivery_address', 'note', 'contact_name', 'reason', 'cancel_reason', 'phone',
               'phones', 'tax_code', 'symptom', 'created_by', 'assignee_id'}
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=one_api.TZ)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setattr(get_settings(), 'one_api_enabled', True)
    monkeypatch.setattr(get_settings(), 'one_rate_per_min', 1000)


def _data(db, make_user):
    gd = make_user('gd', 'director')
    tho = make_user('tho', 'technician')
    db.add_all([Warehouse(code='58', name='Kho 58', kind='KHO'), Warehouse(code='145', name='Kho 145', kind='KHO'),
                Warehouse(code='T1', name='Kho thợ', kind='THO', holder_id=tho.id), Warehouse(code='LOI', name='Hàng lỗi', kind='LOI'),
                Warehouse(code='CU', name='Kho cũ', kind='KHO', active=False)])
    db.add_all([Product(code='TD-0001', name='Hộp mực 12A', group_name='Hộp mực', unit='hộp', sale_price=300000, warranty_months=0),
                Product(code='TD-0002', name='Máy in cũ', group_name='', unit='cái', sale_price=2500000, track_serial=True,
                        warranty_months=3, active=False),
                Product(code='TD-0099', name='Hàng chạy thử', sale_price=1, is_test=True),
                Product(code='MAY-CU-CARE', name='Máy cũ CARE')])
    db.add_all([Customer(code='KTD-0001', name='Công ty A', kind='CONG_TY', tax_code='0312345678', email='a@a.vn',
                         address='1 Đường A', note='ghi chú riêng', allow_debt=True, credit_limit=5000000, due_days=15),
                Customer(code='KTD-0002', name='Anh B', address='2 Đường B'),
                Customer(code='KTD-0003', name='Khách sẽ gộp'),
                Customer(code='KTD-0009', name='Khách chạy thử', is_test=True)])
    db.flush()
    db.add_all([CustomerPhone(customer_code='KTD-0001', phone='0909000002', is_contact=True),
                CustomerPhone(customer_code='KTD-0001', phone='0909000001'),
                CustomerPhone(customer_code='KTD-0002', phone='0912000000'),
                CustomerPhone(customer_code='KTD-0009', phone='0999999999')])
    db.add_all([StockBalance(warehouse_code='58', product_code='TD-0001', qty=Decimal('10'), value=1200000, avg_cost=120000),
                StockBalance(warehouse_code='145', product_code='TD-0001', qty=Decimal('2.5'), value=310000, avg_cost=124000),
                StockBalance(warehouse_code='CU', product_code='TD-0001', qty=Decimal('1'), value=100000, avg_cost=100000),
                StockBalance(warehouse_code='T1', product_code='TD-0001', qty=Decimal('3'), value=360000, avg_cost=120000),
                StockBalance(warehouse_code='58', product_code='TD-0099', qty=Decimal('1'), value=1, avg_cost=1),
                StockMinLevel(warehouse_code='58', product_code='TD-0001', min_qty=4, updated_by=gd.id)])
    q = Quote(number='BG-26-00001', customer_code='KTD-0001', contact_name='Chị Lan', note='ghi chú bg', status='CHAP_NHAN',
              subtotal=600000, vat_total=48000, total=648000, lead_source='WEB', campaign_code='T12', lead_ref='LEAD-1',
              created_by=gd.id, valid_until=date(2026, 12, 20))
    db.add(q)
    db.flush()
    db.add(QuoteLine(quote_id=q.id, line_no=1, product_code='TD-0001', description='Hộp mực 12A', qty=2, unit='hộp',
                     unit_price=300000, vat_rate=8, amount=600000, vat_amount=48000))
    o = SalesOrder(number='DB-26-00001', customer_code='KTD-0001', quote_id=q.id, status='GIAO_MOT_PHAN', payment_term='CONG_NO',
                   due_days=15, subtotal=700000, vat_total=56000, total=756000, receivable=756000, discount_amount=0,
                   delivery_address='kho khách', contact_name='Chị Lan', note='giao giờ hành chính',
                   lead_source='WEB', campaign_code='T12', lead_ref='LEAD-1', confirmed_at=T0, confirmed_by=gd.id, created_by=gd.id)
    draft = SalesOrder(number='DB-26-00002', customer_code='KTD-0002', status='NHAP', subtotal=100000, vat_total=8000,
                       total=108000, created_by=gd.id)
    test_order = SalesOrder(number='DB-26-00003', customer_code='KTD-0009', status='DA_CHOT', subtotal=1, vat_total=0, total=1,
                            receivable=1, confirmed_at=T0, confirmed_by=gd.id, created_by=gd.id)
    db.add_all([o, draft, test_order])
    db.flush()
    db.add_all([SalesOrderLine(order_id=o.id, line_no=1, kind='HANG', product_code='TD-0001', warehouse_code='58', description='Hộp mực',
                               qty=Decimal('2'), closed_qty=Decimal('0'), unit='hộp', unit_price=300000, vat_rate=8, amount=600000,
                               vat_amount=48000),
                SalesOrderLine(order_id=o.id, line_no=2, kind='KHAC', description='Công lắp', qty=Decimal('1'), unit='lần',
                               unit_price=100000, vat_rate=8, amount=100000, vat_amount=8000),
                SalesOrderLine(order_id=draft.id, line_no=1, kind='HANG', product_code='TD-0001', warehouse_code='58',
                               description='Hộp mực', qty=Decimal('0.5'), unit='hộp', unit_price=200000, vat_rate=8,
                               amount=100000, vat_amount=8000),
                SalesOrderLine(order_id=test_order.id, line_no=1, kind='KHAC', description='x', qty=1, unit='lần', unit_price=1,
                               vat_rate=0, amount=1, vat_amount=0)])
    doc = StockDoc(number='PX-26-00001', kind='PX', warehouse_code='58', doc_date=date(2026, 12, 2), status='DA_GHI', created_by=gd.id)
    db.add(doc)
    db.flush()
    db.add(StockLedger(warehouse_code='58', product_code='TD-0001', doc_id=doc.id, line_no=1, qty_out=Decimal('1'), unit_cost=121000,
                       amount=-121000, balance_qty=Decimal('10'), balance_value=1200000))
    dl = SalesDelivery(number='GH-26-00001', order_id=o.id, delivered_at=T0 + timedelta(days=1), delivered_by=gd.id,
                       subtotal=300000, vat_total=24000, total=324000, note='để ở bảo vệ')
    db.add(dl)
    db.flush()
    db.add(SalesDeliveryLine(delivery_id=dl.id, order_id=o.id, order_line_no=1, qty=Decimal('1'), amount=300000, vat_amount=24000,
                             warehouse_code='58', stock_doc_id=doc.id))
    db.add(SalesReturn(number='TH-26-00001', order_id=o.id, returned_at=T0 + timedelta(days=2), created_by=gd.id, reason='lỗi',
                       subtotal=50000, vat_total=4000, total=54000))
    db.add(StockReservation(order_id=o.id, order_line_id=1, warehouse_code='58', product_code='TD-0001', qty=1, status='GIU',
                            created_by=gd.id))
    t = ServiceTicket(number='DV-26-00001', customer_code='KTD-0002', kind='SUA_TAI_CHO', symptom='kẹt giấy', status='HOAN_THANH',
                      assignee_id=tho.id, billing='THU_TIEN', subtotal=400000, vat_total=32000, total=432000, receivable=432000,
                      priced_at=T0, done_at=T0, created_by=gd.id)
    free = ServiceTicket(number='DV-26-00002', customer_code='KTD-0002', symptom='chưa báo giá', status='MOI', created_by=gd.id)
    db.add_all([t, free])
    od = CustomerOpeningDebt(number='NDK-KTD-0002', customer_code='KTD-0002', amount=900000, as_of=date(2026, 10, 31), created_by=gd.id,
                             note='nợ cũ')
    db.add(od)
    db.flush()
    db.add_all([SalesReceipt(number='BT-26-00001', order_id=o.id, method='CHUYEN_KHOAN', amount=200000, received_at=date(2026, 12, 3),
                             status='DA_XAC_NHAN', reported_by=gd.id, decided_by=gd.id, decided_at=T0, note='ck'),
                SalesReceipt(number='BT-26-00002', ticket_id=t.id, method='TIEN_MAT', amount=100000, received_at=date(2026, 12, 3),
                             reported_by=tho.id, reason='thợ giữ'),
                SalesReceipt(number='BT-26-00003', opening_id=od.id, method='TIEN_MAT', amount=300000, received_at=date(2026, 12, 4),
                             status='DA_XAC_NHAN', reported_by=gd.id, decided_by=gd.id, decided_at=T0)])
    db.commit()
    raw = ai_agent.create_key(db, gd, 'one')
    return gd, {'Authorization': 'Bearer ' + raw}, dict(order=o.id, draft=draft.id, quote=q.id, ticket=t.id, opening=od.id)


def _all(client, h, path, limit=1000, **params):
    items, cursor, pages = [], None, 0
    while True:
        q = dict(params, limit=limit)
        if cursor:
            q['cursor'] = cursor
        r = client.get('/one/v1' + path, headers=h, params=q)
        assert r.status_code == 200, (path, r.text)
        body = r.json()
        items += body['items']
        pages += 1
        cursor = body['next_cursor']
        if not cursor:
            return items, pages


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


# ---------- Bảo mật ----------

def test_khoa_sai_thu_hoi_het_han_tam_dung(client, db, make_user):
    gd, h, _ = _data(db, make_user)
    assert client.get('/one/v1/meta').status_code == 401
    assert client.get('/one/v1/meta', headers={'Authorization': 'Bearer tdai_sai'}).json()['error'] == 'UNAUTHENTICATED'
    assert client.get('/one/v1/meta', headers=h).status_code == 200
    ai_agent.set_paused(db, gd, True, 'one')
    r = client.get('/one/v1/customers', headers=h)
    assert r.status_code == 423 and r.json()['error'] == 'AI_PAUSED'
    ai_agent.set_paused(db, gd, False, 'one')
    db.execute(text("update ai_keys set expires_at = now() - interval '1 minute' where agent = 'one'"))
    db.commit()
    r = client.get('/one/v1/customers', headers=h)
    assert r.status_code == 401 and r.json()['error'] == 'AI_KEY_EXPIRED'
    db.execute(text("update ai_keys set expires_at = null where agent = 'one'"))
    db.commit()
    ai_agent.revoke_key(db, gd, 'one')
    assert client.get('/one/v1/customers', headers=h).status_code == 401


def test_khoa_khac_va_cloudflare_va_chi_get(client, db, make_user):
    gd, h, _ = _data(db, make_user)
    for agent in ('growth-os', 'dot', 'awai', 'n8n'):
        other = {'Authorization': 'Bearer ' + ai_agent.create_key(db, gd, agent)}
        for path in PATHS:
            r = client.get('/one/v1' + path, headers=other)
            assert r.status_code == 403 and r.json()['error'] == 'AI_SCOPE', (agent, path, r.text)
    # Khóa one không mở được cổng khác.
    assert client.get('/marketing/v1/products', headers=h).status_code == 403
    assert client.get('/marketing/v1/email-contacts', headers=h).status_code == 403
    assert client.get('/dot/v1/quyen', headers=h).status_code in (401, 403, 503)
    assert client.get('/n8n/viec-cho', headers=h).status_code in (401, 403, 404)
    for header in ('cf-ray', 'cf-connecting-ip'):
        r = client.get('/one/v1/customers', headers={**h, header: 'x'})
        assert r.status_code == 403 and r.json()['error'] == 'AI_LOCAL_ONLY'
    for path in PATHS:
        for method in ('post', 'put', 'patch', 'delete'):
            assert getattr(client, method)('/one/v1' + path, headers=h).status_code == 405, (method, path)


def test_khoa_khong_co_gia_von(client, db, make_user):
    _, h, _ = _data(db, make_user)
    db.execute(text("update ai_keys set scopes = '{one_read}' where agent = 'one'"))
    db.commit()
    r = client.get('/one/v1/product-costs', headers=h)
    assert r.status_code == 403 and r.json()['error'] == 'AI_SCOPE'
    orders, _ = _all(client, h, '/orders')
    assert all('unit_cost' not in ln for o in orders for ln in o['lines'])
    inv, _ = _all(client, h, '/inventory')
    assert inv and all('avg_cost' not in i and 'value' not in i for i in inv)
    assert 'product_costs' not in client.get('/one/v1/meta', headers=h).json()['counts']


def test_khong_lo_du_lieu_thua_va_hang_khach_thu(client, db, make_user):
    _, h, _ = _data(db, make_user)
    for path in PATHS:
        body = client.get('/one/v1' + path, headers=h).json()
        for k, v in _keys(body):
            assert k not in SECRET_KEYS or (k in ('phones', 'tax_code') and path == '/customers') or (k == 'tax_code' and path == '/suppliers'), (path, k)
        flat = str(body)
        for word in ('a@a.vn', 'Đường', 'ghi chú', 'Chị Lan', 'kho khách', 'kẹt giấy', 'thợ giữ', 'bảo vệ', 'nợ cũ'):
            assert word not in flat, (path, word)
        for test_code in ('KTD-0009', 'TD-0099', '0999999999', 'DB-26-00003'):
            assert test_code not in flat, (path, test_code)
    # SĐT/MST chỉ trong match_keys.
    customers = {c['code']: c for c in _all(client, h, '/customers')[0]}
    a = customers['KTD-0001']
    assert a['match_keys'] == {'phones': ['0909000001', '0909000002'], 'tax_code': '0312345678'}
    for k, v in _keys({kk: vv for kk, vv in a.items() if kk != 'match_keys'}):
        assert '0909' not in str(v)


def test_gioi_han_tan_suat(client, db, make_user, monkeypatch):
    _, h, _ = _data(db, make_user)
    monkeypatch.setattr(get_settings(), 'one_rate_per_min', 3)
    for _ in range(3):
        assert client.get('/one/v1/meta', headers=h).status_code == 200
    r = client.get('/one/v1/meta', headers=h)
    assert r.status_code == 429 and r.json()['error'] == 'ONE_RATE_LIMIT'
    assert 1 <= int(r.headers['Retry-After']) <= 60
    # Giới hạn ngày
    monkeypatch.setattr(get_settings(), 'one_rate_per_min', 1000)
    monkeypatch.setattr(get_settings(), 'one_rate_per_day', 3)  # 3 lần đọc được trước đó; lần bị chặn theo phút không tính ngày
    r = client.get('/one/v1/meta', headers=h)
    assert r.status_code == 429 and r.json()['details']['window'] == 'day'
    assert int(r.headers['Retry-After']) <= 86400


def test_nhat_ky_moi_lan_doc(client, db, make_user):
    _, h, _ = _data(db, make_user)
    for path in PATHS:
        assert client.get('/one/v1' + path, headers=h, params={'limit': 2}).status_code == 200
    logs = list(db.scalars(select(AuditLog).where(AuditLog.action == 'ai.one_read').order_by(AuditLog.id)))
    assert [log.after['path'] for log in logs] == list(PATHS)
    for log in logs:
        assert set(log.after) == {'title', 'path', 'params', 'rows'}
        assert 'KTD-0001' not in str(log.after) and 'Công ty A' not in str(log.after) and '0909' not in str(log.after)
    assert any(r['action'] == 'ai.one_read' for r in ai_agent.listing(db, 'nhat-ky', 0, 20))


def test_cong_tac_tat(client, db, make_user, monkeypatch):
    _, h, _ = _data(db, make_user)
    monkeypatch.setattr(get_settings(), 'one_api_enabled', False)
    for path in PATHS:
        r = client.get('/one/v1' + path, headers=h)
        assert r.status_code == 503 and r.json()['error'] == 'ONE_API_DISABLED'


def test_tham_so_sai(client, db, make_user):
    _, h, _ = _data(db, make_user)
    assert client.get('/one/v1/orders?updated_since=hom-qua', headers=h).json()['error'] == 'BAD_SINCE'
    for bad in ('0', '1001', 'abc'):
        r = client.get('/one/v1/orders', headers=h, params={'limit': bad})
        assert r.status_code == 422 and r.json()['error'] == 'BAD_LIMIT'
    good = client.get('/one/v1/customers?limit=1', headers=h).json()['next_cursor']
    body, sig = good.split('.')
    for bad in ('xyz', good + 'x', body + '.0000000000000000', 'e30.' + sig, one_api.encode_cursor('x')):
        r = client.get('/one/v1/customers', headers=h, params={'cursor': bad})
        assert r.status_code == 422 and r.json()['error'] == 'BAD_CURSOR', bad
    r = client.get('/one/v1/receivables', headers=h, params={'cursor': 'abc.def'})
    assert r.status_code == 422 and r.json()['error'] == 'BAD_CURSOR'


def test_service_jobs_phieu_dang_mo(client, db, make_user):
    gd, h, ids = _data(db, make_user)
    mk = lambda n, **kw: ServiceTicket(number=f'DV-26-1000{n}', customer_code=kw.pop('customer_code', 'KTD-0002'), kind='MANG_VE',
                                       symptom='kẹt giấy', assignee_id=gd.id, created_by=gd.id, **kw)
    cho = mk(1, status='TAM_DUNG', hold_reason='CHO_SUA_XUONG', promised_return_on=date(2026, 12, 9), status_reason='ghi chú riêng')
    xong = mk(2, status='TAM_DUNG', hold_reason='SUA_XONG_CHO_TRA')
    tra = mk(3, status='TAM_DUNG', hold_reason='SUA_XONG_CHO_TRA', declined_at=T0)
    huy, thu = mk(4, status='DA_HUY'), mk(5, status='DA_NHAN', customer_code='KTD-0009')
    db.add_all([cho, xong, tra, huy, thu])
    db.flush()
    snap = dict(chosen=dict(total=790000), items=[dict(name='Chị Lan')])
    db.add_all([RepairQuoteVersion(ticket_id=cho.id, no=1, token='bimat1', status='THAY_THE', snapshot=snap, valid_until=date(2026, 12, 8),
                                   sent_at=T0, created_by=gd.id),
                RepairQuoteVersion(ticket_id=cho.id, no=2, token='bimat2', snapshot=dict(chosen=dict(total=650000)), opened_count=1,
                                   valid_until=date(2026, 12, 10), sent_at=T0 + timedelta(days=1), created_by=gd.id),
                RepairQuoteVersion(ticket_id=xong.id, no=1, token='bimat3', snapshot=snap, valid_until=date(2026, 12, 8),
                                   created_by=gd.id)])  # chưa gửi khách
    for t, action, day in ((xong, 'repair_done', 2), (xong, 'note', 5), (tra, 'quote_decline', 3)):
        db.add(ServiceStep(ticket_id=t.id, action=action, to_status='TAM_DUNG', actor_id=gd.id, at=T0 + timedelta(days=day)))
    db.commit()
    items, _ = _all(client, h, '/service-jobs', limit=1)
    got = {x['number']: x for x in items}
    assert set(got) == {'DV-26-00002', 'DV-26-10001', 'DV-26-10002', 'DV-26-10003'}  # bỏ phiếu xong, hủy, khách thử
    a, b, c = (got[f'DV-26-1000{n}'] for n in (1, 2, 3))
    assert a['quote']['no'] == 2 and a['quote']['total_with_vat'] == 650000 and a['quote']['opened'] is True
    assert a['quote']['valid_until'] == a['promised_return_on'][:8] + '10' and a['ready'] is False and a['ready_since'] is None
    assert b['quote'] is None and b['ready'] and b['repaired'] is True and b['ready_since'].startswith('2026-12-03')
    assert c['repaired'] is False and c['ready_since'].startswith('2026-12-04')
    assert 'bimat' not in str(items) and 'Chị Lan' not in str(items) and 'ghi chú' not in str(items)
    r = client.get('/one/v1/service-jobs', headers=h, params={'cursor': one_api.encode_cursor('x')})
    assert r.status_code == 422 and r.json()['error'] == 'BAD_CURSOR'


# ---------- Đọc tăng dần ----------

def test_doc_het_limit_1_va_1000_cung_tap(client, db, make_user):
    gd, h, _ = _data(db, make_user)
    # Nhiều bản ghi cùng updated_at.
    db.add_all([Customer(code=f'KTD-1{i:03d}', name=f'Khách {i}') for i in range(12)])
    db.commit()
    db.execute(text("update customers set updated_at = '2026-12-05 10:00+07'"))
    db.commit()
    for path in LISTS:
        one, pages = _all(client, h, path, limit=1)
        many, _ = _all(client, h, path, limit=1000)
        ident = (lambda x: x.get('external_id') or x.get('product_external_id'))
        assert [ident(x) for x in one] == [ident(x) for x in many], path
        assert len({ident(x) for x in one}) == len(one), path
        assert pages == len(one) + (0 if len(one) else 1) or pages == len(one), path
    counts = client.get('/one/v1/meta', headers=h).json()['counts']
    for name, path in (('customers', '/customers'), ('products', '/products'), ('product_costs', '/product-costs'),
                       ('quotes', '/quotes'), ('orders', '/orders'), ('service_tickets', '/service-tickets'),
                       ('receipts', '/receipts'), ('receivables', '/receivables'), ('inventory', '/inventory'),
                       ('deleted', '/deleted')):
        assert counts[name] == len(_all(client, h, path)[0]), name


def _clock(db):
    now = db.execute(text('select clock_timestamp()')).scalar_one()
    db.commit()
    return now.isoformat()


def _ids(client, h, path, since):
    return {x.get('external_id') or x.get('product_external_id') for x in _all(client, h, path, updated_since=since)[0]}


def test_sua_con_keo_cha_xuat_hien_lai(client, db, make_user):
    gd, h, ids = _data(db, make_user)
    order, ticket, opening = str(ids['order']), str(ids['ticket']), ids['opening']

    since = _clock(db)
    assert _ids(client, h, '/orders', since) == set()
    db.execute(text('update sales_order_lines set closed_qty = 1 where order_id = :o and line_no = 1'), dict(o=ids['order']))
    db.commit()
    assert _ids(client, h, '/orders', since) == {order}

    since = _clock(db)
    dl = SalesDelivery(number='GH-26-00002', order_id=ids['order'], delivered_at=T0, delivered_by=gd.id, subtotal=1, vat_total=0, total=1)
    db.add(dl)
    db.commit()
    assert _ids(client, h, '/orders', since) == {order}

    since = _clock(db)
    db.execute(text("update sales_receipts set status = 'DA_XAC_NHAN', decided_by = :u, decided_at = now() where ticket_id = :t"),
               dict(u=gd.id, t=ticket))
    db.commit()
    assert _ids(client, h, '/service-tickets', since) == {ticket}
    assert len(_ids(client, h, '/receipts', since)) == 1

    since = _clock(db)
    db.add(CustomerPhone(customer_code='KTD-0002', phone='0933000000'))
    db.commit()
    assert _ids(client, h, '/customers', since) == {'KTD-0002'}

    since = _clock(db)
    db.execute(text("update quote_lines set description = description || ' ' where quote_id = :q"), dict(q=ids['quote']))
    db.commit()
    assert _ids(client, h, '/quotes', since) == {str(ids['quote'])}

    # Sửa bằng SQL tay vẫn đổi updated_at (trigger) ở mọi bảng đọc tăng dần.
    since = _clock(db)
    db.execute(text("update products set name = name || ' ' where code = 'TD-0001'"))
    db.execute(text("update customers set name = name || ' ' where code = 'KTD-0001'"))
    db.execute(text("update customer_opening_debts set note = note || ' ' where id = :i"), dict(i=opening))
    db.execute(text("update stock_balances set value = value + 1 where product_code = 'TD-0001' and warehouse_code = '58'"))
    db.commit()
    assert 'TD-0001' in _ids(client, h, '/products', since)
    assert 'KTD-0001' in _ids(client, h, '/customers', since)
    assert 'TD-0001' in _ids(client, h, '/product-costs', since)
    for table in ('sales_receipts', 'customer_opening_debts', 'service_tickets', 'customer_phones', 'stock_balances'):
        before = db.execute(text(f'select max(updated_at) from {table}')).scalar_one()
        db.execute(text(f"update {table} set updated_at = updated_at - interval '1 day'"))  # đổi thật: trigger đặt now()
        db.commit()
        assert db.execute(text(f'select max(updated_at) from {table}')).scalar_one() > before, table


def test_ban_ghi_bi_xoa_gop_an(client, db, make_user):
    gd, h, ids = _data(db, make_user)
    db.execute(text('delete from sales_receipts where opening_id = :i'), dict(i=ids['opening']))
    db.execute(text('delete from customer_opening_debts where id = :i'), dict(i=ids['opening']))
    db.execute(text("update customers set status = 'DA_GOP', merged_into = 'KTD-0001' where code = 'KTD-0003'"))
    db.execute(text("update products set is_test = true where code = 'TD-0002'"))
    db.execute(text("update customers set is_test = true where code = 'KTD-0002'"))
    # Khách/hàng chạy thử từ trước không ra /deleted.
    db.execute(text("delete from customer_phones where customer_code = 'KTD-0009'"))
    db.execute(text("update sales_order_lines set closed_qty = 0 where order_id in (select id from sales_orders where customer_code='KTD-0009')"))
    db.commit()
    items, _ = _all(client, h, '/deleted')
    got = {(i['entity'], i['external_id'], i['reason'], i['merged_into']) for i in items}
    assert ('receivable', 'DK-NDK-KTD-0002', 'deleted', None) in got
    assert ('customer', 'KTD-0003', 'merged', 'KTD-0001') in got
    assert ('product', 'TD-0002', 'hidden', None) in got
    assert ('customer', 'KTD-0002', 'hidden', None) in got
    assert not any('KTD-0009' in str(i) or 'TD-0099' in str(i) for i in items)
    assert 'KTD-0003' not in {c['code'] for c in _all(client, h, '/customers')[0]}
    # Đọc theo mốc
    since = _clock(db)
    assert _all(client, h, '/deleted', updated_since=since)[0] == []


# ---------- Đúng số liệu ----------

def test_truong_cua_tung_endpoint(client, db, make_user):
    _, h, ids = _data(db, make_user)
    orders = {o['external_id']: o for o in _all(client, h, '/orders')[0]}
    o = orders[str(ids['order'])]
    assert o['status'] == 'partially_delivered' and o['status_raw'] == 'GIAO_MOT_PHAN'
    assert o['subtotal'] == 700000 and o['vat_total'] == 56000 and o['total_with_vat'] == 756000 and o['receivable'] == 756000
    assert o['delivered_net'] == 300000 and o['returned_net'] == 50000 and o['net_revenue'] == 250000
    assert o['quote_external_id'] == str(ids['quote']) and o['lead_ref'] == 'LEAD-1'
    assert o['ordered_at'] == T0.isoformat()
    l1, l2 = o['lines']
    assert l1['external_id'] == f"{ids['order']}:1" and l1['quantity'] == '2' and l1['unit_cost'] == 121000
    assert l2['kind'] == 'KHAC' and l2['unit_cost'] is None and l2['product_external_id'] is None
    d = orders[str(ids['draft'])]
    assert d['status'] == 'draft' and d['lines'][0]['quantity'] == '0.5'

    quotes = _all(client, h, '/quotes', lead_ref='LEAD-1')[0]
    assert [q['external_id'] for q in quotes] == [str(ids['quote'])]
    assert quotes[0]['status'] == 'accepted' and quotes[0]['order_external_id'] == str(ids['order'])
    assert quotes[0]['lines'][0]['line_total'] == 600000 and quotes[0]['valid_until'] == '2026-12-20'
    assert _all(client, h, '/quotes', lead_ref='KHAC')[0] == []
    assert [x['external_id'] for x in _all(client, h, '/orders', lead_ref='LEAD-1')[0]] == [str(ids['order'])]
    assert [x['external_id'] for x in _all(client, h, '/orders', customer_external_id='KTD-0002')[0]] == [str(ids['draft'])]

    tickets = _all(client, h, '/service-tickets')[0]
    assert [t['external_id'] for t in tickets] == [str(ids['ticket'])]  # phiếu chưa có tiền không ra
    assert tickets[0]['status'] == 'completed' and tickets[0]['receivable'] == 432000 and tickets[0]['completed_at']

    receipts = {r['number']: r for r in _all(client, h, '/receipts')[0]}
    assert receipts['BT-26-00001']['source_type'] == 'order' and receipts['BT-26-00001']['method'] == 'bank_transfer'
    assert receipts['BT-26-00002']['status'] == 'pending' and receipts['BT-26-00002']['customer_external_id'] == 'KTD-0002'
    assert receipts['BT-26-00003']['source_external_id'] == 'DK-NDK-KTD-0002'

    costs = {c['product_external_id']: c for c in _all(client, h, '/product-costs')[0]}
    assert costs['TD-0001']['avg_cost'] == round((1200000 + 310000 + 100000) / 13.5)  # mọi kho loại KHO
    assert costs['TD-0002']['avg_cost'] is None and 'MAY-CU-CARE' not in costs

    inv = {i['external_id']: i for i in _all(client, h, '/inventory')[0]}
    assert set(inv) == {'TD-0001@58', 'TD-0001@145', 'TD-0001@T1'}  # kho ngừng dùng không ra
    assert inv['TD-0001@58']['reserved'] == '1' and inv['TD-0001@58']['available'] == '9' and inv['TD-0001@58']['min_level'] == '4'
    assert inv['TD-0001@145']['quantity'] == '2.5' and inv['TD-0001@58']['avg_cost'] == 120000
    assert {i['external_id'] for i in _all(client, h, '/inventory', warehouse_kind='KHO')[0]} == {'TD-0001@58', 'TD-0001@145'}


def test_cong_no_khop_man_cong_no(client, db, make_user):
    gd, h, _ = _data(db, make_user)
    items, _ = _all(client, h, '/receivables')
    totals = finance_reports.debt_totals(db, gd)
    # Màn Công nợ tính cả khách chạy thử (đơn 1đ của KTD-0009); ONE thì không.
    assert sum(i['amount'] - i['paid'] for i in items) == int(totals['remaining']) - 1
    by = {i['external_id']: i for i in items}
    assert by['DB-DB-26-00001']['paid'] == 200000 and by['DB-DB-26-00001']['due_date'] == '2026-12-17'
    assert by['DV-DV-26-00001']['paid'] == 0  # báo thu chờ xác nhận chưa trừ
    assert by['DK-NDK-KTD-0002']['source_type'] == 'opening_debt' and by['DK-NDK-KTD-0002']['amount'] == 900000


ONE_EXPORT_VIEWS = {
    'customers': """select code as external_id, code, name as display_name,
        case kind when 'CONG_TY' then 'cong_ty' else 'ca_nhan' end as segment,
        (select p.phone from customer_phones p where p.customer_code = c.code order by p.is_contact, p.phone limit 1) as phone,
        nullif(tax_code, '') as tax_code
        from customers c where not is_test and status <> 'DA_GOP'""",
    'products': """select code as external_id, code, name, nullif(group_name, '') as category, unit, sale_price as price,
        ((select case when sum(b.qty) > 0 then round(sum(b.value) / sum(b.qty)) else null end
          from stock_balances b join warehouses w on w.code = b.warehouse_code
          where b.product_code = p.code and w.kind = 'KHO'))::bigint as cost,
        case when active then 'dang_ban' else 'ngung_ban' end as status
        from products p where not is_test""",
    'orders': """select o.id::text as external_id, o.customer_code as customer_external_id,
        coalesce(o.confirmed_at, o.created_at) as ordered_at, o.subtotal as total, o.discount_amount as discount,
        case o.status when 'DA_HUY' then 'cancelled' else lower(o.status) end as status,
        lower(o.lead_source) as channel, o.campaign_code as campaign
        from sales_orders o join customers c on c.code = o.customer_code where o.status <> 'NHAP' and not c.is_test""",
    'order_lines': """select (l.order_id || ':') || l.line_no as external_id, l.order_id::text as order_external_id,
        l.product_code as product_external_id, l.qty as quantity, l.unit_price, l.amount as line_total
        from sales_order_lines l join sales_orders o on o.id = l.order_id join customers c on c.code = o.customer_code
        where o.status <> 'NHAP' and not c.is_test""",
    'inventory': """select (b.product_code || '@') || b.warehouse_code as external_id, b.product_code as product_external_id,
        w.name as warehouse, b.qty as quantity, now() as snapshot_at
        from stock_balances b join warehouses w on w.code = b.warehouse_code join products p on p.code = b.product_code
        where w.kind = 'KHO' and w.active and not p.is_test""",
    'receivables': """with paid as (select order_id, ticket_id, opening_id, sum(amount) as paid from sales_receipts
            where status = 'DA_XAC_NHAN' group by order_id, ticket_id, opening_id),
        docs as (
            select 'DB-' || o.number as external_id, o.customer_code, o.receivable as amount,
                coalesce((select sum(p.paid) from paid p where p.order_id = o.id), 0) as paid,
                (select min(d.delivered_at) from sales_deliveries d where d.order_id = o.id and d.status = 'DA_GIAO') as day,
                case when o.payment_term = 'CONG_NO' then o.due_days else 0 end as days
            from sales_orders o where o.status in ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO') and o.receivable > 0
            union all
            select 'DV-' || t.number, t.customer_code, t.receivable,
                coalesce((select sum(p.paid) from paid p where p.ticket_id = t.id), 0), t.priced_at,
                (select case when c1.allow_debt then c1.due_days else 30 end from customers c1 where c1.code = t.customer_code)
            from service_tickets t where t.status in ('HOAN_THANH', 'DA_DONG') and t.receivable > 0
            union all
            select 'DK-' || d.number, d.customer_code, d.amount,
                coalesce((select sum(p.paid) from paid p where p.opening_id = d.id), 0), d.as_of::timestamptz,
                (select case when c1.allow_debt then c1.due_days else 30 end from customers c1 where c1.code = d.customer_code)
            from customer_opening_debts d)
        select x.external_id, x.customer_code as customer_external_id, x.amount, least(x.paid, x.amount) as paid,
            timezone('Asia/Ho_Chi_Minh', x.day)::date + x.days as due_date,
            case when x.paid >= x.amount then 'paid' else 'open' end as status
        from docs x join customers c on c.code = x.customer_code where not c.is_test and x.amount > x.paid""",
}


@pytest.fixture
def one_export(engine, db):
    """Dựng lại các view one_export như trên Z2 (định nghĩa anh gửi 11/12/2026) để so từng dòng."""
    with engine.begin() as conn:
        conn.execute(text('drop schema if exists one_export cascade; create schema one_export'))
        for name, sql in ONE_EXPORT_VIEWS.items():
            conn.execute(text(f'create view one_export.{name} as {sql}'))
    yield
    db.rollback()
    with engine.begin() as conn:
        conn.execute(text('drop schema if exists one_export cascade'))


def _view(db, name):
    rows = {r['external_id']: dict(r) for r in db.execute(text(f'select * from one_export.{name}')).mappings()}
    db.commit()
    return rows


def _same(a, b):
    if isinstance(b, Decimal) or isinstance(a, str) and isinstance(b, (int, Decimal)) and not isinstance(b, bool):
        return Decimal(str(a)) == Decimal(str(b))
    if isinstance(b, datetime):
        return datetime.fromisoformat(a) == b
    if isinstance(b, date):
        return a == b.isoformat()
    return a == b


def test_so_tung_dong_voi_view_one_export(client, db, make_user, one_export):
    _, h, _ = _data(db, make_user)
    # Hoàn tiền không có ở đây: view cũ không trừ tiền hoàn, API trừ như màn Công nợ (xem docs/one-api.md).
    db.add(Customer(code='KTD-0004', name='Khách không số', kind='CONG_TY'))
    db.commit()

    api = {c['external_id']: c for c in _all(client, h, '/customers')[0]}
    view = _view(db, 'customers')
    assert set(api) == set(view)
    for k, v in view.items():
        for f in ('code', 'display_name', 'segment'):
            assert api[k][f] == v[f], (k, f)
        assert api[k]['match_keys']['tax_code'] == v['tax_code']
        assert (api[k]['match_keys']['phones'][:1] or [None])[0] == v['phone']

    api = {p['external_id']: p for p in _all(client, h, '/products')[0]}
    costs = {c['product_external_id']: c['avg_cost'] for c in _all(client, h, '/product-costs')[0]}
    view = _view(db, 'products')
    assert set(api) == set(view) - {'MAY-CU-CARE'}  # mã máy cũ CARE không phải hàng bán (như Growth OS)
    for k, p in api.items():
        for f in ('code', 'name', 'category', 'unit', 'price', 'status'):
            assert p[f] == view[k][f], (k, f)
        assert costs[k] == view[k]['cost'], k

    api_orders = {o['external_id']: o for o in _all(client, h, '/orders')[0]}
    view = _view(db, 'orders')
    assert set(view) <= set(api_orders)
    assert set(api_orders) - set(view) == {k for k, o in api_orders.items() if o['status_raw'] == 'NHAP'}  # API có thêm đơn nháp
    for k, v in view.items():
        o = api_orders[k]
        assert o['customer_external_id'] == v['customer_external_id'] and _same(o['ordered_at'], v['ordered_at'])
        assert o['subtotal'] == v['total'] and o['discount'] == v['discount'] and o['campaign_code'] == v['campaign']
        assert (o['lead_source'] or '').lower() == (v['channel'] or '')
        assert (o['status_raw'].lower() if o['status_raw'] != 'DA_HUY' else 'cancelled') == v['status']

    lines = {ln['external_id']: (o['external_id'], ln) for o in api_orders.values() for ln in o['lines']}
    view = _view(db, 'order_lines')
    assert set(view) <= set(lines)
    for k, v in view.items():
        oid, ln = lines[k]
        assert oid == v['order_external_id'] and ln['product_external_id'] == v['product_external_id']
        assert _same(ln['quantity'], v['quantity']) and ln['unit_price'] == v['unit_price'] and ln['line_total'] == v['line_total']

    api = {i['external_id']: i for i in _all(client, h, '/inventory', warehouse_kind='KHO')[0]}
    view = _view(db, 'inventory')
    assert set(api) == set(view)
    for k, v in view.items():
        assert api[k]['product_external_id'] == v['product_external_id'] and api[k]['warehouse'] == v['warehouse']
        assert _same(api[k]['quantity'], v['quantity'])

    api = {r['external_id']: r for r in _all(client, h, '/receivables')[0]}
    view = _view(db, 'receivables')
    assert set(api) == set(view) and view
    for k, v in view.items():
        for f in ('customer_external_id', 'amount', 'paid', 'due_date', 'status'):
            assert _same(api[k][f], v[f]), (k, f, api[k][f], v[f])


def test_khong_n_cong_1(client, db, make_user, engine):
    gd, h, ids = _data(db, make_user)

    def count(path):
        n = [0]

        def before(*a, **k):
            n[0] += 1
        from app.db import engine as app_engine
        eng = app_engine()
        event.listen(eng, 'before_cursor_execute', before)
        try:
            assert client.get('/one/v1' + path, headers=h).status_code == 200
        finally:
            event.remove(eng, 'before_cursor_execute', before)
        return n[0]

    count('/meta')  # lần đầu có ghi last_used_at của khóa
    small = {p: count(p) for p in LISTS}
    o = db.get(SalesOrder, ids['order'])
    for i in range(25):
        n = SalesOrder(number=f'DB-26-1{i:04d}', customer_code='KTD-0001', quote_id=None, status='DA_CHOT', subtotal=1, vat_total=0,
                       total=1, receivable=1, confirmed_at=T0, confirmed_by=gd.id, created_by=gd.id)
        db.add(n)
        db.flush()
        db.add(SalesOrderLine(order_id=n.id, line_no=1, kind='KHAC', description='x', qty=1, unit='lần', unit_price=1, vat_rate=0,
                              amount=1, vat_amount=0))
        db.add(SalesReceipt(number=f'BT-26-1{i:04d}', order_id=n.id, method='TIEN_MAT', amount=1, received_at=date(2026, 12, 3),
                            reported_by=gd.id))
        q = Quote(number=f'BG-26-1{i:04d}', customer_code='KTD-0002', created_by=gd.id)
        db.add(q)
        db.flush()
        db.add(QuoteLine(quote_id=q.id, line_no=1, description='x', qty=1, unit='lần', unit_price=1, vat_rate=0, amount=1, vat_amount=0))
        db.add(Customer(code=f'KTD-2{i:03d}', name=f'K{i}'))
        db.add(CustomerPhone(customer_code=f'KTD-2{i:03d}', phone=f'09100{i:05d}'))
        db.add(Product(code=f'TD-5{i:03d}', name=f'H{i}'))
        db.flush()
        db.add(StockBalance(warehouse_code='58', product_code=f'TD-5{i:03d}', qty=1, value=1, avg_cost=1))
    assert o is not None
    db.commit()
    big = {p: count(p) for p in LISTS}
    assert big == small, (small, big)


def test_khoa_loai_one(db, make_user):
    gd = make_user('gd2', 'director')
    raw = ai_agent.create_key(db, gd, 'one')
    key = ai_agent.active_key(db, 'one')
    assert raw.startswith('tdai_') and key.scopes == ['one_read', 'one_cost', 'one_finance'] and key.key_hash != raw
    assert 'one' in ai_agent.AGENTS and ai_agent.AGENTS['one']['ready']
