"""Dot PR 2 (TUẤN 05/12/2026): cửa cho các nhóm vận hành — dịch vụ, lịch, phân công, khách hàng, bán hàng, kho, báo cáo, chấm công.

Mỗi cửa kiểm quyền riêng; ghi chỉ là nháp / điều phối, có mã chống trùng; đọc không có giá vốn, lương. Dữ liệu giả.
"""
import json

import pytest
from sqlalchemy import func, select

from app import ai_agent, dot
from app.config import get_settings
from app.models import AuditLog, Customer, DotPermission, DotRequest, Quote, SalesOrder, ServiceTicket, StockBalance, StockDoc, User
from test_dot_api import _headers
from test_my_work import people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401

SENSITIVE = {'nguoi_dung.doi_quyen', 'hang_loat.huy', 'hoa_don.xuat', 'tien.duyet_chi'}


@pytest.fixture(autouse=True)
def dot_on(monkeypatch):
    monkeypatch.setattr(get_settings(), 'dot_enabled', True)


@pytest.fixture
def ctx(client, db, held):  # noqa: F811
    p, _, _ = held
    raw = ai_agent.create_key(db, p['director'], 'dot')

    def get(path, **params):
        from urllib.parse import urlencode
        full = path + ('?' + urlencode(params) if params else '')
        return client.get(full, headers=_headers(raw, 'GET', path))

    def post(path, body, rid):
        data = json.dumps(body).encode()
        return client.post(path, content=data, headers={**_headers(raw, 'POST', path, data, rid), 'Content-Type': 'application/json'})
    return dict(p=p, raw=raw, get=get, post=post, db=db)


def _n(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def test_mac_dinh_tat_bat_van_hanh_khong_bat_nhay_cam(ctx):
    db, p = ctx['db'], ctx['p']
    for path in ('/dot/v1/phieu-dich-vu', '/dot/v1/tho', '/dot/v1/don-ban', '/dot/v1/bao-gia', '/dot/v1/ton-kho',
                 '/dot/v1/bao-cao/van-hanh', '/dot/v1/cham-cong'):
        r = ctx['get'](path)
        assert r.status_code == 403 and r.json()['error'] == 'DOT_PERMISSION', path
    assert ctx['get']('/dot/v1/khach-hang', q='minh').json()['error'] == 'DOT_PERMISSION'
    assert dot.enable_all_operational(db, p['director']) == 13
    on = {r.code for r in db.scalars(select(DotPermission).where(DotPermission.enabled.is_(True)))}
    assert len(on) == 13 and not on & SENSITIVE
    # Từng quyền độc lập: tắt "sửa khách" thì vẫn tra được nhưng không tạo được
    dot.set_permission(db, p['director'], 'khach_hang.sua', False, None)
    assert ctx['get']('/dot/v1/khach-hang', q='minh').status_code == 200
    r = ctx['post']('/dot/v1/khach-hang', dict(customer=dict(name='Khách thử', phones=['0900000001'])), 'dot-kh-0001')
    assert r.json()['error'] == 'DOT_PERMISSION' and _n(db, Customer) == 1


def test_dich_vu_lich_phan_cong(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    body = dict(ma_khach='KTD-000001', loai='SUA_TAI_CHO', mo_ta='Máy kẹt giấy khay 2', ngay_hen='2026-10-19', ca_hen='SANG')
    r = ctx['post']('/dot/v1/phieu-dich-vu', body, 'dot-dv-0001')
    assert r.status_code == 201, r.text
    so = r.json()['ma_phieu']
    assert ctx['post']('/dot/v1/phieu-dich-vu', body, 'dot-dv-0001').json()['lap_lai'] is True and _n(db, ServiceTicket) == 1
    t = db.scalar(select(ServiceTicket))
    bot = db.scalar(select(User).where(User.username == dot.USERNAME))
    assert t.kind == 'SUA_TAI_CHO' and t.created_by == bot.id and t.assignee_id is None and t.appointment_slot == 'SANG'
    assert bot.active is False and sorted(bot.roles) == sorted(dot.ROLES)
    # Không nhận loại khác (Mực định kỳ có cửa riêng)
    assert ctx['post']('/dot/v1/phieu-dich-vu', dict(body, loai='MUC_DINH_KY'), 'dot-dv-0002').status_code == 422
    # Dời hẹn: cần đúng phiên bản
    r = ctx['post'](f'/dot/v1/phieu-dich-vu/{so}/hen', dict(ngay='2026-10-20', ca='CHIEU', phien_ban=t.version + 5), 'dot-hen-0001')
    assert r.status_code == 409 and r.json()['error'] == 'VERSION_CONFLICT'
    r = ctx['post'](f'/dot/v1/phieu-dich-vu/{so}/hen', dict(ngay='2026-10-20', ca='CHIEU', phien_ban=t.version), 'dot-hen-0002')
    assert r.status_code == 201 and r.json()['phieu']['appointment_slot'] == 'CHIEU'
    # Giao thợ
    tho = ctx['get']('/dot/v1/tho').json()['tho']
    assert p['technician'].id in [x['id'] for x in tho]
    v = r.json()['phieu']['version']
    r = ctx['post'](f'/dot/v1/phieu-dich-vu/{so}/giao-tho', dict(tho_id=p['technician'].id, phien_ban=v), 'dot-giao-0001')
    assert r.status_code == 201 and r.json()['phieu']['assignee_id'] == p['technician'].id
    # Xem
    assert ctx['get'](f'/dot/v1/phieu-dich-vu/{so}').json()['status'] == 'DA_GIAO'
    assert [x['number'] for x in ctx['get']('/dot/v1/phieu-dich-vu', q=so).json()['phieu']] == [so]
    assert ctx['get']('/dot/v1/phieu-dich-vu/DV-KHONG-CO').status_code == 404
    actions = [a for (a,) in db.execute(select(AuditLog.action).where(AuditLog.user_id == bot.id, AuditLog.action.like('dot.%')))]
    assert actions == ['dot.dich_vu.lap', 'dot.lich.sua', 'dot.phan_cong.giao']


def test_khach_hang_khong_doi_han_muc_no(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    from sqlalchemy import text
    db.execute(text("select setval('ktd_seq', 100)"))  # khách mẫu KTD-000001 thêm thẳng, không qua dãy số
    db.commit()
    assert [c['code'] for c in ctx['get']('/dot/v1/khach-hang', q='minh').json()['khach']] == ['KTD-000001']
    assert ctx['get']('/dot/v1/khach-hang', q='m').json()['error'] == 'QUERY_SHORT'
    r = ctx['post']('/dot/v1/khach-hang', dict(customer=dict(name='Công ty Thử', kind='CONG_TY', phones=['0900000002'])), 'dot-kh-0001')
    assert r.status_code == 201, r.text
    ma, v = r.json()['ma_khach'], r.json()['khach']['version']
    r = ctx['post'](f'/dot/v1/khach-hang/{ma}/sua', dict(version=v, address='12 Đường Thử'), 'dot-kh-0002')
    assert r.status_code == 201 and r.json()['khach']['address'] == '12 Đường Thử'
    # Hạn mức nợ, cho nợ, ngừng khách: chỉ kế toán / giám đốc
    v = r.json()['khach']['version']
    for change in (dict(credit_limit=5000000), dict(allow_debt=True), dict(status='NGUNG')):
        r = ctx['post'](f'/dot/v1/khach-hang/{ma}/sua', dict(version=v, **change), 'dot-kh-x-' + list(change)[0][:10])
        assert r.status_code == 403 and r.json()['error'] == 'FIELD_FORBIDDEN', change
    r = ctx['post']('/dot/v1/khach-hang', dict(customer=dict(name='Nợ', phones=['0900000003'], allow_debt=True)), 'dot-kh-0003')
    assert r.status_code == 403 and _n(db, Customer) == 2
    assert _n(db, DotRequest) == 2


def test_ban_hang_chi_lap_nhap(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    line = dict(kind='HANG', product_code='TD-0001', warehouse_code='K58', qty='2', unit_price=150000, vat_rate=8)
    qline = dict(product_code='TD-0001', qty='2', unit_price=150000, vat_rate=8)
    r = ctx['post']('/dot/v1/don-ban', dict(customer_code='KTD-000001', lines=[line]), 'dot-db-0001')
    assert r.status_code == 201, r.text
    o = db.scalar(select(SalesOrder))
    assert o.status == 'NHAP' and r.json()['don_ban']['total'] == 324000
    assert ctx['post']('/dot/v1/don-ban', dict(customer_code='KTD-000001', lines=[line]), 'dot-db-0001').json()['lap_lai'] is True
    r = ctx['post']('/dot/v1/bao-gia', dict(customer_code='KTD-000001', lines=[qline]), 'dot-bg-0001')
    assert r.status_code == 201 and db.scalar(select(Quote)).status == 'NHAP'
    assert [x['number'] for x in ctx['get']('/dot/v1/don-ban').json()['don_ban']] == [o.number]
    assert ctx['get'](f'/dot/v1/don-ban/{o.id}').json()['status'] == 'NHAP'
    assert len(ctx['get']('/dot/v1/bao-gia').json()['bao_gia']) == 1
    assert 'unit_cost' not in ctx['get'](f'/dot/v1/don-ban/{o.id}').text
    assert (_n(db, SalesOrder), _n(db, Quote)) == (1, 1)


def test_kho_xem_ton_khong_gia_von_va_phieu_nhap(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    r = ctx['get']('/dot/v1/ton-kho', q='TD-0001')
    rows = {x['kho']: x for x in r.json()['ton']}
    assert rows['K58']['ton'] == 10 and rows['K58']['kha_dung'] == 10
    assert 'value' not in r.text and 'cost' not in r.text and 'gia_von' not in r.text
    body = dict(kind='PX', warehouse_code='K58', doc_date='2026-10-18', reason='Xuất thử cho Dot', lines=[dict(product_code='TD-0001', qty='3')])
    r = ctx['post']('/dot/v1/phieu-kho', body, 'dot-pk-0001')
    assert r.status_code == 201, r.text
    doc = db.get(StockDoc, r.json()['phieu_kho']['id'])
    assert doc.status == 'NHAP'
    db.expire_all()
    assert db.get(StockBalance, ('K58', 'TD-0001')).qty == 10  # chưa ghi sổ: tồn không đổi


def test_bao_cao_va_cham_cong_khong_tien_luong(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    r = ctx['get']('/dot/v1/bao-cao/van-hanh')
    assert r.status_code == 200, r.text
    r = ctx['get']('/dot/v1/cham-cong', thang='2026-10')
    assert r.status_code == 200 and r.json()['thang'] == '2026-10'
    for word in ('salary', 'luong', 'base_pay', 'unit_cost'):
        assert word not in r.text
    assert ctx['get']('/dot/v1/cham-cong', thang='10-2026').json()['error'] == 'BAD_MONTH'


def test_loi_giua_chung_khong_ghi_ma_chong_trung(ctx):
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    bad = dict(customer_code='KTD-000001', lines=[dict(kind='HANG', product_code='TD-9999', warehouse_code='K58', qty='1', unit_price=1, vat_rate=8)])
    r = ctx['post']('/dot/v1/don-ban', bad, 'dot-db-0009')
    assert r.status_code in (400, 404, 409) and _n(db, SalesOrder) == 0 and _n(db, DotRequest) == 0
