"""Zalo OA + tin ZNS (TUẤN 11/12/2026): kết nối OA, đợt tin hỏi thăm / nhắc mực, kinh doanh lập, giám đốc duyệt rồi mới gửi."""
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from app import zalo_oa as svc
from app.errors import BusinessError
from app.models import (AuditLog, Customer, CustomerPhone, OneOutbox, ServiceTicket, ZaloChat, ZaloOaConfig, ZnsBatch, ZnsBlock, ZnsMessage)
from app.service_sla import TZ
from test_web import service_login

TODAY = date(2026, 12, 14)  # thứ Hai
NOW = datetime(2026, 12, 14, 10, tzinfo=TZ)


@pytest.fixture
def zp(db, make_user, monkeypatch):
    p = {r: make_user('z1.' + r, r) for r in ('director', 'sales', 'technician', 'finance')}
    db.add_all([Customer(code='KTD-000001', name='Công ty TNHH In Ấn Minh Phát Bình Tân Rất Dài', search_text='minh phat'),
                Customer(code='KTD-000002', name='Chị Lan', search_text='lan')])
    db.flush()
    db.add_all([CustomerPhone(customer_code='KTD-000001', phone='0281234567'),            # bàn: không gửi được
                CustomerPhone(customer_code='KTD-000001', phone='0912345678', is_contact=True),
                CustomerPhone(customer_code='KTD-000002', phone='0987654321')])
    db.commit()
    monkeypatch.setattr(svc, '_now', lambda: NOW)
    monkeypatch.setattr(svc, 'start_send', lambda batch_id: None)
    return p


def _ticket(db, p, code, days_ago, kind='SUA_TAI_CHO', n=[0]):
    n[0] += 1
    at = datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time(), TZ) + timedelta(hours=9)
    t = ServiceTicket(number=f'DV-26-{n[0]:05d}', customer_code=code, kind=kind, symptom='Kẹt giấy', status='DA_DONG',
                      assignee_id=p['technician'].id, created_by=p['sales'].id, priced_at=at, total=0, created_at=at)
    db.add(t)
    db.commit()
    return t


def _connect(db):
    cfg = svc.config(db)
    cfg.app_id, cfg.secret_enc = '123456', svc.seal('bi-mat')
    cfg.access_enc, cfg.refresh_enc = svc.seal('tok-1'), svc.seal('ref-1')
    cfg.access_until, cfg.refresh_until = NOW + timedelta(hours=10), NOW + timedelta(days=80)
    cfg.template_hoi_tham, cfg.template_nhac_muc = '111', '222'
    db.commit()


def test_phone_seal_and_verify_code():
    assert svc.zalo_phone('0912 345 678') == '84912345678'
    assert svc.zalo_phone('84912345678') == '84912345678'
    assert svc.zalo_phone('0281234567') is None and svc.zalo_phone('091234') is None
    assert svc.seal('abc') != 'abc' and svc.unseal(svc.seal('abc')) == 'abc' and svc.unseal('rác') == ''
    assert svc.verify_code('<meta name="zalo-platform-site-verification" content="AbC_123-x" />') == 'AbC_123-x'
    assert svc.verify_code('zalo_verifierQ1w2E3r4.html') == 'Q1w2E3r4'
    with pytest.raises(BusinessError):
        svc.verify_code('<script>alert(1)</script>')


def test_settings_connect_only_director(client, db, zp, monkeypatch):
    p = zp
    csrf = service_login(client, p['sales'])
    assert client.get('/zalo-oa').status_code == 403
    assert client.get('/zalo-oa/dot').status_code == 200            # kinh doanh vào được đợt tin
    csrf = service_login(client, p['director'])
    assert 'Chưa cài app Zalo' in client.get('/zalo-oa').text
    r = client.post('/zalo-oa', data=dict(csrf=csrf, app_id='123456', secret='bi-mat', verify='zalo_verifierQ1w2E3r4.html',
                                          template_hoi_tham='111', template_nhac_muc='', version='1'), follow_redirects=False)
    assert r.status_code == 303 and 'ok=' in r.headers['location']
    cfg = db.get(ZaloOaConfig, 1)
    db.refresh(cfg)
    assert cfg.secret_enc and 'bi-mat' not in cfg.secret_enc and svc.unseal(cfg.secret_enc) == 'bi-mat'
    html = client.get('/zalo-oa').text
    assert 'bi-mat' not in html and 'https://quanlythanhduc.com/zalo-oa/callback' in html
    log = db.query(AuditLog).filter_by(action='zalo_oa.settings').one()
    assert 'bi-mat' not in str(log.after)
    # Xác thực domain: file + thẻ meta trang chủ cho người chưa đăng nhập.
    assert 'Q1w2E3r4' in client.get('/zalo_verifierQ1w2E3r4.html').text
    assert client.get('/zalo_verifierKHAC1234.html').status_code == 404
    client.cookies.clear()
    home = client.get('/', follow_redirects=False)
    assert home.status_code == 200 and 'content="Q1w2E3r4"' in home.text
    # Kết nối: PKCE + state, đổi code lấy token.
    csrf = service_login(client, p['director'])
    r = client.post('/zalo-oa/ket-noi', data=dict(csrf=csrf), follow_redirects=False)
    url = r.headers['location']
    assert url.startswith(svc.OAUTH_URL)
    q = parse_qs(urlsplit(url).query)
    assert q['app_id'] == ['123456'] and q['code_challenge'][0] and q['redirect_uri'] == ['https://quanlythanhduc.com/zalo-oa/callback']
    calls = []

    def fake_form(url, data, headers, timeout=20):
        calls.append((url, data, headers))
        return dict(access_token='tok-1', refresh_token='ref-1', expires_in='90000')
    monkeypatch.setattr(svc, '_post_form', fake_form)
    assert 'loi=' in client.get('/zalo-oa/callback?code=abc&state=sai', follow_redirects=False).headers['location']
    r = client.post('/zalo-oa/ket-noi', data=dict(csrf=csrf), follow_redirects=False)
    state = parse_qs(urlsplit(r.headers['location']).query)['state'][0]
    r = client.get(f'/zalo-oa/callback?code=abc&state={state}&oa_id=999', follow_redirects=False)
    assert 'ok=' in r.headers['location']
    assert calls[0][1]['grant_type'] == 'authorization_code' and calls[0][1]['code_verifier'] and calls[0][2] == {'secret_key': 'bi-mat'}
    db.refresh(cfg)
    assert svc.state(cfg) == 'DA_KET_NOI' and cfg.oa_id == '999' and svc.unseal(cfg.access_enc) == 'tok-1'


def test_refresh_token_used_once_and_network_error_keeps_it(db, zp, monkeypatch):
    _connect(db)
    cfg = svc.config(db)
    cfg.access_until = NOW - timedelta(minutes=1)
    db.commit()
    monkeypatch.setattr(svc, '_post_form', lambda *a, **k: dict(error=-1, message='mạng'))
    with pytest.raises(BusinessError):
        svc.access_token(db)
    assert svc.unseal(cfg.refresh_enc) == 'ref-1'                  # lỗi mạng: giữ refresh token
    monkeypatch.setattr(svc, '_post_form', lambda url, data, headers, timeout=20: dict(access_token='tok-2', refresh_token='ref-2', expires_in='90000')
                        if data['refresh_token'] == 'ref-1' else dict(error=-14014, error_description='invalid'))
    assert svc.access_token(db) == 'tok-2' and svc.unseal(cfg.refresh_enc) == 'ref-2'
    cfg.access_until = NOW - timedelta(minutes=1)
    cfg.refresh_enc = svc.seal('ref-cu')                             # token cũ đã dùng
    db.commit()
    with pytest.raises(BusinessError):
        svc.access_token(db)
    assert svc.state(cfg) == 'CHUA_KET_NOI'


def test_hoi_tham_batch_sales_make_director_approves(client, db, zp, monkeypatch):
    p = zp
    _connect(db)
    t1 = _ticket(db, p, 'KTD-000001', 3)
    _ticket(db, p, 'KTD-000002', 10)                                   # quá 7 ngày: không hỏi
    _ticket(db, p, 'KTD-000002', 1)                                    # mới 1 ngày: chưa hỏi
    _ticket(db, p, 'KTD-000002', 4, kind='MUC_DINH_KY')               # giao mực: không hỏi thăm sửa
    csrf = service_login(client, p['sales'])
    r = client.post('/zalo-oa/dot/moi', data=dict(csrf=csrf, kind='HOI_THAM'), follow_redirects=False)
    assert r.status_code == 303
    batch = db.query(ZnsBatch).one()
    msg = batch.messages[0]
    assert len(batch.messages) == 1 and msg.ticket_id == t1.id and msg.phone == '0912345678'
    assert msg.params['ma_phieu'] == t1.number and msg.params['ngay_xong'] == (TODAY - timedelta(days=3)).strftime('%d/%m/%Y')
    assert len(msg.params['customer_name']) <= svc.NAME_MAX
    page = client.get(f'/zalo-oa/dot/{batch.id}').text
    assert 'Chờ giám đốc duyệt' in page and 'Duyệt và gửi' not in page
    # Đang có đợt mở thì không lập đợt trùng.
    r = client.post('/zalo-oa/dot/moi', data=dict(csrf=csrf, kind='HOI_THAM'), follow_redirects=False)
    assert 'loi=' in r.headers['location']
    # Kinh doanh không duyệt được.
    r = client.post(f'/zalo-oa/dot/{batch.id}/duyet', data=dict(csrf=csrf, version=batch.version), follow_redirects=False)
    assert 'loi=' in r.headers['location']
    db.refresh(batch)
    assert batch.status == 'CHO_DUYET'
    sent = []

    def fake_send(token, m, template_id):
        sent.append((token, svc.zalo_phone(m.phone), template_id, dict(m.params)))
        return True, 'msg-1', 0
    monkeypatch.setattr(svc, 'start_send', lambda batch_id: svc.send_batch(db, batch_id, sender=fake_send, now_fn=lambda: NOW))
    csrf = service_login(client, p['director'])
    assert 'Duyệt và gửi 1 tin' in client.get(f'/zalo-oa/dot/{batch.id}').text
    r = client.post(f'/zalo-oa/dot/{batch.id}/duyet', data=dict(csrf=csrf, version=batch.version), follow_redirects=False)
    assert 'ok=' in r.headers['location']
    db.refresh(batch)
    db.refresh(msg)
    assert batch.status == 'XONG' and batch.approved_by == p['director'].id
    assert msg.status == 'DA_GUI' and msg.msg_id == 'msg-1'
    assert sent == [('tok-1', '84912345678', '111', msg.params)]
    assert db.query(AuditLog).filter_by(action='zns.batch_approve').count() == 1
    # Đã gửi phiếu này rồi: đợt sau không có ai.
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'HOI_THAM')
    assert exc.value.code == 'EMPTY'


def test_block_opt_out_and_toggle(client, db, zp):
    p = zp
    _connect(db)
    _ticket(db, p, 'KTD-000001', 3)
    _ticket(db, p, 'KTD-000002', 3)
    batch = svc.create_batch(db, p['sales'], 'HOI_THAM')
    a, b = batch.messages
    svc.toggle(db, p['sales'], a.id, False)
    assert a.status == 'BO'
    svc.block(db, p['sales'], b.id, 'Khách nói không cần')
    assert b.status == 'BO' and db.get(ZnsBlock, '0987654321') is not None
    svc.drop_batch(db, p['sales'], batch.id)
    assert batch.status == 'DA_BO'
    # Lập lại: khách đã chặn không lên; khách nhắn bot "ngừng nhận" cũng không lên.
    db.add(ZaloChat(chat_id='c1', chat_type='PRIVATE', customer_code='KTD-000001', opt_out_at=NOW))
    db.commit()
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'HOI_THAM')
    assert exc.value.code == 'EMPTY'
    with pytest.raises(BusinessError):
        svc.toggle(db, p['finance'], a.id, True)


def test_stop_error_pauses_and_hours(db, zp):
    p = zp
    _connect(db)
    _ticket(db, p, 'KTD-000001', 3)
    _ticket(db, p, 'KTD-000002', 3)
    batch = svc.create_batch(db, p['sales'], 'HOI_THAM')
    with pytest.raises(BusinessError) as exc:
        svc.approve(db, p['director'], batch.id, now=NOW.replace(hour=21))
    assert exc.value.code == 'OUT_OF_HOURS'
    svc.approve(db, p['director'], batch.id)
    results = iter([(False, '-100: số không dùng Zalo', -100), (False, '-223: hết hạn mức', -223)])
    svc.send_batch(db, batch.id, sender=lambda *a: next(results), now_fn=lambda: NOW)
    db.refresh(batch)
    first, second = batch.messages
    assert first.status == 'LOI' and second.status == 'CHO' and batch.status == 'TAM_DUNG' and '-223' in batch.note
    svc.approve(db, p['director'], batch.id)                            # Gửi tiếp
    svc.send_batch(db, batch.id, sender=lambda *a: (True, 'm2', 0), now_fn=lambda: NOW)
    db.refresh(batch)
    assert second.status == 'DA_GUI' and batch.status == 'XONG'
    assert db.query(AuditLog).filter_by(action='zns.batch_resume').count() == 1


def test_nhac_muc_from_ink_list_once_per_cycle(db, zp, monkeypatch):
    p = zp
    _connect(db)
    for days in (110, 80, 50):                                       # nhịp 30, lần cuối 50 ngày trước → cần gọi
        _ticket(db, p, 'KTD-000002', days, kind='MUC_DINH_KY')
    batch = svc.create_batch(db, p['sales'], 'NHAC_MUC')
    (msg,) = batch.messages
    assert msg.customer_code == 'KTD-000002' and msg.params == dict(customer_name='Chị Lan', ma_khach='KTD-000002', so_ngay='50',
                                                                     ngay_lan_truoc=(TODAY - timedelta(days=50)).strftime('%d/%m/%Y'))
    svc.approve(db, p['director'], batch.id)
    svc.send_batch(db, batch.id, sender=lambda *a: (True, 'm', 0), now_fn=lambda: NOW)
    # Hai tuần sau khách vẫn chưa lấy mực: không nhắc lần hai trong cùng nhịp.
    later = NOW + timedelta(days=14)
    monkeypatch.setattr(svc, '_now', lambda: later)
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'NHAC_MUC')
    assert exc.value.code == 'EMPTY'


def test_create_needs_template(db, zp):
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, zp['sales'], 'NHAC_MUC')
    assert exc.value.code == 'NO_TEMPLATE'
    with pytest.raises(BusinessError):
        svc.create_batch(db, zp['technician'], 'HOI_THAM')


def test_one_decides_only_when_connected(monkeypatch):
    from app import one_outbox
    for flag, url, key, want in ((True, 'http://one-api:8000', 'k', True), (True, '', 'k', False), (True, 'http://one-api:8000', '', False),
                                 (False, 'http://one-api:8000', 'k', False)):
        settings = one_outbox.get_settings().model_copy(update=dict(one_quyet_nhac=flag, one_url=url, one_outbox_key=key))
        monkeypatch.setattr(one_outbox, 'get_settings', lambda s=settings: s)
        assert one_outbox.one_decides() is want


def test_one_decides_blocks_ink_batch_keeps_hoi_tham(client, db, zp, monkeypatch):
    """TUẤN 14/12/2026 "ONE quyết, app chỉ gửi": nhắc mực do ONE chọn khách, app không lập/gửi đợt ZNS nhắc mực riêng."""
    from app import one_outbox
    p = zp
    _connect(db)
    for days in (110, 80, 50):
        _ticket(db, p, 'KTD-000002', days, kind='MUC_DINH_KY')
    old = svc.create_batch(db, p['sales'], 'NHAC_MUC')          # đợt lập trước khi bật
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    with pytest.raises(BusinessError) as exc:
        svc.approve(db, p['director'], old.id)
    assert exc.value.code == 'ONE_DECIDES'
    db.rollback()
    svc.drop_batch(db, p['director'], old.id)
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'NHAC_MUC')
    assert exc.value.code == 'ONE_DECIDES'
    db.rollback()
    service_login(client, p['sales'])
    page = client.get('/zalo-oa/dot').text
    assert 'Office AI ONE đang quyết khách nhắc mực' in page
    t = _ticket(db, p, 'KTD-000001', 3)
    ref = '11111111-2222-4333-8444-555555555555'
    monkeypatch.setattr(one_outbox, '_request', lambda method, path, body=None, timeout=15: {   # TUẤN 16/12: ONE chọn khách hỏi thăm
        'paused': False, 'items': [dict(id=ref, customer_code='KTD-000001', ticket_external_id=str(t.id), completed_at='x')]})
    [msg] = svc.create_batch(db, p['sales'], 'HOI_THAM').messages
    assert msg.one_ref == ref and msg.ticket_id == t.id


def test_one_message_counts_in_gap(db, zp):
    """Khách vừa nhận tin ONE qua Zalo Bot (one_outbox) thì 7 ngày không nhận thêm ZNS; tin chưa gửi được thì không tính."""
    p = zp
    _connect(db)
    _ticket(db, p, 'KTD-000001', 3)
    db.add(OneOutbox(one_id='00000000-0000-0000-0000-000000000001', customer_code='KTD-000001', kind='collect', result='no_chat'))
    db.commit()
    assert svc._recent(db, ['KTD-000001'], NOW) == set()
    db.add(OneOutbox(one_id='00000000-0000-0000-0000-000000000002', customer_code='KTD-000001', kind='collect', result='sent',
                     created_at=NOW - timedelta(days=2)))
    db.commit()
    assert svc._recent(db, ['KTD-000001'], NOW) == {'KTD-000001'}
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'HOI_THAM')
    assert exc.value.code == 'EMPTY'


def test_approved_ink_batch_stops_when_one_decides(client, db, zp, monkeypatch):
    """Review #524 M1: đợt nhắc mực đã duyệt trước khi bật ONE quyết không gửi tiếp; đợt tạm dừng thì bỏ được."""
    from app import one_outbox
    p = zp
    _connect(db)
    for days in (110, 80, 50):
        _ticket(db, p, 'KTD-000002', days, kind='MUC_DINH_KY')
    batch = svc.create_batch(db, p['sales'], 'NHAC_MUC')
    svc.approve(db, p['director'], batch.id)                     # start_send giả: chưa gửi, đợt DANG_GUI
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    sent = []
    svc.send_batch(db, batch.id, sender=lambda *a: sent.append(a) or (True, 'm', 0), now_fn=lambda: NOW)
    db.refresh(batch)
    (msg,) = batch.messages
    assert sent == [] and msg.status == 'BO' and msg.error == svc.ONE_NOTE and batch.status == 'XONG'
    # Đợt tạm dừng (hết giờ) rồi bật ONE quyết: không Gửi tiếp được nhưng bỏ được.
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: False)
    later = NOW + timedelta(days=40)
    monkeypatch.setattr(svc, '_now', lambda: later)
    _ticket(db, p, 'KTD-000002', 1, kind='MUC_DINH_KY')
    for days in (130, 100, 70):
        _ticket(db, p, 'KTD-000001', days - 40, kind='MUC_DINH_KY')
    paused = svc.create_batch(db, p['sales'], 'NHAC_MUC', now=later)
    paused.status, paused.approved_at, paused.approved_by = 'TAM_DUNG', later, p['director'].id
    db.commit()
    with pytest.raises(BusinessError):
        svc.drop_batch(db, p['director'], paused.id)             # công tắc tắt: luật cũ, không bỏ đợt tạm dừng
    db.rollback()
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    service_login(client, p['director'])
    assert 'Đóng đợt (ONE đã nhận nhắc mực)' in client.get(f'/zalo-oa/dot/{paused.id}').text
    closed = svc.drop_batch(db, p['director'], paused.id)
    assert closed.status == 'XONG' and closed.note == svc.ONE_NOTE
    assert {m.status for m in closed.messages} == {'BO'} and not svc._recent(db, ['KTD-000001'], later)


def test_send_skips_customer_who_just_got_one_message(db, zp, monkeypatch):
    """Tin ONE gửi sau khi lập đợt (kể cả đang gửi, result rỗng) thì tin ZNS của khách đó bị bỏ lúc gửi."""
    p = zp
    _connect(db)
    _ticket(db, p, 'KTD-000001', 3)
    batch = svc.create_batch(db, p['sales'], 'HOI_THAM')
    svc.approve(db, p['director'], batch.id)
    db.add(OneOutbox(one_id='00000000-0000-0000-0000-000000000003', customer_code='KTD-000001', kind='collect', result=''))
    db.commit()
    sent = []
    svc.send_batch(db, batch.id, sender=lambda *a: sent.append(a) or (True, 'm', 0), now_fn=lambda: NOW)
    (msg,) = batch.messages
    db.refresh(msg)
    assert sent == [] and msg.status == 'BO' and 'Office AI ONE' in msg.error
    assert svc._recent(db, ['KTD-000001'], NOW) == {'KTD-000001'}
