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


# ---------- 0130: nối Office AI ONE (TUẤN 16/12/2026: giữ tự gửi, ONE chọn khách hỏi thăm + công tắc từng loại) ----------

REF1 = '0b8f2a8e-1111-4c5d-9e0f-123456789ab1'
REF2 = '0b8f2a8e-1111-4c5d-9e0f-123456789ab2'
REF3 = '0b8f2a8e-1111-4c5d-9e0f-123456789ab3'


@pytest.fixture
def one(monkeypatch):
    """ONE giả: công tắc, danh sách hỏi thăm giao app, ghi lại kết quả và nhật ký đã gửi."""
    from app import one_outbox, one_switches
    one_switches._cache.update(at=None, value=None)
    state = dict(switches={'zns_followup': True, 'zns_order_confirm': True, 'zns_repair_done': True},
                 take=dict(paused=False, items=[]), takes=0, results=[], logs=[], down=False)

    def fake(method, path, body=None, timeout=15):
        if path == '/ext/v1/send-switches':
            return {'switches': state['switches']}
        if path == '/ext/v1/sent-log':
            state['logs'].extend(body['items'])
            return {'stored': len(body['items'])}
        if path == '/ext/v1/followups/take':
            state['takes'] += 1
            return state['take']
        if path.endswith('/result'):
            if state['down']:
                raise one_outbox.OneError('Không gọi được ONE: URLError')
            state['results'].append((path.split('/')[4], body['result']))
            return {'ok': True}
        raise AssertionError(path)
    monkeypatch.setattr(one_outbox, '_request', fake)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    monkeypatch.setattr(one_outbox, 'configured', lambda: True)
    yield state
    one_switches._cache.update(at=None, value=None)


def _done_ticket(db, p, code, number, days_ago=3):
    t = _ticket(db, p, code, number, status='DA_DONG', hold='')
    t.priced_at, t.total = NOW - timedelta(days=days_ago), 0
    db.commit()
    return t


def test_one_picks_followups_and_gets_results(db, zp, one):
    p = zp
    auto.set_switch(db, p['director'], 'HOI_THAM', True)
    t1 = _done_ticket(db, p, 'KTD-000001', 'DV-26-00011')
    t2 = _done_ticket(db, p, 'KTD-000002', 'DV-26-00012')              # chỉ có số bàn
    one['take'] = dict(paused=False, items=[
        dict(id=REF1, ticket_external_id=str(t1.id), customer_code='KTD-000001'),
        dict(id=REF2, ticket_external_id=str(t2.id), customer_code='KTD-000002'),
        dict(id=REF3, ticket_external_id='999999', customer_code='KTD-000001'),   # phiếu app không có
        dict(id='khong-phai-uuid', ticket_external_id=str(t1.id), customer_code='KTD-000001')])
    sender = Sender()
    out = _run(db, p, sender)
    assert out['queued'] == 1 and out['sent'] == 1 and out['reported'] == 1
    msg = db.query(ZnsMessage).filter_by(kind='HOI_THAM').one()
    assert msg.one_ref == REF1 and msg.ticket_id == t1.id and msg.one_reported_at is not None and sender.calls[0][0] == '684281'
    assert sorted(one['results']) == sorted([(REF2, 'no_phone'), (REF3, 'dropped'), (REF1, 'sent')])
    assert [(i['kind'], i['status']) for i in one['logs']] == [('zns_followup', 'sent')]
    # ONE giao lại đúng lượt đã xếp: không gửi lần hai, không báo lại.
    one['take'] = dict(paused=False, items=[dict(id=REF1, ticket_external_id=str(t1.id), customer_code='KTD-000001')])
    assert _run(db, p, sender) == dict(queued=0, sent=0)
    assert len(sender.calls) == 1 and len(one['results']) == 3
    # Ngoài giờ gửi không lấy khách từ ONE.
    takes = one['takes']
    p['clock']['now'] = NOW.replace(hour=21)
    _run(db, p, sender)
    assert one['takes'] == takes


def test_one_paused_or_tick_skipped_followup_reported(db, zp, one):
    p = zp
    auto.set_switch(db, p['director'], 'HOI_THAM', True)
    t1 = _done_ticket(db, p, 'KTD-000001', 'DV-26-00021')
    one['take'] = dict(paused=True, items=[])
    assert _run(db, p)['queued'] == 0
    # Khách đã nhận tin chăm sóc trong 7 ngày → app bỏ, báo ONE "blocked"; ONE lỗi mạng thì lượt sau báo lại.
    db.add(ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status='DA_GUI', tracking_id='td-cu-1',
                      sent_at=NOW - timedelta(days=1)))
    db.commit()
    one['take'] = dict(paused=False, items=[dict(id=REF1, ticket_external_id=str(t1.id), customer_code='KTD-000001')])
    _run(db, p)
    assert one['results'] == [(REF1, 'blocked')] and not db.query(ZnsMessage).filter_by(one_ref=REF1).count()


def test_one_followup_dropped_when_queue_expires_reports_after_outage(db, zp, one):
    p = zp
    auto.set_switch(db, p['director'], 'HOI_THAM', True)
    t1 = _done_ticket(db, p, 'KTD-000001', 'DV-26-00031')
    one['take'] = dict(paused=False, items=[dict(id=REF1, ticket_external_id=str(t1.id), customer_code='KTD-000001')])
    one['switches'] = {'zns_followup': False, 'zns_order_confirm': True, 'zns_repair_done': True}
    assert _run(db, p)['sent'] == 0
    msg = db.query(ZnsMessage).filter_by(one_ref=REF1).one()
    assert msg.status == 'CHO' and one['results'] == []                # đang tạm dừng ở ONE: giữ chờ, chưa báo
    msg.created_at = NOW                                                # created_at mặc định là giờ thật của máy chạy test
    db.commit()
    one['take'] = dict(paused=False, items=[])
    one['down'] = True
    p['clock']['now'] = NOW + timedelta(days=4)
    _run(db, p)
    db.refresh(msg)
    assert msg.status == 'BO' and msg.one_reported_at is None          # quá 3 ngày bỏ; ONE lỗi → chưa đánh dấu
    one['down'] = False
    _run(db, p)
    db.refresh(msg)
    assert one['results'] == [(REF1, 'dropped')] and msg.one_reported_at is not None


def test_order_confirm_obeys_one_switch_and_logs(db, zp, one):
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=1), 'DB-26-00401')
    one['switches'] = {'zns_followup': True, 'zns_order_confirm': False, 'zns_repair_done': True}
    p['clock']['now'] = NOW + timedelta(minutes=2)
    sender = Sender()
    assert _run(db, p, sender) == dict(queued=1, sent=0)
    assert db.query(ZnsMessage).filter_by(kind='DON_HANG').one().status == 'CHO' and sender.calls == []
    from app import one_switches
    one_switches._cache.update(at=None, value=None)
    one['switches']['zns_order_confirm'] = True
    assert _run(db, p, sender) == dict(queued=0, sent=1)
    assert [(i['kind'], i['status'], i['customer_code']) for i in one['logs']] == [('zns_order_confirm', 'sent', 'KTD-000001')]


def test_one_followup_in_manual_batch_reported_when_dropped(db, zp, one):
    p = zp
    t1 = _done_ticket(db, p, 'KTD-000001', 'DV-26-00041')
    one['take'] = dict(paused=False, items=[dict(id=REF1, ticket_external_id=str(t1.id), customer_code='KTD-000001')])
    batch = oa.create_batch(db, p['sales'], 'HOI_THAM')
    assert [m.one_ref for m in batch.messages] == [REF1]
    assert oa.report_one(db) == 0                                       # đợt chờ duyệt: chưa báo
    oa.drop_batch(db, p['director'], batch.id)
    assert _run(db, p).get('reported') == 1 and one['results'] == [(REF1, 'dropped')]


def test_page_says_one_picks_followups(client, db, zp, one):
    service_login(client, zp['director'])
    html = client.get('/zalo-oa/tu-gui').text
    assert 'Office AI ONE chọn khách' in html and '9:00, 2 ngày sau' not in html and 'Tin gửi đi' in html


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


def test_one_switch_off_keeps_waiting_with_reason(client, db, zp, monkeypatch):
    """23/12: ONE tắt loại tin → tin vẫn "Sẽ gửi" nhưng nhật ký ghi rõ lý do; ONE bật lại thì gửi và xóa lý do."""
    from app import one_switches
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=5), 'DB-26-00002')
    p['clock']['now'] = NOW + timedelta(minutes=10)
    monkeypatch.setattr(one_switches, 'allowed', lambda kind, now=None: False)
    monkeypatch.setattr(one_switches, 'reason_off', lambda kind: 'Anh đang tạm dừng loại tin này ở Office AI ONE.')
    sender = Sender()
    assert _run(db, p, sender) == dict(queued=1, sent=0) and sender.calls == []
    (msg,) = db.query(ZnsMessage).filter(ZnsMessage.kind == 'DON_HANG').all()
    assert msg.status == 'CHO' and 'Office AI ONE' in msg.error
    service_login(client, p['director'])
    assert 'Office AI ONE' in client.get('/zalo-oa/nhat-ky').text
    monkeypatch.setattr(one_switches, 'allowed', lambda kind, now=None: True)
    assert _run(db, p, sender) == dict(queued=0, sent=1)
    db.refresh(msg)
    assert msg.status == 'DA_GUI' and msg.error == ''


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


# ---------- 24/12/2026: tin kẹt khi không hỏi được ONE ----------

def test_order_confirm_sends_when_one_unreachable_but_followup_held_and_warned(db, zp, one):
    from app import one_outbox, one_switches
    p = zp
    auto.set_switch(db, p['director'], 'DON_HANG', True)
    auto.set_switch(db, p['director'], 'SUA_XONG', True)
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=1), 'DB-26-00601')
    t = _ticket(db, p, 'KTD-000001', 'DV-26-00601')
    db.add(ServiceStep(ticket_id=t.id, action='repair_done', from_status='DANG_LAM', to_status='TAM_DUNG', actor_id=p['technician'].id,
                       at=NOW + timedelta(minutes=1)))
    db.commit()

    def down(method, path, body=None, timeout=15):
        raise one_outbox.OneError('ONE trả 401', 401)
    mp = pytest.MonkeyPatch()
    mp.setattr(one_outbox, '_request', down)
    try:
        one_switches._cache.update(at=None, value=None)
        p['clock']['now'] = NOW + timedelta(minutes=2)
        sender, notes = Sender(), Notes()
        out = _run(db, p, sender, notes)
        assert out['sent'] == 1 and sender.calls[0][0] == '684279'          # xác nhận đơn vẫn đi
        ready = db.query(ZnsMessage).filter_by(kind='SUA_XONG').one()
        assert ready.status == 'CHO' and 'Không hỏi được' in ready.error and 'ONE trả 401' in ready.error and notes == []
        ready.created_at = NOW + timedelta(minutes=2)
        db.commit()
        # 31 phút sau vẫn kẹt: báo giám đốc một lần, kèm lý do; lượt sau không nhắn lại.
        one_switches._cache.update(at=None, value=None)
        p['clock']['now'] = NOW + timedelta(minutes=33)
        _run(db, p, sender, notes)
        assert len(notes) == 1 and 'quá 30 phút' in notes[0][0] and 'Không hỏi được' in notes[0][0]
        assert notes[0][1].startswith('zns:ket:2026-12-16:')
        one_switches._cache.update(at=None, value=None)
        p['clock']['now'] = NOW + timedelta(minutes=50)
        _run(db, p, sender, notes)
        assert {m for _, m in notes} == {notes[0][1]}
    finally:
        mp.undo()
    # ONE trả lời và anh chủ động tắt Xác nhận đơn: lúc đó mới giữ.
    one_switches._cache.update(at=None, value=None)
    one['switches'] = {'zns_followup': True, 'zns_order_confirm': False, 'zns_repair_done': True}
    _order(db, p, 'KTD-000001', NOW + timedelta(minutes=51), 'DB-26-00602')
    p['clock']['now'] = NOW + timedelta(minutes=52)
    sender2 = Sender()
    _run(db, p, sender2, Notes())
    held = db.query(ZnsMessage).filter(ZnsMessage.params['ma_don'].astext == 'DB-26-00602').one()
    assert held.status == 'CHO' and 'tạm dừng' in held.error and all(c[0] != '684279' for c in sender2.calls)
