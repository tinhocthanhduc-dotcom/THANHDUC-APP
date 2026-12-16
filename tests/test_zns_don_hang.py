"""ZNS xác nhận đơn (app tự gửi khi đơn chốt) + hỏi thăm do ONE chọn khách (TUẤN 16/12/2026, 2 mẫu Zalo đã duyệt)."""
from datetime import timedelta

import pytest

from app import one_outbox, one_switches, zns_don_hang
from app import zalo_oa as svc
from app.errors import BusinessError
from app.models import SalesOrder, ZnsBlock, ZnsMessage, ZnsOrderConfirm
from test_zalo_oa_zns import NOW, _connect, _ticket, zp  # noqa: F401

REF = '11111111-2222-4333-8444-555555555555'
REF2 = '11111111-2222-4333-8444-666666666666'


@pytest.fixture(autouse=True)
def clean_cache():
    one_switches._cache.update(at=None, value=None)
    yield
    one_switches._cache.update(at=None, value=None)


def _order(db, p, code='KTD-000002', n=[0], **kw):
    n[0] += 1
    o = SalesOrder(number=f'DB-26-{n[0]:05d}', customer_code=code, created_by=p['sales'].id, status='DA_CHOT',
                   fulfillment='THO_GIAO', subtotal=1_000_000, vat_total=80_000, total=1_080_000,
                   confirmed_at=NOW - timedelta(hours=1), confirmed_by=p['sales'].id)
    for k, v in kw.items():
        setattr(o, k, v)
    db.add(o)
    db.commit()
    return o


def _on(db):
    _connect(db)
    cfg = svc.config(db)
    cfg.template_don_hang = '684279'
    db.commit()


def test_fit_params_aliases():
    data, missing = svc.fit_params(['ten_khach_hang', 'order_code', 'order_date', 'total', 'status'],
                                   dict(customer_name='Chị Lan', ma_don='DB-1', ngay_dat='16/12/2026', tong_tien='100'))
    assert data == {'ten_khach_hang': 'Chị Lan', 'order_code': 'DB-1', 'order_date': '16/12/2026', 'total': '100'}
    assert missing == ['status']
    assert svc.check_params('HOI_THAM', ['customer_name', 'ma_phieu', 'ngay_xong']) == []


def test_order_confirm_sends_once_skips_counter_test_and_off_hours(db, zp, monkeypatch):
    p = zp
    _on(db)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: False)  # chưa nối ONE: chỉ cần Template ID
    o = _order(db, p)
    _order(db, p, fulfillment='TAI_QUAY')                         # khách đang ở quầy: không gửi
    _order(db, p, confirmed_at=NOW - timedelta(hours=30))         # quá 24 giờ
    _order(db, p, status='NHAP', confirmed_at=None, confirmed_by=None)
    sent = []
    send = lambda token, m, tid: sent.append((tid, svc.zalo_phone(m.phone), dict(m.params))) or (True, 'z-1', 0)  # noqa: E731
    assert zns_don_hang.run_once(db, now=NOW.replace(hour=21), sender=send) == 0  # ngoài giờ
    assert zns_don_hang.run_once(db, now=NOW, sender=send) == 1
    assert sent == [('684279', '84987654321', dict(customer_name='Chị Lan', ma_don=o.number, ngay_dat='14/12/2026',
                                                       tong_tien='1080000'))]
    assert zns_don_hang.run_once(db, now=NOW, sender=send) == 0  # mỗi đơn 1 tin
    row = db.query(ZnsOrderConfirm).one()
    assert row.order_id == o.id and row.status == 'DA_GUI' and row.msg_id == 'z-1'


def test_order_confirm_no_template_or_blocked_or_no_phone(db, zp, monkeypatch):
    p = zp
    _connect(db)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: False)
    _order(db, p)
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: pytest.fail('không có mẫu')) == 0
    _on(db)
    db.add(ZnsBlock(phone='0987654321', customer_code='KTD-000002', created_by=p['director'].id))
    db.commit()
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: pytest.fail('khách chặn')) == 0
    assert db.query(ZnsOrderConfirm).one().status == 'BO'


def test_order_confirm_respects_one_switch_and_reports(db, zp, monkeypatch):
    p = zp
    _on(db)
    state = dict(switches={'zns_order_confirm': False}, logs=[])

    def fake(method, path, body=None, timeout=15):
        if path == '/ext/v1/send-switches':
            return {'switches': state['switches']}
        if path == '/ext/v1/sent-log':
            state['logs'].extend(body['items'])
            return {}
        raise AssertionError(path)
    monkeypatch.setattr(one_outbox, '_request', fake)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    _order(db, p)
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: pytest.fail('đang tắt')) == 0
    assert db.query(ZnsOrderConfirm).count() == 0
    state['switches'] = {'zns_order_confirm': True}
    one_switches._cache.update(at=None, value=None)
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: (True, 'z', 0)) == 1
    assert [(i['kind'], i['status'], i['customer_code']) for i in state['logs']] == [('zns_order_confirm', 'sent', 'KTD-000002')]


def test_order_confirm_stop_error_retries_and_missing_param_holds(db, zp, monkeypatch):
    p = zp
    _on(db)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: False)
    _order(db, p)
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: (False, '-124: token', -124)) == 0
    assert db.query(ZnsOrderConfirm).one().status == 'CHO'
    monkeypatch.setattr(svc, 'template_params', lambda s, t: ['customer_name', 'trang_thai'])
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda *a: pytest.fail('thiếu tham số')) == 0
    assert db.query(ZnsOrderConfirm).one().status == 'CHO'
    monkeypatch.setattr(svc, 'template_params', lambda s, t: ['ten_khach_hang', 'ma_don_hang'])
    got = []
    assert zns_don_hang.run_once(db, now=NOW, sender=lambda t, m, tid: got.append(dict(m.params)) or (True, 'z', 0)) == 1
    assert got == [{'ten_khach_hang': 'Chị Lan', 'ma_don_hang': 'DB-26-' + got[0]['ma_don_hang'][-5:]}]


@pytest.fixture
def one(monkeypatch):
    state = dict(followups=[], results=[], paused=False)

    def fake(method, path, body=None, timeout=15):
        if path == '/ext/v1/followups/take':
            items, state['followups'] = state['followups'], []
            return {'paused': state['paused'], 'items': items}
        if path.startswith('/ext/v1/followups/'):
            state['results'].append((path.split('/')[4], body['result']))
            return {'status': 'x'}
        if path == '/ext/v1/send-switches':
            return {'switches': {'zns_followup': True}}
        if path == '/ext/v1/sent-log':
            return {}
        raise AssertionError(path)
    monkeypatch.setattr(one_outbox, '_request', fake)
    monkeypatch.setattr(one_outbox, 'one_decides', lambda: True)
    monkeypatch.setattr(one_outbox, 'configured', lambda: True)
    return state


def test_hoi_tham_from_one_reports_skips_and_drop(db, zp, one):  # noqa: F811
    p = zp
    _connect(db)
    t1 = _ticket(db, p, 'KTD-000001', 3)
    t2 = _ticket(db, p, 'KTD-000002', 4)
    db.add(ZnsBlock(phone='0987654321', customer_code='KTD-000002', created_by=p['director'].id))
    db.commit()
    one['followups'] = [dict(id=REF, customer_code='KTD-000001', ticket_external_id=str(t1.id), completed_at='x'),
                        dict(id=REF2, customer_code='KTD-000002', ticket_external_id=str(t2.id), completed_at='x'),
                        dict(id='bad', customer_code='KTD-000002', ticket_external_id='1', completed_at='x')]
    batch = svc.create_batch(db, p['sales'], 'HOI_THAM')
    [msg] = batch.messages
    assert msg.one_ref == REF and msg.params['ma_phieu'] == t1.number
    assert one['results'] == [(REF2, 'blocked')]  # chặn: báo ONE ngay, không vào đợt
    svc.drop_batch(db, p['sales'], batch.id)
    assert one['results'][-1] == (REF, 'dropped') and db.get(ZnsMessage, msg.id).one_reported_at is not None


def test_hoi_tham_from_one_paused_or_empty(db, zp, one):  # noqa: F811
    p = zp
    _connect(db)
    one['paused'] = True
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'HOI_THAM')
    assert exc.value.code == 'ONE_PAUSED'
    db.rollback()
    one['paused'] = False
    with pytest.raises(BusinessError) as exc:
        svc.create_batch(db, p['sales'], 'HOI_THAM')
    assert exc.value.code == 'EMPTY'


def test_hoi_tham_report_retries_after_network_error(db, zp, one, monkeypatch):  # noqa: F811
    p = zp
    _connect(db)
    t1 = _ticket(db, p, 'KTD-000001', 3)
    one['followups'] = [dict(id=REF, customer_code='KTD-000001', ticket_external_id=str(t1.id), completed_at='x')]
    batch = svc.create_batch(db, p['sales'], 'HOI_THAM')
    svc.approve(db, p['director'], batch.id, now=NOW)
    real = one_outbox._request

    def down(method, path, body=None, timeout=15):
        if '/result' in path:
            raise one_outbox.OneError('Không gọi được ONE: URLError')
        return real(method, path, body, timeout)
    monkeypatch.setattr(one_outbox, '_request', down)
    svc.send_batch(db, batch.id, sender=lambda *a: (True, 'm', 0), now_fn=lambda: NOW)
    [msg] = db.get(type(batch), batch.id).messages
    assert msg.status == 'DA_GUI' and msg.one_reported_at is None
    monkeypatch.setattr(one_outbox, '_request', real)
    assert svc.run_once(db) == 1
    assert one['results'] == [(REF, 'sent')]
    assert svc.run_once(db) == 0
