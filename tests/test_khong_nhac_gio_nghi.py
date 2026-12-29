"""Không nhắc việc trong giờ nghỉ trưa (TUẤN 29/12/2026): tin nhắc dời sang đầu ca chiều, không bị bỏ."""
from datetime import datetime

from sqlalchemy import text

from app import dispatch_alerts, notifications, web_push, zalo_doc_tin
from app.models import ZaloChat
from app.service_sla import TZ
from test_goi_y_tho import new_ticket, people  # noqa: F401
from test_web import service_login
from test_web_push import device, sub_json

MON = (2026, 12, 28)   # thứ Hai


def at(h, m=0):
    return datetime(*MON, h, m, tzinfo=TZ)


def test_lunch_is_not_working_time(db):
    assert dispatch_alerts.working_now(db, at(11, 29))
    assert not dispatch_alerts.working_now(db, at(11, 30))
    assert not dispatch_alerts.working_now(db, at(12, 45))
    assert dispatch_alerts.working_now(db, at(13, 30))
    assert not dispatch_alerts.working_now(db, datetime(2026, 12, 27, 9, tzinfo=TZ))   # Chủ nhật


def test_fresh_window_looks_back_over_lunch():
    assert dispatch_alerts.fresh_since(at(13, 40)) == at(11, 10)
    assert dispatch_alerts.fresh_since(at(14, 0)) == at(13, 30)
    assert dispatch_alerts.fresh_since(at(10, 0)) == at(9, 30)


def test_due_from_message_in_lunch_counts_from_afternoon_shift(db):
    assert zalo_doc_tin.work_start_after(db, at(12, 10)) == at(13, 30)
    assert zalo_doc_tin.work_start_after(db, at(10, 5)) == at(10, 5)


def test_dispatcher_alert_waits_for_afternoon_shift(db, people, monkeypatch):
    p = people
    db.add(ZaloChat(chat_id='zalo-dp', chat_type='PRIVATE', display_name='Điều phối', user_id=p['dispatcher'].id))
    db.commit()
    t = new_ticket(db, p, priority='KHAN')
    db.execute(text('UPDATE service_tickets SET created_at=:c, self_claim_until=NULL WHERE id=:id'), dict(c=at(12, 0), id=t.id))
    db.commit(); db.expire_all()
    settings = dispatch_alerts.get_settings().model_copy(update=dict(zalo_bot_token='token', dispatch_zalo=True))
    monkeypatch.setattr(dispatch_alerts, 'get_settings', lambda: settings)
    sent = []
    assert dispatch_alerts.run_once(db, now=at(12, 5), sender=lambda *a: sent.append(a)) == 0
    assert dispatch_alerts.run_once(db, now=at(13, 31), sender=lambda *a: sent.append(a)) == 1
    assert t.number in sent[0][2] and 'phiếu Khẩn' in sent[0][2]
    assert dispatch_alerts.run_once(db, now=at(13, 40), sender=lambda *a: sent.append(a)) == 0


def test_push_holds_reminders_in_break_but_not_new_work(client, db, people, monkeypatch):
    p = people
    csrf = service_login(client, p['phong'])
    private, auth = device()
    assert client.post('/ca-nhan/thong-bao/dang-ky', data=dict(csrf=csrf, subscription=sub_json(private, auth))).status_code == 200
    rows = []
    monkeypatch.setattr(notifications, 'items', lambda session, user, tho=False: list(rows))
    monkeypatch.setattr(notifications, 'with_reads', lambda session, user, items: [dict(i, read=False) for i in items])
    sent = []
    fake = lambda sub, key_row, message: sent.append(message['tag']) or 201   # noqa: E731
    working = {'on': False}
    monkeypatch.setattr(dispatch_alerts, 'working_now', lambda session, now: working['on'])
    web_push.run_once(db, fake)   # lần đầu chỉ ghi nhớ
    rows += [dict(id='appointment_soon:9', title='Sắp tới giờ hẹn', text='x', link='/tho', info=False),
             dict(id='service_assigned:7', title='Mới giao', text='y', link='/tho', info=False)]
    assert web_push.run_once(db, fake) == 1 and sent == ['service_assigned:7']   # giờ nghỉ: việc mới vẫn báo, nhắc thì giữ
    assert web_push.run_once(db, fake) == 0
    working['on'] = True
    assert web_push.run_once(db, fake) == 1 and sent[-1] == 'appointment_soon:9'   # vào ca: báo nhắc đã giữ
    assert web_push.run_once(db, fake) == 0
