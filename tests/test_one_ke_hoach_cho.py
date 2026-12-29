"""Nhắn Zalo giám đốc khi ONE có kế hoạch chờ duyệt (app/one_ke_hoach_cho.py). Không gọi mạng."""
from datetime import datetime, timedelta

import pytest

from app import dispatch_alerts, one_ke_hoach_cho as svc, one_outbox, tin_gop
from app.models import User, ZaloChat
from app.morning_report import TZ
from app.security import hash_password
from conftest import PASSWORD

AT = datetime(2026, 12, 30, 9, 0, tzinfo=TZ)
PLAN = {'key': 'plan:11111111-1111-1111-1111-111111111111', 'text': 'Kế hoạch tháng 01/2027: 62 mục nội dung, hạn duyệt 05/01'}


@pytest.fixture
def one(db, monkeypatch):
    settings = svc.get_settings().model_copy(update=dict(zalo_bot_token='token', one_url='https://one.example.invalid',
                                                         one_outbox_key='khoa-thu', one_ke_hoach=True))
    monkeypatch.setattr(svc, 'get_settings', lambda: settings)
    monkeypatch.setattr(one_outbox, 'get_settings', lambda: settings)
    monkeypatch.setitem(svc._state, 'next_at', None)
    for role in ('director', 'sales'):
        u = User(username=role, full_name=role, password_hash=hash_password(PASSWORD), roles=[role])
        db.add(u)
        db.flush()
        db.add(ZaloChat(chat_id=f'zalo-{role}', chat_type='PRIVATE', display_name='Thử', user_id=u.id))
    db.commit()

    class One:
        answer, sent, calls = [], [], 0

        def step(self, minutes):
            return svc.run_once(db, now=AT + timedelta(minutes=minutes), sender=lambda *a: self.sent.append(a))
    fake = One()
    fake.sent, fake.settings = [], settings

    def request(method, path, body=None, timeout=15):
        assert (method, path, body) == ('GET', '/ext/v1/plan-alert', None)
        fake.calls += 1
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return {'plans': fake.answer}
    monkeypatch.setattr(one_outbox, '_request', request)
    return fake


def test_moi_ke_hoach_nhan_giam_doc_mot_lan(one):
    one.answer = [PLAN]
    assert one.step(0) == 1 and one.step(5) == 0 and one.calls == 1
    _, chat, text, user, kind = one.sent[0]
    assert chat.chat_id == 'zalo-director' and user is None and PLAN['text'] in text and 'Kế hoạch chờ duyệt' in text
    assert kind == 'one_ke_hoach' and kind not in tin_gop.HELD and len(kind) <= 16
    assert one.step(10) == 0 and one.step(24 * 60) == 0                   # cùng mã: không nhắn lại
    one.answer = [PLAN, PLAN | {'key': PLAN['key'] + ':last', 'text': 'Hôm nay là hạn cuối'}]
    assert one.step(24 * 60 + 10) == 1
    assert 'hạn cuối' in one.sent[1][2] and PLAN['text'] not in one.sent[1][2]


def test_ngoai_gio_khong_hoi_va_sang_moi_nhan(one):
    one.answer = [PLAN]
    assert one.step(12 * 60) == 0 and one.step(22 * 60 - 1) == 0 and one.calls == 0   # 21:00 và 6:59
    assert one.step(22 * 60) == 1


@pytest.mark.parametrize('answer', [one_outbox.OneError('x', 404), one_outbox.OneError('mạng'), 'sai', [],
                                    ['x', {'key': 'Sai Mã', 'text': 'a'}, {'key': 'plan:1'}, {'key': 'plan:1', 'text': ' '}]])
def test_one_ban_cu_hong_hoac_du_lieu_la_thi_im_lang(one, answer):
    one.answer = answer
    assert one.step(0) == 0 and one.sent == []


def test_tat_duoc_va_nam_trong_vong_nen(one):
    import inspect
    one.answer, one.settings.one_ke_hoach = [PLAN], False
    assert one.step(0) == 0 and one.calls == 0
    assert 'one_ke_hoach_cho.run_once' in inspect.getsource(dispatch_alerts)
