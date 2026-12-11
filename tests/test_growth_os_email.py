"""Cổng danh sách email khách cho kênh Email Brevo (TUẤN 11/12/2026): khóa riêng marketing_email, chỉ mã/tên/email."""
from datetime import timedelta

from sqlalchemy import select, update

from app import ai_agent
from app.models import AuditLog, Customer, CustomerPhone


def _setup(db, make_user):
    director = make_user('gd', 'director')
    db.add_all([Customer(code='KTD-0001', name='Công ty A', kind='CONG_TY', email=' ketoan@a.vn ', address='1 Đường X',
                         tax_code='0300000001'),
                Customer(code='KTD-0002', name='Chị B', email=''),
                Customer(code='KTD-0003', name='Anh C', email='c@gmail.com', status='NGUNG'),
                Customer(code='KTD-0004', name='Khách thử', email='t@test.vn', is_test=True)])
    db.flush()
    db.add(CustomerPhone(customer_code='KTD-0001', phone='0900000001'))
    db.commit()
    raw = ai_agent.create_key(db, director, 'growth-os-email')
    return director, {'Authorization': 'Bearer ' + raw}


def test_chi_tra_ma_ten_email_khach_dang_dung(client, db, make_user):
    _, h = _setup(db, make_user)
    r = client.get('/marketing/v1/email-contacts', headers=h)
    assert r.status_code == 200, r.text
    items = r.json()['items']
    assert [i['code'] for i in items] == ['KTD-0001']
    assert items[0] == {**items[0], 'name': 'Công ty A', 'kind': 'CONG_TY', 'email': 'ketoan@a.vn', 'active': True}
    assert set(items[0]) == {'code', 'kind', 'name', 'email', 'active', 'merged_into', 'updated_at'}
    assert '0900000001' not in r.text and '1 Đường X' not in r.text and '0300000001' not in r.text
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'ai.marketing_read')).all()
    assert log and log[-1].after['path'] == '/email-contacts' and log[-1].after['rows'] == 1


def test_lay_theo_moc_co_ca_khach_ngung_va_xoa_email(client, db, make_user):
    _, h = _setup(db, make_user)
    db.execute(update(Customer).where(Customer.code == 'KTD-0001').values(email='', updated_at=Customer.updated_at + timedelta(days=1)))
    db.commit()
    since_old = '2000-01-01T00:00:00+07:00'
    r = client.get('/marketing/v1/email-contacts', params={'changed_since': since_old}, headers=h).json()
    codes = {i['code']: i for i in r['items']}
    assert set(codes) == {'KTD-0001', 'KTD-0002', 'KTD-0003'}  # không có khách chạy thử
    assert codes['KTD-0001']['email'] == '' and codes['KTD-0003']['active'] is False


def test_phan_trang(client, db, make_user):
    _, h = _setup(db, make_user)
    r = client.get('/marketing/v1/email-contacts', params={'changed_since': '2000-01-01T00:00:00Z', 'limit': 2}, headers=h).json()
    assert len(r['items']) == 2 and r['next_cursor']
    r2 = client.get('/marketing/v1/email-contacts', params={'changed_since': '2000-01-01T00:00:00Z', 'limit': 2,
                                                            'cursor': r['next_cursor']}, headers=h).json()
    assert len(r2['items']) == 1 and r2['next_cursor'] is None


def test_khoa_khac_pham_vi_bi_tu_choi(client, db, make_user):
    director, h = _setup(db, make_user)
    doc = {'Authorization': 'Bearer ' + ai_agent.create_key(db, director, 'growth-os')}
    assert client.get('/marketing/v1/email-contacts', headers=doc).status_code == 403
    assert client.get('/marketing/v1/products', headers=h).status_code == 403
    assert client.get('/marketing/v1/email-contacts', headers={**h, 'cf-ray': 'x'}).status_code == 403
    assert client.get('/marketing/v1/email-contacts').status_code == 401
    assert client.post('/marketing/v1/email-contacts', headers=h).status_code == 405
