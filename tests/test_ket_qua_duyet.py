"""Báo người lập khi có kết quả duyệt (TUẤN 23/12/2026): chuông trong app + một tin Zalo, người tự quyết không báo."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import director_approvals as da, ket_qua_duyet as kqd, notifications
from app.models import DispatchZaloSent, ServiceExpense, ZaloChat
from test_chi_phi_moi_don import frozen, on_order  # noqa: F401
from test_my_work import NOW, people, purchase_people  # noqa: F401
from test_stock_reservations import order, stock


@pytest.fixture
def zalo_on(monkeypatch):
    from app import config
    settings = config.get_settings().model_copy(update=dict(zalo_bot_token='token', approval_result_zalo=True))
    monkeypatch.setattr(config, 'get_settings', lambda: settings)
    return settings


def link_zalo(db, user, chat_id):
    db.add(ZaloChat(chat_id=chat_id, chat_type='PRIVATE', display_name=user.full_name, user_id=user.id))
    db.commit()


def bells(db, user):
    return [x for x in notifications.items(db, user) if x['id'].startswith('kqd_')]


def decide(db, user, row, ok, reason=''):
    db.refresh(row)
    da.decide(db, user, 'CHI_PHI', row.id, ok, row.version, reason)
    db.commit()


def test_requester_gets_bell_and_one_zalo_on_approve_and_reject(db, people, zalo_on, monkeypatch):
    p = people; stock(db, p, 10); o = order(db, p, 2)
    from app import my_work
    monkeypatch.setattr(my_work, '_now', lambda: NOW)
    ok_row, no_row = on_order(db, p, o, amount='150'), on_order(db, p, o, amount='90', description='Gửi xe ôm')
    decide(db, p['director'], ok_row, True)
    decide(db, p['director'], no_row, False, 'Không có hóa đơn')
    got = {x['id']: x for x in bells(db, p['sales'])}
    assert set(got) == {f'kqd_chi_phi:{ok_row.id}', f'kqd_chi_phi:{no_row.id}'}
    assert got[f'kqd_chi_phi:{ok_row.id}']['title'] == 'Chi phí phát sinh đã được duyệt'
    bad = got[f'kqd_chi_phi:{no_row.id}']
    assert bad['title'] == 'Chi phí phát sinh bị từ chối' and 'Lý do: Không có hóa đơn' in bad['text'] and bad['link'] == f'/don-ban/{o.id}'
    assert bad['info'] is True
    assert not bells(db, p['director']) and not bells(db, p['finance'])

    link_zalo(db, p['sales'], 'z-sales')
    sent = []
    assert kqd.run_once(db, now=NOW + timedelta(minutes=1), sender=lambda *a: sent.append(a)) == 2
    texts = [a[2] for a in sent]
    assert any(t.startswith('ĐÃ DUYỆT: Chi phí phát sinh') and 'Số tiền: 150đ' in t for t in texts)
    assert any(t.startswith('BỊ TỪ CHỐI: Chi phí phát sinh') and 'Lý do: Không có hóa đơn' in t for t in texts)
    assert all(f"Người quyết: {p['director'].full_name}" in t and f'/don-ban/{o.id}' in t for t in texts)
    assert all(a[4] == 'thong_bao' and a[1].chat_id == 'z-sales' for a in sent)
    # Gửi một lần: vòng sau không gửi lại; quá 2 giờ cũng không dồn tin cũ.
    assert kqd.run_once(db, now=NOW + timedelta(minutes=2), sender=lambda *a: sent.append(a)) == 0
    assert db.scalar(select(DispatchZaloSent).where(DispatchZaloSent.mark == f'kqd:CHI_PHI:{ok_row.id}')).user_id == p['sales'].id


def test_self_decided_old_and_switch_off_are_silent(db, people, zalo_on, monkeypatch):
    p = people; stock(db, p, 10); o = order(db, p, 2)
    from app import my_work
    monkeypatch.setattr(my_work, '_now', lambda: NOW)
    own = on_order(db, p, o, who='director', amount='50')
    decide(db, p['director'], own, True)
    assert not bells(db, p['director'])
    other = on_order(db, p, o, amount='70')
    decide(db, p['director'], other, True)
    link_zalo(db, p['sales'], 'z-sales')
    sent = []
    assert kqd.run_once(db, now=NOW + timedelta(hours=3), sender=lambda *a: sent.append(a)) == 0
    zalo_on.approval_result_zalo = False
    assert kqd.run_once(db, now=NOW, sender=lambda *a: sent.append(a)) == 0
    zalo_on.approval_result_zalo = True
    assert kqd.run_once(db, now=NOW, sender=lambda *a: sent.append(a)) == 1 and not sent[0][2].count('\n\n')
    assert db.get(ServiceExpense, other.id).status == 'DA_DUYET'  # chỉ đọc: không đổi đề nghị


def test_no_zalo_link_still_bells(db, people, zalo_on, monkeypatch):
    p = people; stock(db, p, 10); o = order(db, p, 2)
    from app import my_work
    monkeypatch.setattr(my_work, '_now', lambda: NOW)
    row = on_order(db, p, o, amount='70')
    decide(db, p['director'], row, True)
    assert kqd.run_once(db, now=NOW, sender=lambda *a: pytest.fail('không có Zalo thì không gửi')) == 0
    assert len(bells(db, p['sales'])) == 1
