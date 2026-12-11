"""Cổng /one/v1 phần "Bổ sung" (one_read) và "Tài chính" (one_finance) — TUẤN 11/12/2026.
Lãi lỗ tháng và công nợ NCC phải trùng đúng hàm màn hình (profit_report.summary_data, supplier_debts._balances)."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app import ai_agent, employees, one_api, profit_report, purchase_returns, supplier_debts
from app.config import get_settings
from app.models import (CommissionLine, CommissionMonth, ContractQuote, Customer, CustomerInkCall, DayClosing, Equipment, KpiTarget,
                        PayrollLine, PayrollMonth, PurchaseReturn, QuickQuote, Supplier)
from test_lai_rong import category, frozen, spend
from test_purchase_orders import purchase_people  # noqa: F401
from test_purchase_reports import DAY, completed, received, report_people, returned, sold  # noqa: F401
from test_supplier_debts import m3_people, pay  # noqa: F401

MORE = ('/staff', '/kpi-targets', '/equipment', '/contracts', '/ink-calls', '/quick-quotes')
FINANCE = ('/suppliers', '/purchase-orders', '/supplier-payments', '/payables', '/funds', '/cash-categories', '/cash-docs',
           '/service-expenses', '/stock-movements', '/pl-monthly', '/day-closings', '/payroll-monthly', '/commissions')
MONTH = date(2026, 10, 1)
T0 = datetime(2026, 10, 15, 9, 0, tzinfo=one_api.TZ)
# Không bao giờ được thấy trong bất kỳ đường nào.
FORBIDDEN_KEYS = {'email', 'phone', 'address', 'note', 'description', 'partner_name', 'account_no', 'account_name', 'bank_name',
                  'bank_bin', 'base_salary', 'employee_id', 'salary_version_id', 'contact', 'contact_name', 'contact_phone', 'token',
                  'text', 'snapshot', 'symptoms', 'stop_reason', 'unlock_reason', 'reason', 'password_hash', 'username',
                  'custody_holder_id', 'custody_location', 'set_by'}
FORBIDDEN_WORDS = ('0071000999', 'NGUYEN VAN A', 'Vietcombank', 'ghi chú kín', 'Chị Lan', '0909111222', 'tok-bi-mat', 'lý do kín',
                   'm1.director', 'kín@a.vn')


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setattr(get_settings(), 'one_api_enabled', True)
    monkeypatch.setattr(get_settings(), 'one_rate_per_min', 1000)


def _key(db, p, scopes=None):
    raw = ai_agent.create_key(db, p['director'], 'one')
    if scopes is not None:
        db.execute(text('update ai_keys set scopes = :s where agent = :a'), dict(s=list(scopes), a='one'))
        db.commit()
    return {'Authorization': 'Bearer ' + raw}


def _all(client, h, path, limit=1000, **params):
    items, cursor = [], None
    while True:
        q = dict(params, limit=limit)
        if cursor:
            q['cursor'] = cursor
        r = client.get('/one/v1' + path, headers=h, params=q)
        assert r.status_code == 200, (path, r.text)
        body = r.json()
        items += body['items']
        cursor = body['next_cursor']
        if not cursor:
            return items


def _ident(x):
    for k in ('external_id', 'code', 'day', 'month'):
        if x.get(k) is not None:
            return x[k]


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def _books(db, p, monkeypatch):
    """Đủ sổ sách tháng 10 cho mọi đường tài chính + bổ sung: mua, trả NCC, trả tiền NCC, bán, phiếu DV, chi phí, lương, hoa hồng."""
    frozen(monkeypatch)
    d = p['director']
    order, receipt = received(db, p, qty=5, cost=100000)
    returned(db, p, order, receipt, qty=1)
    pay(db, p, 200000, order_id=order.id)
    supplier_debts.set_opening(db, d, 'NCC-0001', 300000, DAY, 'Nợ cũ', 0)
    db.add(Supplier(code='NCC-0002', name='NCC hết nợ', phones=['0909111222'], address='Đường kín', note='ghi chú kín'))
    db.commit()
    sold(db, p)
    completed(db, p)
    category(db, p, 'CHI-DIEN', 'CHI_PHI', 'Mặt bằng, điện nước')
    spend(db, p, 'CHI-DIEN', 300000)
    profit_report.save_adjustment(db, d, MONTH, 'Mặt bằng', 500000, 'Mặt bằng')
    db.execute(text("update funds set account_no = '0071000999', account_name = 'NGUYEN VAN A', bank_name = 'Vietcombank' "
                    "where code = 'TK-ACB'"))
    db.execute(text("update cash_docs set partner_name = 'Chị Lan', description = 'ghi chú kín'"))
    tech = p['technician']
    e = employees.create(db, d, tech.id, dict(position='Khác', start_date='2026-01-01'))
    sv = employees.add_salary(db, d, e.id, dict(effective_from='2026-01-01', base_salary=6000000, meal_allowance=0, fuel_allowance=0,
                                                 phone_allowance=0, other_allowance=0, standard_days=26, reason='Lương gốc'))
    sep = date(2026, 9, 1)
    db.add(PayrollLine(month=sep, employee_id=e.id, user_id=tech.id, salary_version_id=sv.id, base_salary=6000000,
                       standard_days=Decimal(26), cong=Decimal(26), base_pay=6000000, allowances=300000, commission=500000, bonus=0,
                       advance=0, social_insurance=100000, income_tax=0, other_deduction=0, gross=6800000, net=6700000))
    db.flush()
    db.add(PayrollMonth(month=sep, approved_by=d.id, approved_at=T0, total_net=6700000))
    o_id = db.execute(text('select id from sales_orders order by id limit 1')).scalar_one()
    db.add(CommissionLine(month=MONTH, user_id=p['sales'].id, source='DON_BAN', order_id=o_id, base=150000, pct=Decimal(5),
                          fixed_amount=0, paid_ratio=Decimal(1), entitled=7500, previous=0, amount=7500, note='ghi chú kín',
                          created_by=d.id))
    db.add(DayClosing(day=DAY, status='DA_MO', closed_by=d.id, closed_at=T0, unlocked_by=d.id, unlocked_at=T0 + timedelta(hours=1),
                      unlock_reason='lý do kín'))
    # Bổ sung
    db.add(KpiTarget(month=MONTH, user_id=p['sales'].id, metric_key='doanh_thu', target=Decimal(50000000), set_by=d.id, set_at=T0))
    db.add(Equipment(serial='SN-001', product_code='TD-0001', customer_code='KTD-000001', warranty_until=date(2027, 10, 1),
                     note='ghi chú kín', created_by=d.id))
    db.add(ContractQuote(number='HD-26-001', customer_code='KTD-000001', contact_name='Chị Lan', contact_phone='0909111222',
                         levels=[], snapshot={'x': 1}, token='tok-bi-mat', text='ghi chú kín', valid_until=date(2026, 12, 31),
                         status='DA_KY', signed_on=DAY, apply_until=date(2027, 4, 1), apply_months=6, discount_pct=10,
                         stop_reason='lý do kín', created_by=d.id))
    db.add(CustomerInkCall(customer_code='KTD-000001', result='HEN_LAI', note='ghi chú kín', called_by=p['sales'].id, called_at=T0))
    db.add(QuickQuote(number='BGN-26-001', customer_code='KTD-000001', contact='Chị Lan 0909111222', model_name='HP M402',
                      symptoms=['kẹt'], note='ghi chú kín', text='ghi chú kín', token='tok-bi-mat', created_by=d.id,
                      lines=[dict(name='Thay trục', low=300000, high=450000), dict(name='Vệ sinh', price=100000),
                             dict(name='Không làm', price=999, ok=False)]))
    db.add(Customer(code='KTD-0009', name='Khách thử', is_test=True))
    db.flush()
    db.add(Equipment(serial='SN-TEST', model_name='Máy thử', customer_code='KTD-0009', created_by=d.id))
    db.commit()
    return order, receipt


def test_tai_chinh_can_quyen_one_finance(client, db, report_people):
    p = report_people
    h = _key(db, p, ('one_read', 'one_cost'))
    for path in FINANCE:
        r = client.get('/one/v1' + path, headers=h)
        assert r.status_code == 403 and r.json()['error'] == 'AI_SCOPE', (path, r.text)
    for path in MORE + ('/customers', '/meta'):
        assert client.get('/one/v1' + path, headers=h).status_code == 200, path
    # Khóa chỉ có one_finance thì không đọc được dữ liệu bán hàng.
    db.execute(text("update ai_keys set scopes = '{one_finance}' where agent = 'one'"))
    db.commit()
    assert client.get('/one/v1/customers', headers=h).status_code == 403
    assert client.get('/one/v1/suppliers', headers=h).status_code == 200
    # Khóa mặc định loại one có đủ ba phạm vi.
    assert ai_agent.AGENTS['one']['scopes'] == ('one_read', 'one_cost', 'one_finance')


def test_30_duong_get_va_chi_get(client, db, report_people):
    from app.one_api import router
    paths = sorted(r.path for r in router.routes)
    assert len(paths) == 30 and {'/one/v1' + x for x in MORE + FINANCE} <= set(paths)
    assert all(r.methods == {'GET'} for r in router.routes)


def test_lai_lo_thang_trung_man_lai_lo(client, db, report_people, monkeypatch):
    p = report_people
    _books(db, p, monkeypatch)
    h = _key(db, p)
    s = profit_report.summary(db, p['director'], MONTH)
    body = client.get('/one/v1/pl-monthly', headers=h, params={'month': '2026-10'}).json()
    assert body['month'] == '2026-10'
    assert (body['revenue'], body['cost'], body['gross']) == (s['revenue'], s['cost'], s['gross'])
    assert (body['revenue_deliveries'], body['revenue_services'], body['revenue_returns']) == (s['deliveries'], s['services'], s['returns'])
    assert body['expenses']['amount'] == s['opex']['amount'] and s['opex']['amount'] >= 300000
    assert [g['code'] for g in body['expenses']['groups']] == [r['code'] for r in s['opex']['rows']]
    assert body['payroll']['amount'] == s['payroll']['amount'] == 6800000 and body['payroll']['status'] == s['payroll']['status']
    assert body['adjustments']['amount'] == s['adjustments']['amount'] == 500000
    assert (body['before_director'], body['director_salary'], body['net_profit']) == (s['before_director'], s['director_salary'], s['remaining'])
    assert body['cash']['net'] == s['cash']['net'] and body['owner_draws'] == s['owner']['amount']
    # Tháng chưa có số: tất cả 0, không lỗi. Sai dạng tháng: 422.
    empty = client.get('/one/v1/pl-monthly', headers=h, params={'month': '2026-01'}).json()
    assert empty['revenue'] == 0 and empty['gross'] == 0
    for bad in ('2026-13', '10/2026', 'x'):
        r = client.get('/one/v1/pl-monthly', headers=h, params={'month': bad})
        assert r.status_code == 422 and r.json()['error'] == 'BAD_MONTH'
    assert client.get('/one/v1/pl-monthly', headers=h).status_code == 200  # không truyền month: tháng hiện tại


def test_cong_no_ncc_trung_man_cong_no_ncc(client, db, report_people, monkeypatch):
    p = report_people
    _books(db, p, monkeypatch)
    h = _key(db, p)
    items = _all(client, h, '/payables', limit=1)
    screen = supplier_debts.search(db, p['finance'])
    owing = sorted((x for x in items if x['remaining'] != 0), key=lambda x: x['supplier_external_id'])
    assert [(x['supplier_external_id'], x['opening'], x['received'], x['returned'], x['paid'], x['remaining']) for x in owing] == \
        sorted((r['supplier_code'], r['opening'], r['received'], r['returned'], r['paid'], r['remaining']) for r in screen)
    assert sum(x['remaining'] for x in items) == supplier_debts.totals(db, p['finance'])['remaining']
    one = next(x for x in items if x['supplier_external_id'] == 'NCC-0001')
    # 300.000 nợ cũ + 5 × 108.000 nhập − 108.000 trả hàng − 200.000 đã trả
    assert one == dict(external_id='NCC-0001', supplier_external_id='NCC-0001', opening=300000, received=540000, returned=108000,
                       paid=200000, remaining=532000)
    assert 'NCC-0002' not in {x['supplier_external_id'] for x in items}  # không có chứng từ nào


def test_khong_lo_luong_tung_nguoi_tai_khoan_quy_ho_so(client, db, report_people, monkeypatch):
    p = report_people
    _books(db, p, monkeypatch)
    h = _key(db, p)
    for path in MORE + FINANCE:
        body = client.get('/one/v1' + path, headers=h, params={'month': '2026-10'} if path == '/pl-monthly' else {}).json()
        found = set(_keys(body)) & FORBIDDEN_KEYS
        assert not found, (path, found)
        flat = str(body)
        for word in FORBIDDEN_WORDS:
            assert word not in flat, (path, word)
        assert 'KTD-0009' not in flat and 'SN-TEST' not in flat, path
    funds = {f['code']: f for f in _all(client, h, '/funds')}
    assert set(funds['TK-ACB']) == {'code', 'name', 'kind', 'active', 'balance'}
    assert funds['QUY-TM']['balance'] == db.execute(text("select balance from fund_balances where fund_code = 'QUY-TM'")).scalar_one()
    payroll = _all(client, h, '/payroll-monthly')
    assert payroll == [dict(month='2026-09', people=1, base_pay=6000000, allowances=300000, commission=500000, bonus=0,
                            social_insurance=100000, income_tax=0, advance=0, other_deduction=0, gross=6800000, net=6700000,
                            paid_people=0, approved=True, approved_at=payroll[0]['approved_at'], updated_at=payroll[0]['updated_at'])]
    assert not any('staff' in k or 'user' in k for k in payroll[0])


def test_truong_bo_sung_va_tai_chinh(client, db, report_people, monkeypatch):
    p = report_people
    order, receipt = _books(db, p, monkeypatch)
    h = _key(db, p)
    staff = {s['external_id']: s for s in _all(client, h, '/staff')}
    me = staff[str(p['sales'].id)]
    assert set(me) == {'external_id', 'display_name', 'roles', 'active', 'main_staff_external_id', 'updated_at'} and 'sales' in me['roles']
    kpi = _all(client, h, '/kpi-targets')[0]
    assert (kpi['month'], kpi['staff_external_id'], kpi['metric_key'], kpi['target']) == ('2026-10', str(p['sales'].id), 'doanh_thu', '50000000')
    eq = _all(client, h, '/equipment')
    assert [x['external_id'] for x in eq] == ['SN-001'] and eq[0]['customer_external_id'] == 'KTD-000001'
    c = _all(client, h, '/contracts')[0]
    assert (c['number'], c['status'], c['status_raw'], c['discount_pct'], c['apply_months'], c['signed_on']) == \
        ('HD-26-001', 'active', 'DA_KY', 10, 6, DAY.isoformat())
    call = _all(client, h, '/ink-calls')[0]
    assert (call['result'], call['staff_external_id']) == ('hen_lai', str(p['sales'].id))
    qq = _all(client, h, '/quick-quotes')[0]
    assert (qq['status'], qq['total_low_with_vat'], qq['total_high_with_vat'], qq['model_name']) == ('draft', 400000, 550000, 'HP M402')
    po = next(x for x in _all(client, h, '/purchase-orders') if x['external_id'] == str(order.id))
    assert po['supplier_external_id'] == 'NCC-0001' and len(po['lines']) == 1 and po['lines'][0]['received_qty'] == '5'
    assert len(po['receipts']) == 1 and po['receipts'][0]['total_with_vat'] == 540000 and len(po['receipts'][0]['lines']) == 1
    assert len(po['returns']) == 1 and po['returns'][0]['total_with_vat'] == 108000
    pays = _all(client, h, '/supplier-payments')
    assert [(x['amount'], x['purchase_order_external_id']) for x in pays] == [(200000, str(order.id))]
    docs = _all(client, h, '/cash-docs')
    assert {d['kind'] for d in docs} >= {'PT', 'PC'} and all('amount' in d for d in docs)
    closing = _all(client, h, '/day-closings')
    assert [(x['day'], x['status_raw']) for x in closing] == [(DAY.isoformat(), 'DA_MO')]
    com = _all(client, h, '/commissions')
    assert [(x['month'], x['staff_external_id'], x['source_type'], x['amount'], x['month_locked']) for x in com] == \
        [('2026-10', str(p['sales'].id), 'order', 7500, False)]
    cats = {x['code'] for x in _all(client, h, '/cash-categories')}
    assert {'CHI-MH', 'CHI-DIEN'} <= cats
    # Sổ kho đọc theo id: after_id và cursor cùng tập với một lần đọc.
    whole = _all(client, h, '/stock-movements')
    assert whole and [int(x['external_id']) for x in whole] == sorted(int(x['external_id']) for x in whole)
    assert _all(client, h, '/stock-movements', limit=1) == whole
    tail = client.get('/one/v1/stock-movements', headers=h, params={'after_id': whole[0]['external_id']}).json()['items']
    assert tail == whole[1:]
    assert client.get('/one/v1/stock-movements', headers=h, params={'after_id': 'x'}).json()['error'] == 'BAD_CURSOR'


def test_doc_tang_dan_tai_chinh(client, db, report_people, monkeypatch):
    p = report_people
    order, receipt = _books(db, p, monkeypatch)
    h = _key(db, p)
    for path in MORE + FINANCE:
        if path in ('/pl-monthly', '/stock-movements', '/funds', '/cash-categories', '/payables'):
            continue
        one = _all(client, h, path, limit=1)
        many = _all(client, h, path)
        assert one == many and len({_ident(x) for x in many}) == len(many), path
    since = db.execute(text('select clock_timestamp()')).scalar_one().isoformat()
    db.commit()
    assert _all(client, h, '/purchase-orders', updated_since=since) == []
    # Hủy phiếu trả NCC (bảng con) kéo đơn mua đọc lại; khóa tháng hoa hồng kéo dòng hoa hồng đọc lại.
    ret = db.scalars(select(PurchaseReturn)).one()
    purchase_returns.void(db, p['warehouse'], ret.id, 'Trả nhầm', ret.version)
    assert [x['external_id'] for x in _all(client, h, '/purchase-orders', updated_since=since)] == [str(order.id)]
    assert _all(client, h, '/commissions', updated_since=since) == []
    db.add(CommissionMonth(month=MONTH, locked_by=p['director'].id, locked_at=datetime.now(one_api.TZ), total=7500))
    db.commit()
    com = _all(client, h, '/commissions', updated_since=since)
    assert len(com) == 1 and com[0]['month_locked'] is True
    db.execute(text("update suppliers set name = 'Minh Phát 2' where code = 'NCC-0001'"))
    db.commit()
    assert [x['external_id'] for x in _all(client, h, '/suppliers', updated_since=since)] == ['NCC-0001']
