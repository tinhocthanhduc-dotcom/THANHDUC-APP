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
