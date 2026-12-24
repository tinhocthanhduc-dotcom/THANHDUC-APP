"""TUẤN 24/12/2026: thủ kho chỉ cấp linh kiện từ kho mình phụ trách; giám đốc cấp từ mọi kho; chuyển YC sang kho khác."""
import pytest
from sqlalchemy import select

from app import my_work, part_requests as svc, stock_docs, stock_posting, users
from app.models import AuditLog, PartRequest, StockDoc
from app.schemas import StockDocIn
from test_my_work import people, purchase_people, ticket, DAY
from test_part_requests import request
from test_technician_stock import held, balance, error
from test_web import service_login


@pytest.fixture
def two(db, held, make_user):
    """K58 và K145 cùng có 10 cái; thủ kho K145 riêng, thủ kho K58 riêng."""
    p, a, b = held
    doc = stock_docs.create(db, p['warehouse'], StockDocIn(kind='PN', warehouse_code='K145', supplier_code='NCC-0001', doc_date=DAY,
                            lines=[dict(product_code='TD-0001', qty=10, unit_cost=1000)]))
    stock_posting.post(db, p['warehouse'], doc.id, doc.version)
    p['k145'] = make_user('k1.k145', 'warehouse');p['k145'].warehouse_codes = ['K145']
    p['k58'] = make_user('k1.k58', 'warehouse');p['k58'].warehouse_codes = ['K58']
    p['empty'] = make_user('k1.empty', 'warehouse')
    db.commit()
    return p, a


def test_k145_keeper_blocked_from_k58_no_ck(db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    n = db.query(StockDoc).count();old = r.version
    e = error('WAREHOUSE_NOT_YOURS', svc.supply, db, p['k145'], r.id, 'K58', r.version)
    assert e.status == 403 and e.message == 'Kho K58 do người khác phụ trách.'
    assert r.status == 'CHO_CAP' and r.version == old and db.query(StockDoc).count() == n
    assert balance(db, 'K58') == 10 and balance(db, a.code) == 0


def test_k145_keeper_supplies_from_k145(db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    svc.supply(db, p['k145'], r.id, 'K145', r.version)
    assert r.status == 'DA_CAP' and r.from_warehouse_code == 'K145' and balance(db, 'K145') == 8 and balance(db, a.code) == 2


def test_director_supplies_from_any_warehouse(db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM')
    assert not p['director'].warehouse_codes
    for code in ('K58', 'K145'):
        r = request(db, p, t, qty=1)
        svc.supply(db, p['director'], r.id, code, r.version)
        assert r.status == 'DA_CAP' and r.from_warehouse_code == code
    assert balance(db, 'K58') == 9 and balance(db, 'K145') == 9 and balance(db, a.code) == 2


def test_keeper_without_assigned_warehouse_cannot_supply(db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    e = error('NO_WAREHOUSE_ASSIGNED', svc.supply, db, p['empty'], r.id, 'K58', r.version)
    assert e.status == 403 and 'Chưa khai kho phụ trách' in e.message and r.status == 'CHO_CAP'


def test_api_blocks_other_warehouse(client, db, two):
    from conftest import PASSWORD
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    token = client.post('/auth/login', data=dict(username='k1.k145', password=PASSWORD)).json()['access_token']
    headers = {'Authorization': f'Bearer {token}'}
    response = client.post(f'/part-requests/{r.id}/supply', json=dict(version=r.version, warehouse_code='K58'), headers=headers)
    assert response.status_code == 403 and 'Kho K58 do người khác phụ trách' in response.text
    response = client.post(f'/part-requests/{r.id}/supply', json=dict(version=r.version, warehouse_code='K145'), headers=headers)
    assert response.status_code == 200 and response.json()['from_warehouse_code'] == 'K145'


def test_web_buttons_only_own_warehouse_and_chip_for_other(client, db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    csrf = service_login(client, p['k145'])
    page = client.get('/yeu-cau-linh-kien').text
    assert 'Cấp từ K145' in page and 'Cấp từ K58' not in page
    assert 'K58 có hàng · chờ thủ kho K58 cấp' in page and 'Chuyển sang kho K58' in page
    page = client.post(f'/yeu-cau-linh-kien/{r.id}/cap', data=dict(csrf=csrf, version=r.version, warehouse_code='K58')).text
    assert 'Kho K58 do người khác phụ trách.' in page
    db.refresh(r);assert r.status == 'CHO_CAP'
    service_login(client, p['director'])
    page = client.get('/yeu-cau-linh-kien').text
    assert 'Cấp từ K145' in page and 'Cấp từ K58' in page and 'chờ thủ kho' not in page
    service_login(client, p['empty'])
    assert 'Chưa khai kho phụ trách' in client.get('/yeu-cau-linh-kien').text


def _queue(db, user):
    return [row['id'] for g in my_work.collect(db, user, DAY) if g['key'] == 'parts_pending' for row in g['rows']]


def test_route_to_other_warehouse_moves_queue_and_bell(client, db, two):
    p, a = two;t = ticket(db, p, 'DANG_LAM');r = request(db, p, t)
    # Cả hai kho có hàng: cả hai thủ kho đều thấy.
    assert r.id in _queue(db, p['k145']) and r.id in _queue(db, p['k58'])
    csrf = service_login(client, p['k145'])
    response = client.post(f'/yeu-cau-linh-kien/{r.id}/chuyen-kho', data=dict(csrf=csrf, version=r.version, warehouse_code='K58'))
    assert response.status_code == 200 and f'Đã chuyển {r.number} sang kho K58' in response.text
    db.refresh(r)
    assert r.routed_warehouse_code == 'K58' and r.status == 'CHO_CAP' and r.stock_doc_id is None
    assert r.id in _queue(db, p['k58']) and r.id not in _queue(db, p['k145'])
    assert db.scalar(select(AuditLog).where(AuditLog.action == 'part_request.route')).after['routed_warehouse_code'] == 'K58'
    # Chuyển không phải cấp hộ: thủ kho K145 vẫn không cấp từ K58.
    error('WAREHOUSE_NOT_YOURS', svc.supply, db, p['k145'], r.id, 'K58', r.version)
    error('SAME_WAREHOUSE', svc.route, db, p['k145'], r.id, 'K58', r.version)
    error('BAD_WAREHOUSE', svc.route, db, p['k145'], r.id, a.code, r.version)
    error('FORBIDDEN', svc.route, db, p['technician'], r.id, 'K145', r.version)
    svc.supply(db, p['k58'], r.id, 'K58', r.version)
    assert r.status == 'DA_CAP' and r.from_warehouse_code == 'K58'


def test_account_requires_warehouse_for_keeper(db, two, make_user):
    p, a = two;p['director'] = make_user('k1.admin', 'admin')
    error('WAREHOUSE_REQUIRED', users.create, db, p['director'], 'k1.new', 'Thủ kho mới', '', ['warehouse'])
    user, _ = users.create(db, p['director'], 'k1.new', 'Thủ kho mới', '', ['warehouse'], warehouse_codes=['K145'])
    assert user.warehouse_codes == ['K145']
    error('WAREHOUSE_REQUIRED', users.update, db, p['director'], user.id, ['warehouse'], users.marker(user), warehouse_codes=[])
    boss, _ = users.create(db, p['director'], 'k1.boss', 'Giám đốc 2', '', ['director', 'warehouse'])
    assert boss.warehouse_codes == []


def test_account_list_shows_keepers_without_warehouse(client, db, two, make_user):
    p, a = two
    service_login(client, make_user('k1.admin', 'admin'))
    page = client.get('/tai-khoan').text
    assert 'Thủ kho chưa khai kho phụ trách' in page and p['empty'].full_name in page
    assert db.scalar(select(PartRequest)) is None


# ---- Phiếu kho thủ công (TUẤN 24/12/2026: phân quyền cả phiếu chuyển kho, kiểm kê) ----

def _ck(source, dest, qty=1):
    return StockDocIn(kind='CK', warehouse_code=source, to_warehouse_code=dest, doc_date=DAY, lines=[dict(product_code='TD-0001', qty=qty)])


def test_transfer_only_from_own_warehouse(db, two):
    p, a = two
    e = error('WAREHOUSE_NOT_YOURS', stock_docs.create, db, p['k145'], _ck('K58', 'K145'))
    assert e.message == 'Kho K58 do người khác phụ trách.'
    doc = stock_docs.create(db, p['k145'], _ck('K145', 'K58'))
    stock_posting.post(db, p['k145'], doc.id, doc.version)
    assert balance(db, 'K145') == 9 and balance(db, 'K58') == 11
    # Phiếu nháp kho người khác: không ghi sổ, không hủy, không sửa được.
    draft = stock_docs.create(db, p['k58'], _ck('K58', 'K145'))
    error('WAREHOUSE_NOT_YOURS', stock_posting.post, db, p['k145'], draft.id, draft.version)
    from app.schemas import StockDocCancel
    error('WAREHOUSE_NOT_YOURS', stock_docs.cancel, db, p['k145'], draft.id, StockDocCancel(reason='Không cần', version=draft.version))
    error('WAREHOUSE_NOT_YOURS', stock_posting.void, db, p['k58'], doc.id, 'Lập nhầm', doc.version)
    stock_posting.post(db, p['director'], draft.id, draft.version)
    error('NO_WAREHOUSE_ASSIGNED', stock_docs.create, db, p['empty'], _ck('K58', 'K145'))


def test_count_only_own_warehouse(db, two):
    p, a = two
    count = lambda code: StockDocIn(kind='KK', warehouse_code=code, doc_date=DAY, lines=[dict(product_code='TD-0001', qty=9)])
    error('WAREHOUSE_NOT_YOURS', stock_docs.create, db, p['k145'], count('K58'))
    assert stock_docs.create(db, p['k145'], count('K145')).warehouse_code == 'K145'
    assert stock_docs.create(db, p['director'], count('K58')).warehouse_code == 'K58'


def test_web_stock_form_blocks_other_warehouse(client, db, two):
    p, a = two
    csrf = service_login(client, p['k145'])
    page = client.get('/phieu-kho/moi?loai=CK').text
    assert 'Bạn phụ trách kho K145' in page
    data = dict(csrf=csrf, kind='CK', warehouse_code='K58', to_regular_warehouse='K145', to_warehouse_code='K145', doc_date=DAY.isoformat(),
                reason='Chuyển hàng', product_code='TD-0001', qty='1')
    page = client.post('/phieu-kho/moi', data=data).text
    assert 'Kho K58 do người khác phụ trách.' in page
