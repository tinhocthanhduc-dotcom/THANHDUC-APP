"""B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): nhóm khách có thể trùng, gộp khách (chỉ giám đốc, chuyển hết lịch sử),
khách đang giao dịch thiếu thông tin, dòng tin tuần."""
from datetime import date, datetime, UTC

import pytest

from app import customer_cleanup as cleanup, customers as customer_svc
from app.errors import BusinessError
from app.models import (AuditLog, Customer, CustomerContact, CustomerNotDuplicate, CustomerOpeningDebt, CustomerPhone, CustomerSite,
                        Equipment, ServiceTicket)
from test_web import service_login


def cust(db, code, name, kind='CONG_TY', tax='', phones=(), address='', note=''):
    c = Customer(code=code, kind=kind, name=name, tax_code=tax, address=address, note=note, email='', old_codes=[],
                 phones=[CustomerPhone(phone=p, is_contact=False) for p in phones])
    c.search_text = customer_svc._search_text(c)
    db.add(c)
    db.commit()
    return c


def ticket(db, user, code, number, status='DA_DONG'):
    now = datetime.now(UTC)
    closed = status in ('HOAN_THANH', 'DA_DONG')
    t = ServiceTicket(number=number, customer_code=code, kind='SUA_TAI_CHO', symptom='Kẹt giấy', status=status, assignee_id=user.id,
                      billing='THU_TIEN' if closed else None, priced_at=now if closed else None,
                      subtotal=100000 if closed else None, vat_total=0 if closed else None, total=100000 if closed else None,
                      receivable=100000 if closed else None, created_by=user.id)
    db.add(t)
    db.commit()
    return t


@pytest.fixture
def team(make_user):
    return dict(boss=make_user('giamdoc', 'director'), sales=make_user('banhang', 'sales'), tech=make_user('tho1', 'technician'),
                disp=make_user('dieuphoi', 'dispatcher'))


def test_groups_by_name_phone_tax_and_dismiss(db, team):
    cust(db, 'KTD-000001', 'Công ty Mẫu A', phones=['0901000001'])
    cust(db, 'KTD-000002', 'công ty  mẫu a')
    cust(db, 'KTD-000003', 'Chị Lan', kind='CA_NHAN', phones=['0901000003'])
    cust(db, 'KTD-000004', 'Lan Nguyễn', kind='CA_NHAN', phones=['0901000003'])
    cust(db, 'KTD-000005', 'Một mình', tax='0301234567')
    ticket(db, team['tech'], 'KTD-000002', 'DV-1')
    groups = cleanup.duplicate_groups(db)
    assert [sorted(r['code'] for r in g['rows']) for g in groups] == [['KTD-000001', 'KTD-000002'], ['KTD-000003', 'KTD-000004']]
    first = groups[0]
    assert first['keep'] == 'KTD-000002' and first['why'] == ['Tên'] and first['active'] == 1
    assert groups[1]['why'] == ['SĐT']
    with pytest.raises(BusinessError):
        cleanup.dismiss(db, team['tech'], ['KTD-000003', 'KTD-000004'])
    cleanup.dismiss(db, team['sales'], ['KTD-000004', 'KTD-000003'])
    assert db.query(CustomerNotDuplicate).one().code_a == 'KTD-000003'
    assert len(cleanup.duplicate_groups(db)) == 1


def test_merge_moves_everything_and_blocks(db, team):
    boss = team['boss']
    keep = cust(db, 'KTD-000010', 'Công ty Giữ', phones=['0902000010'])
    gone = cust(db, 'KTD-000011', 'Cty Giữ', tax='0309999999', phones=['0902000010', '0902000011'], address='1 Đường Mẫu', note='Khách cũ')
    gone.contacts.append(CustomerContact(name='Anh Kế toán', phones=['0902000012']))
    db.commit()
    t = ticket(db, team['tech'], 'KTD-000011', 'DV-2')
    site = CustomerSite(customer_code='KTD-000011', name='Kho', address='2 Đường Mẫu', created_by=boss.id)
    db.add(site)
    db.add(CustomerOpeningDebt(number='NDK-1', customer_code='KTD-000011', amount=350000, as_of=date(2026, 10, 25), created_by=boss.id))
    db.commit()
    old = cust(db, 'KTD-000012', 'Cty Giữ cũ hơn')
    old.status, old.merged_into = 'DA_GOP', 'KTD-000011'
    db.commit()

    with pytest.raises(BusinessError) as e:
        cleanup.merge(db, team['sales'], 'KTD-000011', 'KTD-000010', gone.version, keep.version)
    assert e.value.code == 'FORBIDDEN'
    with pytest.raises(BusinessError) as e:
        cleanup.merge(db, boss, 'KTD-000011', 'KTD-000010', gone.version + 5, keep.version)
    assert e.value.code == 'VERSION_CONFLICT'
    info = cleanup.preview(db, 'KTD-000011', 'KTD-000010')
    assert info['blocks'] == [] and info['counts']['service_tickets'] == 1 and info['counts']['customer_opening_debts'] == 1

    kept = cleanup.merge(db, boss, 'KTD-000011', 'KTD-000010', gone.version, keep.version)
    db.expire_all()
    assert kept.code == 'KTD-000010'
    assert db.get(ServiceTicket, t.id).customer_code == 'KTD-000010'
    assert db.get(CustomerSite, site.id).customer_code == 'KTD-000010'
    assert db.query(CustomerOpeningDebt).one().customer_code == 'KTD-000010'
    src, dst = db.get(Customer, 'KTD-000011'), db.get(Customer, 'KTD-000010')
    assert src.status == 'DA_GOP' and src.merged_into == 'KTD-000010' and src.phones == [] and src.contacts == []
    assert db.get(Customer, 'KTD-000012').merged_into == 'KTD-000010'
    assert sorted(p.phone for p in dst.phones) == ['0902000010', '0902000011']
    assert [c.name for c in dst.contacts] == ['Anh Kế toán']
    assert dst.tax_code == '0309999999' and dst.address == '1 Đường Mẫu' and '[Gộp từ KTD-000011] Khách cũ' in dst.note
    assert 'KTD-000011' in dst.old_codes
    assert customer_svc.load(db, 'KTD-000011').code == 'KTD-000010'
    assert customer_svc.search(db, '0902000011')[0].code == 'KTD-000010'
    log = db.query(AuditLog).filter_by(action='customer.merge').one()
    assert log.after['merged'] == 'KTD-000011' and log.after['moved']['service_tickets'] == 1


def test_merge_blocks_two_tax_codes_open_ticket_and_two_debts(db, team):
    boss = team['boss']
    cust(db, 'KTD-000020', 'A', tax='0301111111')
    cust(db, 'KTD-000021', 'A', tax='0302222222')
    assert 'pháp nhân' in cleanup.preview(db, 'KTD-000021', 'KTD-000020')['blocks'][0]
    cust(db, 'KTD-000022', 'B')
    cust(db, 'KTD-000023', 'B')
    ticket(db, team['tech'], 'KTD-000023', 'DV-OPEN', status='DANG_LAM')
    with pytest.raises(BusinessError) as e:
        cleanup.merge(db, boss, 'KTD-000023', 'KTD-000022', 1, 1)
    assert e.value.code == 'MERGE_BLOCKED' and 'DV-OPEN' in e.value.message
    for i, code in enumerate(('KTD-000020', 'KTD-000022')):
        db.add(CustomerOpeningDebt(number=f'NDK-{i}', customer_code=code, amount=1000, as_of=date(2026, 10, 25), created_by=boss.id))
    cust(db, 'KTD-000024', 'C')
    db.add(CustomerOpeningDebt(number='NDK-9', customer_code='KTD-000024', amount=1000, as_of=date(2026, 10, 25), created_by=boss.id))
    db.commit()
    assert any('nợ đầu kỳ' in b for b in cleanup.preview(db, 'KTD-000024', 'KTD-000022')['blocks'])


def test_missing_info_and_weekly_line(db, team):
    cust(db, 'KTD-000030', 'Công ty Thiếu', phones=['0903000030'])
    cust(db, 'KTD-000031', 'Anh Đủ', kind='CA_NHAN', phones=['0903000031'], address='3 Đường Mẫu')
    cust(db, 'KTD-000032', 'Công ty Không giao dịch')
    for i, code in enumerate(('KTD-000030', 'KTD-000031')):
        ticket(db, team['tech'], code, f'DV-3{i}')
    rows = cleanup.missing_info(db)
    assert [(r['code'], r['lack']) for r in rows] == [('KTD-000030', ['MST', 'Địa chỉ'])]
    assert cleanup.active_count(db) == 2
    assert cleanup.weekly_line(db).startswith('Dọn khách: còn 1 khách đang giao dịch thiếu thông tin, 0 nhóm')


def test_web_pages_and_permissions(db, client, team):
    cust(db, 'KTD-000040', 'Công ty Web', phones=['0904000040'])
    cust(db, 'KTD-000041', 'Công ty Web')
    ticket(db, team['tech'], 'KTD-000041', 'DV-40')
    service_login(client, team['disp'])
    assert client.get('/khach-hang/don-dep').status_code == 403
    csrf = service_login(client, team['sales'])
    page = client.get('/khach-hang/don-dep').text
    assert 'data-dk-group' in page and 'Không phải trùng' in page and 'Gộp vào' not in page
    assert client.get('/khach-hang/don-dep/gop?giu=KTD-000041&bo=KTD-000040').status_code == 403
    assert 'Dọn khách' in client.get('/khach-hang').text
    # Kinh doanh điền thông tin thiếu.
    thieu = client.get('/khach-hang/don-dep?tab=thieu').text
    assert 'name="tax_code"' in thieu and 'name="address"' in thieu
    c = db.get(Customer, 'KTD-000041')
    r = client.post('/khach-hang/don-dep/bo-sung/KTD-000041', data=dict(csrf=csrf, version=c.version, address='4 Đường Mẫu'), follow_redirects=False)
    assert r.status_code == 303 and 'da_luu' in r.headers['location']
    db.expire_all()
    assert db.get(Customer, 'KTD-000041').address == '4 Đường Mẫu'

    csrf = service_login(client, team['boss'])
    page = client.get('/khach-hang/don-dep').text
    assert 'Gộp vào KTD-000041' in page
    confirm = client.get('/khach-hang/don-dep/gop?giu=KTD-000041&bo=KTD-000040').text
    assert 'Gộp · không hoàn tác được' in confirm and 'Đổi chiều' in confirm
    src, dst = db.get(Customer, 'KTD-000040'), db.get(Customer, 'KTD-000041')
    r = client.post('/khach-hang/don-dep/gop', data=dict(csrf=csrf, source='KTD-000040', target='KTD-000041',
                                                         source_version=src.version, target_version=dst.version), follow_redirects=False)
    assert r.status_code == 303 and 'da_gop' in r.headers['location']
    db.expire_all()
    assert db.get(Customer, 'KTD-000040').status == 'DA_GOP'
    assert client.get('/khach-hang/KTD-000040', follow_redirects=False).headers['location'] == '/khach-hang/KTD-000041'
