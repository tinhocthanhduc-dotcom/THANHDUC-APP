"""Thợ tự tạo phiếu phát sinh ngoài app bằng nút + (TUẤN duyệt mẫu 05/12/2026)."""
import re

import pytest
from sqlalchemy import func, select

from app import notifications, service_tech_create as tech, service_tickets
from app.errors import BusinessError
from app.models import Attachment, Customer, Equipment, ServiceStep, ServiceTicket
from app.schemas import ServiceTicketIn
from test_web import csrf_of, d5_image, service_login


@pytest.fixture
def people(db, make_user):
    db.add(Customer(code='KTD-090001', name='Minh Phát', search_text='minh phat ktd-000001'))
    db.commit()
    return dict(dispatcher=make_user('tt.dieuphoi', 'dispatcher'), technician=make_user('tt.phong', 'technician'),
                other_tech=make_user('tt.thanh', 'technician'), director=make_user('tt.giamdoc', 'director'))


def body(**kw):
    data = dict(customer_code='KTD-090001', kind='SUA_TAI_CHO', symptom='Kẹt giấy')
    data.update(kw)
    return ServiceTicketIn(**data)


def photo():
    return ('may.png', d5_image())


def make(db, p, user=None, **kw):
    return tech.create(db, user or p['technician'], body(**kw), 'GOI_THO', photo())


def test_technician_creates_ticket_assigned_to_self(db, people):
    p = people
    t = make(db, p)
    db.expire_all(); t = db.get(ServiceTicket, t.id)
    # TUẤN 08/12/2026: Sửa tại chỗ vào Đang làm ngay, không hẹn khách; không chờ điều phối xác nhận.
    assert t.assignee_id == p['technician'].id and t.status == 'DANG_LAM'
    assert t.tech_created and t.lead_source == 'GOI_THO'
    assert t.confirmed_at is not None and t.confirmed_by == p['technician'].id and tech.pending_count(db) == 0
    assert t.created_by == p['technician'].id
    steps = list(db.scalars(select(ServiceStep).where(ServiceStep.ticket_id == t.id).order_by(ServiceStep.id)))
    assert [s.action for s in steps][:2] == ['create', 'assign'] and steps[1].note.startswith(tech.NOTE)
    shots = list(db.scalars(select(Attachment).where(Attachment.entity == 'service_ticket', Attachment.entity_id == str(t.id))))
    assert [a.tag for a in shots] == ['TRUOC']


def test_bring_back_and_ink_wait_at_accepted(db, people):
    p = people
    for i, kind in enumerate(('MANG_VE', 'MUC_DINH_KY')):
        db.add(Equipment(serial=f'SN-NV{i}', customer_code='KTD-090001', model_name='HP M404', search_text=f'sn-nv{i}', created_by=p['dispatcher'].id))
        db.commit()
        t = make(db, p, kind=kind, serial=f'SN-NV{i}')
        db.expire_all()
        assert db.get(ServiceTicket, t.id).status == 'DA_NHAN'


def test_rules_photo_kind_lead_and_role(db, people):
    p = people
    for kw, code in ((dict(kind='BAO_HANH'), 'BAD_KIND'), (dict(priority='KHAN'), 'BAD_FORM')):
        with pytest.raises(BusinessError) as err:
            make(db, p, **kw)
        assert err.value.code == code
    with pytest.raises(BusinessError) as err:
        tech.create(db, p['technician'], body(), 'GOI_THO', None)
    assert err.value.code == 'PHOTO_REQUIRED'
    with pytest.raises(BusinessError) as err:
        tech.create(db, p['technician'], body(), 'KHAC', photo())
    assert err.value.code == 'LEAD_REQUIRED'
    with pytest.raises(BusinessError) as err:
        make(db, p, user=p['dispatcher'])
    assert err.value.status == 403
    assert db.scalar(select(ServiceTicket.id)) is None


def test_switch_off_blocks_create(db, people, monkeypatch):
    monkeypatch.setattr(tech, 'enabled', lambda: False)
    with pytest.raises(BusinessError) as err:
        make(db, people)
    assert err.value.code == 'DISABLED'


def test_same_machine_open_ticket_blocks_new_one(db, people):
    p = people
    db.add(Equipment(serial='SN-TT1', customer_code='KTD-090001', model_name='HP M404', search_text='sn-tt1', created_by=p['dispatcher'].id))
    db.commit()
    first = make(db, p, serial='SN-TT1')
    with pytest.raises(BusinessError) as err:
        make(db, p, user=p['other_tech'], serial='SN-TT1')
    assert err.value.code == 'DUPLICATE_OPEN' and first.number in err.value.message


def test_no_daily_limit(db, people):
    p = people
    numbers = {make(db, p).number for _ in range(4)}
    assert len(numbers) == 4


def test_no_dispatcher_confirmation_needed(db, people):
    p = people
    t = make(db, p)
    assert tech.pending_count(db) == 0
    with pytest.raises(BusinessError) as err:
        tech.confirm(db, p['dispatcher'], t.id, None)
    assert err.value.code == 'ALREADY_CONFIRMED'
    normal = service_tickets.create(db, p['dispatcher'], body())
    with pytest.raises(BusinessError) as err:
        tech.confirm(db, p['dispatcher'], normal.id, None)
    assert err.value.code == 'NOT_TECH_CREATED'


def test_flags_free_and_same_customer(db, people):
    p = people
    first = make(db, p)
    second = make(db, p)
    flags = tech.flags(db, db.get(ServiceTicket, second.id))
    assert any(first.number in f for f in flags)


def test_no_confirm_bell(db, people):
    p = people
    t = make(db, p)
    ids = lambda u: {x['id'] for x in notifications.items(db, u)}
    assert f'tech_created:{t.id}' not in ids(p['dispatcher']) | ids(p['director'])


# ---- Hoa hồng: phiếu thợ tự tạo chỉ tính khi đã xác nhận ----
from test_ns4_commissions import people as cpeople, rule, receipt, ticket, JAN, p, purchase_people  # noqa: E402,F401
from app import commissions  # noqa: E402


def test_commission_waits_for_confirmation(db, cpeople):
    c = cpeople
    rule(db, c, target='THO')
    t = ticket(db, c, number='DV-TT1', tech_created=True)
    receipt(db, c, t, 540000)
    line = lambda: [r for r in commissions.draft(db, JAN) if r['source'] == 'PHIEU_DV' and r['number'] == 'DV-TT1']
    assert not [r for r in line() if r['amount']]
    from datetime import timedelta
    t.confirmed_at, t.confirmed_by = t.created_at + timedelta(hours=2), c['dispatcher'].id
    db.commit()
    rows = line()
    assert rows and rows[0]['amount'] > 0


# ---- Màn hình ----
def _key(page, action):
    block = page[page.index(f'action="{action}"'):]
    return re.search(r'name="form_key" value="([^"]+)"', block).group(1)


def test_web_flow_fab_form_quick_customer_create(client, db, people):
    p = people
    service_login(client, p['technician'])
    home = client.get('/tho')
    assert 'data-tho-fab' in home.text and 'href="/tho/phieu-moi"' in home.text
    page = client.get('/tho/phieu-moi')
    assert page.status_code == 200 and 'Vuốt để Tạo phiếu' in page.text
    csrf = csrf_of(page.text)
    found = client.get('/tho/phieu-moi/tim-khach', params={'q': 'minh'}).json()
    assert [r['code'] for r in found['rows']] == ['KTD-090001']
    sheet_key = re.search(r'data-tpm-key="([^"]+)"', page.text).group(1)
    r = client.post('/tho/phieu-moi/khach', data=dict(csrf=csrf, form_key=sheet_key, name='Chị Lan', phone='0901000999'))
    assert r.status_code == 201, r.text
    new_code = r.json()['customer']['code']
    lan = db.get(Customer, new_code)
    assert lan.name == 'Chị Lan' and not lan.allow_debt
    assert client.get('/tho/phieu-moi/may', params={'khach': new_code}).json()['machines'] == []
    form = dict(csrf=csrf, form_key=_key(page.text, '/tho/phieu-moi'), customer_code=new_code, serial='__MOI__', new_model='HP M404',
                no_serial='1', kind='SUA_TAI_CHO', fault=['Kẹt giấy'], lead_source='GOI_THO', note='')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('may.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.customer_code == new_code))
    assert t.tech_created and t.serial.startswith('MT-') and t.symptom == 'Kẹt giấy'
    assert t.status == 'DANG_LAM' and r.headers['location'] == f'/tho/phieu/{t.id}?da_luu=1'
    assert client.get(r.headers['location']).status_code == 200
    service_login(client, p['dispatcher'])
    board = client.get('/dieu-phoi')
    assert f'data-tech-pending="{t.id}"' not in board.text and 'Thợ tự tạo · chờ xác nhận' not in board.text


def test_web_create_error_keeps_choices(client, db, people):
    p = people
    service_login(client, p['technician'])
    page = client.get('/tho/phieu-moi')
    form = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001', serial='__MOI__',
                new_model='Canon 2900', new_serial='CN-TT9', kind='SUA_TAI_CHO', fault=['In mờ'], lead_source='TAI_CHO')
    r = client.post('/tho/phieu-moi', data=form)
    assert r.status_code == 400 and 'Chụp 1 ảnh máy' in r.text
    assert 'Minh Phát' in r.text and 'value="Canon 2900"' in r.text
    assert db.scalar(select(ServiceTicket.id)) is None


def test_dispatcher_cannot_open_technician_form(client, people):
    service_login(client, people['dispatcher'])
    assert client.get('/tho/phieu-moi').status_code == 403


def test_web_ink_without_machine_goes_into_ticket(client, db, people):
    """Mực định kỳ không bắt chọn máy; tạo xong vào thẳng phiếu (TUẤN 12/12/2026)."""
    service_login(client, people['technician'])
    page = client.get('/tho/phieu-moi')
    assert 'data-tpm-machine-opt' in page.text
    form = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001',
                kind='MUC_DINH_KY', fault=['Hết mực'], lead_source='GOI_THO')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('hop.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.customer_code == 'KTD-090001'))
    assert t.kind == 'MUC_DINH_KY' and t.serial is None and t.status == 'DA_NHAN'
    assert r.headers['location'] == f'/tho/phieu/{t.id}?da_luu=1'
    assert client.get(r.headers['location']).status_code == 200


def test_web_repair_still_needs_machine(client, db, people):
    service_login(client, people['technician'])
    page = client.get('/tho/phieu-moi')
    form = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001',
                kind='MANG_VE', fault=['Kẹt giấy'], lead_source='GOI_THO')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('may.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 400 and 'Chọn máy của khách' in r.text
    assert db.scalar(select(ServiceTicket.id)) is None


def test_web_repair_on_spot_without_machine(client, db, people):
    """Khách mang hộp mực tới nạp lấy liền, gắn mực, vệ sinh: Sửa tại chỗ không bắt chọn máy (TUẤN 18/12/2026)."""
    machines = db.scalar(select(func.count()).select_from(Equipment))
    service_login(client, people['technician'])
    page = client.get('/tho/phieu-moi')
    assert 'không bắt buộc với Sửa tại chỗ' in page.text and 'Khách tới cửa hàng' in page.text
    form = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001', serial='__MOI__',
                new_model='', new_serial='', kind='SUA_TAI_CHO', fault=['Hết mực'], note='Nạp hộp mực lấy liền', lead_source='CUA_HANG')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('hop.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.customer_code == 'KTD-090001'))
    assert t.kind == 'SUA_TAI_CHO' and t.serial is None and t.status == 'DANG_LAM' and t.lead_source == 'CUA_HANG'
    assert db.scalar(select(func.count()).select_from(Equipment)) == machines
    page = client.get(r.headers['location'])
    assert page.status_code == 200 and 'Máy đã trả khách' not in page.text


def test_web_ink_blank_new_machine_is_no_machine(client, db, people):
    service_login(client, people['technician'])
    page = client.get('/tho/phieu-moi')
    form = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001', serial='__MOI__',
                new_model='', new_serial='', no_serial='1', kind='MUC_DINH_KY', fault=['In mờ'], lead_source='GOI_THO')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('hop.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.customer_code == 'KTD-090001'))
    assert t.kind == 'MUC_DINH_KY' and t.serial is None


def _walk_in(db, p, **kw):
    data = dict(customer_code='KTD-090001', kind='MANG_VE', symptom='Kẹt giấy')
    data.update(kw)
    return tech.create_walk_in(db, p['technician'], ServiceTicketIn(**data), ['DAY_NGUON'], '', 'Vỏ trầy nhẹ', photo())


def test_walk_in_goes_to_workshop_like_counter(db, people):
    """Khách mang máy tới cửa hàng, thợ nhận bằng phiếu phát sinh (TUẤN 17/12/2026): như nhận tại quầy."""
    from app.models import EquipmentCustody
    p = people
    db.add(Equipment(serial='SN-KT1', customer_code='KTD-090001', model_name='HP M404', search_text='sn-kt1', created_by=p['dispatcher'].id))
    db.commit()
    t = _walk_in(db, p, serial='SN-KT1')
    db.expire_all(); t = db.get(ServiceTicket, t.id)
    assert t.kind == 'MANG_VE' and t.status == 'TAM_DUNG' and t.hold_reason == 'CHO_SUA_XUONG' and t.counter_intake
    assert t.assignee_id == p['technician'].id and t.tech_created and t.confirmed_by == p['technician'].id and t.created_by == p['technician'].id
    eq = db.get(Equipment, 'SN-KT1')
    assert eq.custody_location == 'KHO_KY_THUAT' and eq.custody_ticket_id == t.id
    row = db.scalar(select(EquipmentCustody).where(EquipmentCustody.ticket_id == t.id))
    assert row.condition_note == 'Vỏ trầy nhẹ' and row.status == 'DA_NHAN'
    shots = list(db.scalars(select(Attachment).where(Attachment.entity == 'service_ticket', Attachment.entity_id == str(t.id))))
    assert [a.tag for a in shots] == ['NHAN_MAY']
    steps = [s.action for s in db.scalars(select(ServiceStep).where(ServiceStep.ticket_id == t.id).order_by(ServiceStep.id))]
    assert steps == ['create', 'counter_intake']
    # Cùng máy đang có phiếu mở: không nhận lần nữa.
    with pytest.raises(BusinessError) as e:
        _walk_in(db, p, serial='SN-KT1')
    assert e.value.code == 'DUPLICATE_OPEN'


def test_walk_in_rules(db, people):
    p = people
    with pytest.raises(BusinessError) as e:
        tech.create_walk_in(db, p['dispatcher'], ServiceTicketIn(customer_code='KTD-090001', kind='MANG_VE', symptom='Kẹt giấy', serial='A'),
                            ['DAY_NGUON'], '', 'Vỏ', photo())
    assert e.value.code == 'FORBIDDEN'
    with pytest.raises(BusinessError) as e:
        tech.create_walk_in(db, p['technician'], ServiceTicketIn(customer_code='KTD-090001', kind='MANG_VE', symptom='Kẹt giấy', serial='A'),
                            ['DAY_NGUON'], '', 'Vỏ', None)
    assert e.value.code == 'PHOTO_REQUIRED'
    assert db.scalar(select(ServiceTicket.id)) is None


def test_web_walk_in_new_machine_no_serial(client, db, people):
    p = people
    service_login(client, p['technician'])
    page = client.get('/tho/phieu-moi')
    assert 'Khách mang tới' in page.text and 'data-tpm-walkin' in page.text
    base = dict(csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), customer_code='KTD-090001', serial='__MOI__',
                new_model='Canon 2900', no_serial='1', kind='KHACH_TOI', fault=['In mờ'], condition_note='')
    r = client.post('/tho/phieu-moi', data=dict(base, accessories=['KHONG_CO']), files={'photo': ('may.png', d5_image(), 'image/png')})
    assert r.status_code == 400 and 'tình trạng' in r.text and 'Tình trạng khi nhận' in r.text
    assert db.scalar(select(ServiceTicket.id)) is None
    page = client.get('/tho/phieu-moi')
    form = dict(base, csrf=csrf_of(page.text), form_key=_key(page.text, '/tho/phieu-moi'), accessories=['KHONG_CO'], condition_note='Mặt trước trầy')
    r = client.post('/tho/phieu-moi', data=form, files={'photo': ('may.png', d5_image(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303, r.text
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.customer_code == 'KTD-090001'))
    assert t.counter_intake and t.tech_created and t.serial.startswith('MT-') and t.symptom == 'In mờ' and t.hold_reason == 'CHO_SUA_XUONG'
    assert r.headers['location'] == f'/tho?khach_toi={t.number}'
    home = client.get(r.headers['location'])
    assert 'data-khach-toi' in home.text and t.number in home.text
