"""Công tắc Tin gửi đi của Office AI ONE (TUẤN 15/12/2026): app hỏi ONE trước khi gửi, gửi xong báo lại."""
from datetime import datetime, timedelta, timezone

import pytest

from app import one_outbox, one_switches
from app import zalo_oa as zsvc
from app.models import ZnsMessage
from test_zalo_oa_zns import NOW, _connect, _ticket, zp  # noqa: F401
from test_bao_cao_sang import AT, _link, _on
from test_bao_cao_sang import svc as msvc
from test_dashboard import people  # noqa: F401
from test_purchase_reports import report_people  # noqa: F401
from test_supplier_debts import m3_people  # noqa: F401
from test_purchase_orders import purchase_people  # noqa: F401


@pytest.fixture(autouse=True)
def clean_cache():
    one_switches._cache.update(at=None, value=None)
    yield
    one_switches._cache.update(at=None, value=None)


@pytest.fixture
def one(monkeypatch):
    """ONE giả: công tắc trả về theo state['switches'] (Exception = không hỏi được), ghi lại các lần báo."""
    state = dict(switches={}, calls=[], logs=[], followups=[], results=[])

    def fake(method, path, body=None, timeout=15):
        state['calls'].append((method, path))
        if path == '/ext/v1/send-switches':
            if isinstance(state['switches'], Exception):
                raise state['switches']
            return {'switches': state['switches']}
        if path == '/ext/v1/sent-log':
            state['logs'].extend(body['items'])
            return {'stored': len(body['items']), 'repeated': 0}
        if path == '/ext/v1/followups/take':  # TUẤN 16/12: khách hỏi thăm do ONE chọn
            return {'paused': False, 'items': state['followups']}
        if path.startswith('/ext/v1/followups/') and path.endswith('/result'):
            state['results'].append((path.split('/')[4], body['result']))
            return {'status': 'asked'}
        raise AssertionError(path)
    monkeypatch.setattr(one_outbox, '_request', fake)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    monkeypatch.setattr(one_outbox, 'configured', lambda: True)
    return state


def test_not_connected_sends_as_before(monkeypatch):
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: False)
    monkeypatch.setattr(one_outbox, '_request', lambda *a, **k: (_ for _ in ()).throw(AssertionError('không gọi ONE')))
    assert one_switches.allowed('zns_followup') and one_switches.allowed('morning_brief')
    assert one_switches.report([one_switches.item('x', 'zns_followup', 'zns', 'sent')]) is False


def test_switch_read_cached_unknown_off_and_unreachable_only_internal(one):
    one['switches'] = {'zns_followup': True, 'morning_brief': False, 'bad kind': True, 'oa_broadcast': 'yes'}
    t = datetime(2026, 12, 15, 3, tzinfo=timezone.utc)
    assert one_switches.allowed('zns_followup', t) is True
    assert one_switches.allowed('morning_brief', t) is False
    assert one_switches.allowed('zns_debt', t) is False           # ONE không nói tới: coi như tắt
    assert one_switches.allowed('oa_broadcast', t) is False       # giá trị sai dạng bị bỏ
    assert len(one['calls']) == 1                                  # nhớ 60 giây
    one['switches'] = one_outbox.OneError('ONE trả 401', 401)
    later = t + timedelta(seconds=61)
    assert one_switches.allowed('zns_followup', later) is False    # không hỏi được ONE: không gửi khách
    assert one_switches.allowed('morning_brief', later) is True    # tin nội bộ vẫn gửi
    assert 'Không hỏi được' in one_switches.reason_off('zns_followup')


def test_item_shape_has_no_text():
    it = one_switches.item('zns 1/ab', 'zns_followup', 'zns', 'blocked', customer_code='KTD-000001', reason='rule_7d',
                           at=datetime(2026, 12, 15, 3, tzinfo=timezone.utc))
    assert it == {'id': 'zns-1-ab', 'kind': 'zns_followup', 'channel': 'zns', 'status': 'blocked',
                  'at': '2026-12-15T03:00:00+00:00', 'customer_code': 'KTD-000001', 'reason': 'rule_7d'}


REF = '11111111-2222-4333-8444-555555555555'


def _pick(one, t, ref=REF):
    one['followups'] = [dict(id=ref, customer_code=t.customer_code, ticket_external_id=str(t.id), completed_at='x')]


def test_zns_paused_keeps_messages_then_sends_and_reports(db, zp, one):  # noqa: F811
    p = zp
    _connect(db)
    _pick(one, _ticket(db, p, 'KTD-000001', 3))
    batch = zsvc.create_batch(db, p['sales'], 'HOI_THAM')
    zsvc.approve(db, p['director'], batch.id)
    one['switches'] = {'zns_followup': False}
    sent = []
    zsvc.send_batch(db, batch.id, sender=lambda *a: sent.append(a) or (True, 'm-1', 0), now_fn=lambda: NOW)
    db.refresh(batch)
    (msg,) = batch.messages
    assert sent == [] and msg.status == 'CHO' and batch.status == 'TAM_DUNG' and 'Tin gửi đi' in batch.note
    assert one['logs'] == []
    # Anh bật lại ở ONE, giám đốc bấm Gửi tiếp.
    one['switches'] = {'zns_followup': True}
    one_switches._cache.update(at=None, value=None)
    batch.status = 'DANG_GUI'
    db.commit()
    zsvc.send_batch(db, batch.id, sender=lambda *a: sent.append(a) or (True, 'm-1', 0), now_fn=lambda: NOW)
    db.refresh(msg)
    assert len(sent) == 1 and msg.status == 'DA_GUI'
    assert [(i['kind'], i['channel'], i['status'], i['customer_code'], i['id']) for i in one['logs']] == [
        ('zns_followup', 'zns', 'sent', 'KTD-000001', f'zns-{msg.id}')]
    assert 'text' not in one['logs'][0] and db.get(ZnsMessage, msg.id).status == 'DA_GUI'
    assert one['results'] == [(REF, 'sent')] and db.get(ZnsMessage, msg.id).one_reported_at is not None


def test_zns_unreachable_one_does_not_send(db, zp, one):  # noqa: F811
    p = zp
    _connect(db)
    _pick(one, _ticket(db, p, 'KTD-000001', 3))
    batch = zsvc.create_batch(db, p['sales'], 'HOI_THAM')
    zsvc.approve(db, p['director'], batch.id)
    one['switches'] = one_outbox.OneError('Không gọi được ONE: URLError')
    sent = []
    zsvc.send_batch(db, batch.id, sender=lambda *a: sent.append(a) or (True, 'm', 0), now_fn=lambda: NOW)
    db.refresh(batch)
    assert sent == [] and batch.status == 'TAM_DUNG' and 'Không hỏi được' in batch.note


def test_morning_brief_switches(db, people, one, monkeypatch):  # noqa: F811
    p = people
    _on(monkeypatch)
    _link(db, p['director'])
    answer = {'v': '☀️ Bản tin sáng ONE T2 19/10'}
    monkeypatch.setattr(one_outbox, 'morning_brief', lambda: answer['v'])
    sent = []
    send = lambda *a: sent.append(a)  # noqa: E731
    one['switches'] = {'morning_brief': False, 'morning_brief_backup': True}
    assert msvc.run_once(db, now=AT.replace(hour=7, minute=46), sender=send) == 0 and sent == []
    one['switches'] = {'morning_brief': True, 'morning_brief_backup': True}
    one_switches._cache.update(at=None, value=None)
    assert msvc.run_once(db, now=AT.replace(hour=7, minute=47), sender=send) == 1
    assert [(i['kind'], i['status']) for i in one['logs']] == [('morning_brief', 'sent')]
    # Hôm sau ONE không có bản tin, bản dự phòng tắt: 9:00 không gửi gì.
    answer['v'] = None
    one['switches'] = {'morning_brief': True, 'morning_brief_backup': False}
    one_switches._cache.update(at=None, value=None)
    day2 = AT + timedelta(days=1)
    assert msvc.run_once(db, now=day2.replace(hour=9, minute=1), sender=send) == 0 and len(sent) == 1
