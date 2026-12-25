"""Nhắn Zalo giám đốc khi ONE hỏng (app/one_bao_hong.py, ONE-220). Không gọi mạng."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app import one_bao_hong as svc, one_outbox, tin_gop
from app.models import DispatchZaloSent, ZaloChat
from app.morning_report import TZ
from test_dashboard import people  # noqa: F401
from test_supplier_debts import m3_people  # noqa: F401
from test_purchase_reports import report_people  # noqa: F401
from test_purchase_orders import purchase_people  # noqa: F401

AT = datetime(2026, 12, 25, 9, 0, tzinfo=TZ)
KEY = {'key': 'sources_key_rejected', 'text': 'Khóa kết nối bị từ chối ở 11 nguồn'}


@pytest.fixture
def one(db, people, monkeypatch):
    """ONE giả: đặt one.answer là danh sách mục hỏng hoặc một OneError."""
    settings = svc.get_settings().model_copy(update=dict(zalo_bot_token='token', one_url='https://one.example.invalid',
                                                         one_outbox_key='khoa-thu', one_bao_hong=True))
    monkeypatch.setattr(svc, 'get_settings', lambda: settings)
    monkeypatch.setattr(one_outbox, 'get_settings', lambda: settings)
    svc._state.update(next_at=None, seen={})
    for role, chat_id in (('director', 'zalo-gd'), ('sales', 'zalo-nv')):
        db.add(ZaloChat(chat_id=chat_id, chat_type='PRIVATE', display_name='Thử', user_id=people[role].id))
    db.commit()

    class One:
        answer, sent, calls, director = [], [], 0, people['director'].id

        def step(self, minutes):
            return svc.run_once(db, now=AT + timedelta(minutes=minutes), sender=lambda *a: self.sent.append(a))
    fake = One()
    fake.sent = []
    fake.settings = settings

    def request(method, path, body=None, timeout=15):
        assert (method, path, body) == ('GET', '/ext/v1/health-alert', None)
        fake.calls += 1
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return {'problems': fake.answer}
    monkeypatch.setattr(one_outbox, '_request', request)
    yield fake
    svc._state.update(next_at=None, seen={})


def test_second_look_sends_once_a_day_to_the_director_only(db, one):
    one.answer = [KEY]
    assert one.step(0) == 0 and one.step(5) == 0 and one.calls == 1       # mới thấy một lần; chưa tới lượt hỏi
    assert one.step(10) == 1
    _, chat, text, user, kind = one.sent[0]
    assert chat.user_id == one.director and user is None and KEY['text'] in text and 'Sức khỏe hệ thống' in text
    assert kind == 'one_hong' and kind not in tin_gop.HELD and len(kind) <= 16   # gửi ngay, không vào tin gộp
    assert one.step(20) == 0 and one.step(30) == 0                       # cùng ngày không nhắc lại
    one.answer = [KEY, {'key': 'worker_silent', 'text': 'Bộ chạy nền không báo nhịp'}]
    assert one.step(40) == 0 and one.step(50) == 1                       # loại mới: chỉ nhắn loại mới
    assert 'Bộ chạy nền' in one.sent[1][2] and KEY['text'] not in one.sent[1][2]
    assert one.step(24 * 60) == 1                                        # hôm sau còn hỏng thì nhắc lại
    assert db.scalar(select(func.count()).select_from(DispatchZaloSent)) == 4


def test_a_problem_that_passes_is_not_sent(one):
    one.answer = [KEY]
    assert one.step(0) == 0
    one.answer = []
    assert one.step(10) == 0
    one.answer = [KEY]
    assert one.step(20) == 0 and one.sent == []                          # đếm lại từ đầu


def test_one_not_answering_waits_three_looks(one):
    one.answer = one_outbox.OneError('Không gọi được ONE: URLError')
    assert one.step(0) == 0 and one.step(10) == 0 and one.step(20) == 1
    assert 'ONE không trả lời' in one.sent[0][2]
    one.answer = one_outbox.OneError('ONE trả 502', 502)
    assert one.step(30) == 0                                             # cùng loại, đã nhắn


@pytest.mark.parametrize('status, sent', [(401, 1), (403, 1), (404, 0), (429, 0)])
def test_refused_key_is_told_old_one_is_silent(one, status, sent):
    one.answer = one_outbox.OneError(f'ONE trả {status}', status)
    assert one.step(0) + one.step(10) + one.step(20) == sent


def test_night_waits_for_the_morning(one):
    one.answer = [KEY]
    night = 13 * 60                                                      # 22:00
    assert one.step(night) == 0 and one.step(night + 10) == 0
    assert one.step(21 * 60 - 1) == 0 and one.step(21 * 60 + 10) == 1    # 5:59 chưa, sau 6:00 thì nhắn


def test_bad_items_are_dropped_and_switch_off(one):
    one.answer = [KEY | {'key': 'Sai Loại'}, 'x', {'key': 'worker_silent'}, {'key': 'worker_silent', 'text': 'a\n b' + 'x' * 900}]
    got = svc.fetch()
    assert list(got) == ['worker_silent'] and got['worker_silent'].startswith('a bx') and len(got['worker_silent']) == svc.MAX_LINE
    one.settings.one_bao_hong = False
    calls = one.calls
    assert one.step(0) == 0 and one.calls == calls
