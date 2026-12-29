"""ZNS tự gửi (TUẤN duyệt mẫu 16/12/2026): xác nhận đơn hàng, báo sửa xong, hỏi thăm sau sửa; công tắc từng mẫu, không chặn luồng."""
from datetime import datetime, timedelta

import pytest

from app import zalo_oa as oa
from app import zns_tu_gui as auto
from app.errors import BusinessError
from app.models import (AuditLog, Customer, CustomerPhone, SalesOrder, SalesOrderLine, ServiceStep, ServiceTicket, ZaloOaConfig,
                        ZnsMessage)
from app.service_sla import TZ
from test_web import service_login

NOW = datetime(2026, 12, 16, 10, tzinfo=TZ)


@pytest.fixture
def zp(db, make_user, monkeypatch):
    p = {r: make_user('zt.' + r, r) for r in ('director', 'sales', 'technician')}
    db.add_all([Customer(code='KTD-000001', name='Anh Minh', search_text='minh'),
                Customer(code='KTD-000002', name='Cty Bàn', search_text='ban'),
                Customer(code='KTD-000003', name='Khách thử', search_text='thu', is_test=True)])
    db.flush()
    db.add_all([CustomerPhone(customer_code='KTD-000001', phone='0912345678'),
                CustomerPhone(customer_code='KTD-000002', phone='0281234567'),
                CustomerPhone(customer_code='KTD-000003', phone='0987654321')])
    db.commit()
    clock = {'now': NOW}
    monkeypatch.setattr(oa, '_now', lambda: clock['now'])
    cfg = oa.config(db)
    cfg.app_id, cfg.secret_enc = '123456', oa.seal('bi-mat')
    cfg.access_enc, cfg.refresh_enc = oa.seal('tok-1'), oa.seal('ref-1')
    cfg.access_until, cfg.refresh_until = NOW + timedelta(days=5), NOW + timedelta(days=80)
    cfg.template_don_hang, cfg.template_sua_xong, cfg.template_hoi_tham = '684279', '684280', '684281'
    db.commit()
    p['clock'] = clock
    return p


class Sender:
    def __init__(self, result=(True, 'msg-1', 0)):
        self.calls, self.result = [], result

    def __call__(self, token, msg, template):
        self.calls.append((template, msg.phone, dict(msg.params)))
        return self.result


class Notes(list):
    def __call__(self, session, body, mark):
        self.append((body, mark))


def _order(db, p, code, at, number, lines=('Mực HP 107A', 'Giấy A4', 'Phí giao')):
    o = SalesOrder(number=number, customer_code=code, created_by=p['sales'].id, status='DA_CHOT', confirmed_at=at, confirmed_by=p['sales'].id,
                   subtotal=1_136_364, vat_total=113_636, total=1_250_000)
    o.lines = [SalesOrderLine(line_no=i + 1, kind='KHAC', description=d, qty=1, unit='cái', unit_price=1, amount=1, vat_amount=0)
               for i, d in enumerate(lines)]
    db.add(o)
    db.commit()
    return o


def _run(db, p, sender=None, notes=None):
    return auto.run_once(db, now_fn=lambda: p['clock']['now'], sender=sender or Sender(), notify=notes if notes is not None else Notes())


def test_switch_needs_template_connection_and_director(client, db, zp):
    p = zp
    with pytest.raises(BusinessError):
        auto.set_switch(db, p['sales'], 'DON_HANG', True)
    cfg = db.get(ZaloOaConfig, 1)
    cfg.template_sua_xong = ''
    db.commit()
    with pytest.raises(BusinessError) as e:
        auto.set_switch(db, p['director'], 'SUA_XONG', True)
    assert e.value.code == 'NO_TEMPLATE'
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    assert db.get(ZaloOaConfig, 1).auto_don_hang_since == NOW
    assert db.query(AuditLog).filter_by(action='zns.auto_on').count() == 1
    # Xóa Template ID ở trang Kết nối thì tắt luôn công tắc mẫu đó.
    cfg = db.get(ZaloOaConfig, 1)
    oa.save_settings(db, p['director'], app_id='123456', secret='', verify=None, template_hoi_tham='684281', template_nhac_muc='',
                     template_don_hang='', template_sua_xong='684280')
    assert db.get(ZaloOaConfig, 1).auto_don_hang_since is None
    # Trang: giám đốc vào được, kinh doanh không.
    service_login(client, p['sales'])
    assert client.get('/zalo-oa/tu-gui').status_code == 403
    assert client.get('/zalo-oa/nhat-ky').status_code == 403
    csrf = service_login(client, p['director'])
    html = client.get('/zalo-oa/tu-gui').text
    assert 'Xác nhận đơn hàng' in html and 'Báo sửa xong máy in' in html and 'Hỏi thăm sau sửa' in html
    r = client.post('/zalo-oa/tu-gui/cong-tac', data=dict(csrf=csrf, kind='SUA_XONG', on='1', version=str(db.get(ZaloOaConfig, 1).version)),
                    follow_redirects=False)
    assert r.status_code == 303 and 'ok=' in r.headers['location']
    db.expire_all()
    assert db.get(ZaloOaConfig, 1).auto_sua_xong_since is not None
    assert client.get('/zalo-oa/nhat-ky').status_code == 200


def test_order_confirm_queues_once_skips_and_sends_in_hours(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    _order(db, p, 'KTD-000001', NOW - timedelta(hours=1), 'DB-26-00001')          # trước lúc bật: không gửi
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=5), 'DB-26-00002')
    _order(db, p, 'KTD-000002', NOW + timedelta(minutes=6), 'DB-26-00003')         # chỉ số bàn
    _order(db, p, 'KTD-000003', NOW + timedelta(minutes=7), 'DB-26-00004')         # khách thử
    p['clock']['now'] = NOW + timedelta(minutes=10)
    sender = Sender()
    out = _run(db, p, sender)
    assert out == dict(queued=3, sent=1)
    msgs = {m.params['ma_don']: m for m in db.query(ZnsMessage).filter(ZnsMessage.kind == 'DON_HANG')}
    assert set(msgs) == {'DB-26-00002', 'DB-26-00003', 'DB-26-00004'}
    sent = msgs['DB-26-00002']
    assert sent.status == 'DA_GUI' and sent.price == 300 and sent.batch_id is None
    assert sent.params == dict(customer_name='Anh Minh', ma_don='DB-26-00002', san_pham='Mực HP 107A và 2 mặt hàng khác', tong_tien=1250000)
    assert sender.calls[0][0] == '684279'
    assert msgs['DB-26-00003'].status == 'BO' and 'di động' in msgs['DB-26-00003'].error
    assert msgs['DB-26-00004'].status == 'BO' and 'thử' in msgs['DB-26-00004'].error
    assert _run(db, p, sender) == dict(queued=0, sent=0)                            # không xếp trùng, không gửi lại
    assert len(sender.calls) == 1
    # Chốt sau 20:00: chờ tới sáng hôm sau mới gửi.
    p['clock']['now'] = NOW.replace(hour=21)
    _order(db, p, 'KTD-000001', NOW.replace(hour=20, minute=30), 'DB-26-00005')
    assert _run(db, p, sender) == dict(queued=1, sent=0)
    p['clock']['now'] = NOW.replace(hour=8, minute=1) + timedelta(days=1)
    assert _run(db, p, sender)['sent'] == 1
    stats = auto.month_stats(db, p['clock']['now'])
    assert stats['n'] == 2 and stats['fee'] == 600


def test_daily_limit_and_switch_off_drops_waiting(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    cfg = db.get(ZaloOaConfig, 1)
    auto.save_limits(db, p['director'], '1', '100.000', cfg.version)
    for i in range(3):
        _order(db, p, 'KTD-000001', NOW + timedelta(minutes=1 + i), f'DB-26-0010{i}')
    p['clock']['now'] = NOW + timedelta(minutes=5)
    notes = Notes()
    out = _run(db, p, Sender(), notes)
    assert out == dict(queued=3, sent=1)
    _run(db, p, Sender(), notes)
    assert len(notes) == 1 and 'đủ 1 tin' in notes[0][0]
    assert auto.wallet_left(db, db.get(ZaloOaConfig, 1)) == 100_000 - 300
    cfg = db.get(ZaloOaConfig, 1)
    auto.set_switch(db, p['director'], 'DON_HANG', False, cfg.version)
    left = db.query(ZnsMessage).filter(ZnsMessage.kind == 'DON_HANG', ZnsMessage.status != 'DA_GUI').all()
    assert len(left) == 2 and all(m.status == 'BO' for m in left)


def test_stop_error_pauses_notifies_once_and_resume(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=1), 'DB-26-00201')
    p['clock']['now'] = NOW + timedelta(minutes=2)
    notes = Notes()
    out = _run(db, p, Sender((False, '-124: Hết tiền ví', -124)), notes)
    assert out['sent'] == 0
    msg = db.query(ZnsMessage).filter_by(kind='DON_HANG').one()
    assert msg.status == 'CHO' and 'Hết tiền' in msg.error
    cfg = db.get(ZaloOaConfig, 1)
    assert 'Hết tiền ví' in cfg.auto_paused and len(notes) == 1
    sender = Sender()
    _run(db, p, sender, notes)
    assert sender.calls == [] and len(notes) == 1                               # đang dừng: không gửi, không nhắn lại
    auto.resume(db, p['director'])
    assert _run(db, p, sender, notes)['sent'] == 1
    # Lỗi riêng một số: tin đó Lỗi, không dừng.
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=3), 'DB-26-00202')
    _run(db, p, Sender((False, '-108: Số không dùng Zalo', -108)), notes)
    assert db.query(ZnsMessage).filter(ZnsMessage.params['ma_don'].astext == 'DB-26-00202').one().status == 'LOI'
    assert db.get(ZaloOaConfig, 1).auto_paused == ''


def _ticket(db, p, code, number, status='TAM_DUNG', hold='SUA_XONG_CHO_TRA', kind='MANG_VE'):
    t = ServiceTicket(number=number, customer_code=code, kind=kind, symptom='Kẹt giấy', status=status, hold_reason=hold,
                      assignee_id=p['technician'].id, created_by=p['sales'].id, created_at=NOW - timedelta(days=5))
    db.add(t)
    db.commit()
    return t


def test_ready_and_followup(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'SUA_XONG', True)
    old = _ticket(db, p, 'KTD-000001', 'DV-26-00001')
    db.add(ServiceStep(ticket_id=old.id, action='repair_done', from_status='DANG_LAM', to_status='TAM_DUNG', actor_id=p['technician'].id,
                       at=NOW - timedelta(hours=2)))                                    # sửa xong trước lúc bật
    t = _ticket(db, p, 'KTD-000001', 'DV-26-00002')
    db.add(ServiceStep(ticket_id=t.id, action='repair_done', from_status='DANG_LAM', to_status='TAM_DUNG', actor_id=p['technician'].id,
                       at=NOW + timedelta(minutes=3)))
    db.commit()
    p['clock']['now'] = NOW + timedelta(minutes=5)
    sender = Sender()
    assert _run(db, p, sender) == dict(queued=1, sent=1)
    msg = db.query(ZnsMessage).filter_by(kind='SUA_XONG').one()
    assert msg.ticket_id == t.id and msg.params['ngay_xong'] == '16/12/2026' and msg.price == 300 and sender.calls[0][0] == '684280'
    # Hỏi thăm: bật hôm nay, phiếu hoàn thành sau lúc bật; 9:00 ngày thứ 2 mới gửi. Tin báo sửa xong không chặn hỏi thăm.
    auto.set_switch(db, p['director'], 'HOI_THAM', True)
    done_at = NOW + timedelta(hours=1)
    t.status, t.hold_reason, t.priced_at, t.total = 'DA_DONG', '', done_at, 0
    db.add(ServiceStep(ticket_id=t.id, action='done', from_status='TAM_DUNG', to_status='HOAN_THANH', actor_id=p['technician'].id, at=done_at))
    db.commit()
    p['clock']['now'] = (NOW + timedelta(days=2)).replace(hour=8, minute=30)
    assert _run(db, p, sender)['queued'] == 0
    p['clock']['now'] = (NOW + timedelta(days=2)).replace(hour=9, minute=1)
    assert _run(db, p, sender) == dict(queued=1, sent=1)
    follow = db.query(ZnsMessage).filter_by(kind='HOI_THAM').one()
    assert follow.ticket_id == t.id and follow.price == 800 and sender.calls[-1][0] == '684281'
    # Đợt Hỏi thăm duyệt tay không lấy lại khách/phiếu này.
    assert oa.candidates_hoi_tham(db, p['clock']['now'].date(), p['clock']['now']) == []
    assert _run(db, p, sender)['queued'] == 0


def test_run_does_nothing_when_all_off(db, zp):
    p = zp
    _order(db, p, 'KTD-000001', NOW, 'DB-26-00301')
    assert _run(db, p) == dict(queued=0, sent=0)
    assert db.query(ZnsMessage).count() == 0


def test_send_one_keeps_number_params(monkeypatch):
    seen = {}
    monkeypatch.setattr(oa, '_post_json', lambda url, body, headers, timeout=20: seen.update(body) or dict(error=0, data=dict(msg_id='m')))
    msg = ZnsMessage(phone='0912345678', params=dict(customer_name='Anh Minh', ma_don='DB-26-00001', san_pham='Mực', tong_tien=1250000),
                     tracking_id='t-1')
    assert oa.send_one('tok', msg, '684279') == (True, 'm', 0)
    assert seen['template_data'] == dict(customer_name='Anh Minh', ma_don='DB-26-00001', san_pham='Mực', tong_tien=1250000)
    assert seen['phone'] == '84912345678' and seen['template_id'] == '684279'


# ---------- 29/12/2026: app tự đủ, không cần Office AI ONE ----------

REF1 = '0b8f2a8e-1111-4c5d-9e0f-123456789ab1'


@pytest.fixture
def one(monkeypatch):
    """ONE giả đã nối: chỉ nhận nhật ký đã gửi và kết quả lượt cũ; app hỏi đường khác là sai. state['down'] = ONE tắt."""
    from app import one_outbox
    state = dict(results=[], logs=[], down=False)

    def fake(method, path, body=None, timeout=15):
        if state['down']:
            raise one_outbox.OneError('Không gọi được ONE: URLError')
        if path == '/ext/v1/sent-log':
            state['logs'].extend(body['items'])
            return {'stored': len(body['items'])}
        if path.startswith('/ext/v1/followups/') and path.endswith('/result'):
            state['results'].append((path.split('/')[4], body['result']))
            return {'ok': True}
        raise AssertionError(path)
    monkeypatch.setattr(one_outbox, '_request', fake)
    monkeypatch.setattr(one_outbox, 'configured', lambda: True)
    return state


def _done_ticket(db, p, code, number, days_ago=3):
    t = _ticket(db, p, code, number, status='DA_DONG', hold='')
    t.priced_at, t.total = NOW - timedelta(days=days_ago), 0
    db.commit()
    return t


def test_order_confirm_dropped_when_order_cancelled_while_waiting(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    o = _order(db, p, 'KTD-000001', NOW.replace(hour=21), 'DB-26-00501')   # chốt ngoài giờ: tin chờ sáng mai
    p['clock']['now'] = NOW.replace(hour=21, minute=5)
    assert _run(db, p) == dict(queued=1, sent=0)
    o.status = 'DA_HUY'
    db.commit()
    p['clock']['now'] = (NOW + timedelta(days=1)).replace(hour=8, minute=1)
    sender = Sender()
    assert _run(db, p, sender)['sent'] == 0 and sender.calls == []
    msg = db.query(ZnsMessage).filter_by(order_id=o.id).one()
    assert msg.status == 'BO' and 'đã chốt' in msg.error


def test_log_page_shows_paused(client, db, zp):
    p = zp
    cfg = db.get(ZaloOaConfig, 1)
    cfg.auto_paused = 'Zalo báo lỗi -124: token hết hạn'
    db.commit()
    service_login(client, p['director'])
    html = client.get('/zalo-oa/nhat-ky').text
    assert 'Tự gửi đang dừng' in html and 'token hết hạn' in html


def test_zalo_site_menu_has_oa_pages(client, db, zp):
    """TUẤN 24/12/2026: trang quản lý tin Zalo OA nằm trong menu zalo.quanlythanhduc.com, chỉ một mục sáng."""
    zalo = {'host': 'zalo.testserver', 'accept': 'text/html'}
    service_login(client, zp['director'])
    r = client.get('/zalo-oa/tu-gui', headers=zalo)
    assert r.status_code == 200 and 'Thành Đức Zalo' in r.text
    for href in ('/zalo-oa/tu-gui', '/zalo-oa/dot', '/zalo-oa/nhat-ky', '/zalo/hop-thu'):
        assert f'href="{href}"' in r.text, href
    from app.web import nav, sites
    site = dict(sites.SITES['zalo'], key='zalo')
    for path, want in (('/zalo-oa/tu-gui', '/zalo-oa/tu-gui'), ('/zalo-oa/nhat-ky', '/zalo-oa/nhat-ky'),
                       ('/zalo-oa', '/zalo-oa'), ('/zalo-oa/dot/3', '/zalo-oa/dot')):
        m = nav.site_menu(zp['director'], path, None, site)
        on = [i['href'] for g in m['groups'] for i in g['items'] if i['active']]
        assert on == [want], (path, on)
    # Bán hàng chỉ thấy Đợt tin ZNS trong nhóm Zalo OA (quyền như trang chính).
    m = nav.site_menu(zp['sales'], '/zalo-oa/dot', None, site)
    oa = [i['href'] for g in m['groups'] if g['label'] == 'Zalo OA' for i in g['items']]
    assert oa == ['/zalo-oa/dot']


@pytest.mark.parametrize('down', [False, True])
def test_ba_loai_tin_tu_gui_khong_can_one(db, zp, one, down):
    """ONE chạy hay tắt, cả ba loại tin đều gửi ngay; ONE chạy thì được báo số, app không hỏi công tắc hay danh sách của ONE."""
    p = zp
    one['down'] = down
    for kind in ('DON_HANG', 'SUA_XONG', 'HOI_THAM'):
        auto.set_switch(db, p['director'], kind, True)
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=1), 'DB-26-00601')
    t = _ticket(db, p, 'KTD-000001', 'DV-26-00601')
    db.add(ServiceStep(ticket_id=t.id, action='repair_done', from_status='DANG_LAM', to_status='TAM_DUNG', actor_id=p['technician'].id,
                       at=NOW + timedelta(minutes=1)))
    db.commit()
    _done_ticket(db, p, 'KTD-000001', 'DV-26-00602', days_ago=0)
    p['clock']['now'] = NOW + timedelta(days=0, minutes=2)
    sender = Sender()
    assert _run(db, p, sender)['sent'] == 2
    p['clock']['now'] = NOW + timedelta(days=2)
    assert _run(db, p, sender)['sent'] == 1
    assert sorted(c[0] for c in sender.calls) == ['684279', '684280', '684281']
    assert sorted(i['kind'] for i in one['logs']) == ([] if down else ['zns_followup', 'zns_order_confirm', 'zns_repair_done'])


def test_hoi_tham_cho_gui_bo_khi_khach_vua_nhan_tin_one(db, zp, one):
    from app.models import OneOutbox
    p = zp
    auto.set_switch(db, p['director'], 'HOI_THAM', True)
    db.add_all([ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status='CHO', tracking_id='td-cho-1', created_at=NOW),
                OneOutbox(one_id=REF1, customer_code='KTD-000001', kind='collect', result='sent', created_at=NOW)])
    db.commit()
    sender = Sender()
    assert _run(db, p, sender)['sent'] == 0 and sender.calls == []
    msg = db.query(ZnsMessage).filter_by(tracking_id='td-cho-1').one()
    assert msg.status == 'BO' and 'Office AI ONE' in msg.error


def test_luot_one_giao_truoc_day_van_bao_ket_qua(db, zp, one):
    """Tin còn mang one_ref từ trước khi tách: ONE tắt thì chưa đánh dấu, ONE chạy lại thì báo một lần."""
    p = zp
    db.add(ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status='DA_GUI', tracking_id='td-cu-2',
                      one_ref=REF1, sent_at=NOW))
    db.commit()
    one['down'] = True
    assert 'reported' not in _run(db, p)
    one['down'] = False
    assert _run(db, p).get('reported') == 1 and one['results'] == [(REF1, 'sent')]
    assert 'reported' not in _run(db, p)


def test_tin_ket_qua_30_phut_bao_giam_doc_mot_lan(db, zp):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    db.add(ZnsMessage(kind='DON_HANG', customer_code='KTD-000001', phone='0912345678', status='CHO', tracking_id='td-ket', created_at=NOW,
                      error='-1: Zalo bận'))
    db.commit()
    notes = Notes()
    for minutes in (10, 31, 50):
        auto._warn_stuck(db, NOW + timedelta(minutes=minutes), notes)
    assert len(notes) == 2 and 'quá 30 phút' in notes[0][0] and 'Zalo bận' in notes[0][0] and notes[0][1] == notes[1][1]  # cùng mốc: gửi một lần


def test_tin_cho_cua_loai_dang_tat_thi_bo_khong_gui(db, zp):
    """Tin lọt vào hàng chờ sau khi tắt loại đó: vòng gửi kiểm lại từng tin."""
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    db.add(ZnsMessage(kind='SUA_XONG', customer_code='KTD-000001', phone='0912345678', status='CHO', tracking_id='td-tat', created_at=NOW))
    db.commit()
    sender = Sender()
    _run(db, p, sender)
    assert sender.calls == []
    m = db.query(ZnsMessage).filter_by(tracking_id='td-tat').one()
    assert (m.status, m.error) == ('BO', 'Đã tắt tự gửi mẫu này.')
