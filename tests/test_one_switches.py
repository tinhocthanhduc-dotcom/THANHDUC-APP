"""Báo Office AI ONE các tin app đã gửi; app không hỏi ONE được gửi không (TUẤN 29/12/2026)."""
from datetime import datetime, timezone

from app import one_outbox, one_switches


def test_bao_khi_da_noi_loi_thi_bo_qua(monkeypatch):
    calls = []
    rows = [one_switches.item(f'x-{i}', 'zns_followup', 'zns', 'sent') for i in range(201)]
    monkeypatch.setattr(one_outbox, '_request', lambda m, path, body=None, timeout=15: calls.append((m, path, len(body['items']))))
    monkeypatch.setattr(one_outbox, 'configured', lambda: False)
    assert one_switches.report(rows) is False and calls == []
    monkeypatch.setattr(one_outbox, 'configured', lambda: True)
    assert one_switches.report([]) is False and calls == []
    assert one_switches.report(rows) is True
    assert calls == [('POST', '/ext/v1/sent-log', 200), ('POST', '/ext/v1/sent-log', 1)]

    def down(*a, **k):
        raise one_outbox.OneError('Không gọi được ONE: URLError')
    monkeypatch.setattr(one_outbox, '_request', down)
    assert one_switches.report(rows) is False


def test_item_shape_has_no_text():
    it = one_switches.item('zns 1/ab', 'zns_followup', 'zns', 'blocked', customer_code='KTD-000001', reason='rule_7d',
                           at=datetime(2026, 12, 15, 3, tzinfo=timezone.utc))
    assert it == {'id': 'zns-1-ab', 'kind': 'zns_followup', 'channel': 'zns', 'status': 'blocked',
                  'at': '2026-12-15T03:00:00+00:00', 'customer_code': 'KTD-000001', 'reason': 'rule_7d'}
