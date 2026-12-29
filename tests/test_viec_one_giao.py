"""Làn Việc ONE giao: công tắc nhận, trần riêng, so hai nguồn (app/viec_one_giao.py, TUẤN 29/12/2026)."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from app import one_chi_tieu, viec_one_giao as svc
from app import one_outbox as ob
from app.errors import BusinessError
from app.models import (AuditLog, Customer, CustomerMessage, OneLane, OneOutbox, SalesOrder, ServiceTicket, User, ZaloChat, ZaloMessage,
                        ZnsMessage)
from app.security import hash_password
from conftest import PASSWORD
from test_one_outbox import ID1, ID2, ID3, item, one  # noqa: F401
from test_tk_tai_khoan import web_login

NOW = datetime.now(timezone.utc)


@pytest.fixture
def boss(db):
    u = User(username='giamdoc', full_name='Giám đốc', password_hash=hash_password(PASSWORD), roles=['director'])
    db.add(u)
    db.commit()
    return u


def _version(db):
    return svc.config(db).version


@pytest.mark.parametrize('key,kind', [('debt', 'collect.remind1'), ('repurchase', 'repurchase.offer'), ('other', 'care.reply'), ('other', '')])
def test_tat_loai_nao_thi_khong_gui_loai_do(db, one, boss, key, kind):  # noqa: F811
    svc.set_take(db, boss, key, False, _version(db))
    one['items'] = [item(kind=kind)]
    assert ob.run_once(db) == 0 and one['zalo'] == []
    assert one['skipped'] == [(ID1, 'app_off')] and db.get(OneOutbox, ID1).reported_at is not None
    ob._state['next_at'] = None
    other = 'repurchase.offer' if key == 'debt' else 'collect.remind1'
    one['items'] = [item(ID2, kind=other)]
    assert ob.run_once(db) == 1                                  # loại khác vẫn gửi


def test_one_ban_cu_chua_biet_skipped_thi_bao_no_chat(db, one, boss):  # noqa: F811
    svc.set_take(db, boss, 'debt', False, _version(db))
    one['old_one'], one['items'] = True, [item()]
    ob.run_once(db)
    assert one['reports'] == [(ID1, 'no_chat')] and db.get(OneOutbox, ID1).reported_at is not None


def test_tran_moi_ngay(db, one, boss):  # noqa: F811
    """Đủ trần: tin thừa trong lượt báo ONE over_cap, lượt sau không lấy tin nữa. Tin hôm qua không tính, tin lỗi có tính."""
    svc.set_cap(db, boss, '2', _version(db))
    db.add_all([OneOutbox(one_id='a' * 8 + ID3[8:], customer_code='KTD-000002', result='sent', created_at=NOW - timedelta(days=1, minutes=5)),
                OneOutbox(one_id='b' * 8 + ID3[8:], customer_code='KTD-000002', result='failed')])
    db.commit()
    one['items'] = [item(), item(ID2)]
    assert ob.run_once(db) == 1
    assert one['limits'] == [1] and one['skipped'] == [(ID2, 'over_cap')]
    ob._state['next_at'] = None
    one['items'] = [item(ID3)]
    assert ob.run_once(db) == 0 and one['limits'] == [1]          # không hỏi lấy tin
    assert len(one['reactions']) == 2                             # vẫn báo ONE là đang theo dõi


def test_tran_0_la_khong_nhan_tin(db, one, boss):  # noqa: F811
    svc.set_cap(db, boss, '0', _version(db))
    one['items'] = [item()]
    assert ob.run_once(db) == 0 and one['limits'] == []


def test_tat_nhan_chi_tieu_thi_khong_doc_one(db, one, boss, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(one_chi_tieu, 'fetch', lambda month: calls.append(month) or [])
    monkeypatch.setitem(one_chi_tieu._state, 'next_at', None)
    svc.set_take(db, boss, 'targets', False, _version(db))
    one_chi_tieu.run_once(db)
    assert calls == []
    svc.set_take(db, boss, 'targets', True, _version(db))
    monkeypatch.setitem(one_chi_tieu._state, 'next_at', None)
    one_chi_tieu.run_once(db)
    assert len(calls) == 2


def test_chi_giam_doc_sua_co_phien_ban_va_nhat_ky(db, boss):
    sale = User(username='kd', full_name='Kinh doanh', password_hash=hash_password(PASSWORD), roles=['sales'])
    db.add(sale)
    db.commit()
    v = _version(db)
    for call in (lambda: svc.set_take(db, sale, 'debt', False, v), lambda: svc.set_cap(db, sale, '5', v)):
        with pytest.raises(BusinessError) as e:
            call()
        assert e.value.code == 'FORBIDDEN'
    svc.set_take(db, boss, 'debt', False, v)
    for stale in (v, None, ''):
        with pytest.raises(BusinessError) as e:
            svc.set_cap(db, boss, '5', stale)
        assert e.value.code == 'VERSION_CONFLICT'
        db.rollback()
    for bad in ('', '-1', '501', 'x', '1.5'):
        with pytest.raises(BusinessError) as e:
            svc.set_cap(db, boss, bad, v + 1)
        assert e.value.code == 'BAD_LIMIT'
    svc.set_cap(db, boss, '5', v + 1)
    svc.set_cap(db, boss, '5', v + 2)                             # không đổi gì: không ghi nhật ký
    row = db.get(OneLane, 1)
    assert (row.take_debt, row.daily_max, row.version) == (False, 5, v + 2)
    assert [a.action for a in db.query(AuditLog).filter(AuditLog.action.like('one_lane.%')).order_by(AuditLog.id)] == ['one_lane.take', 'one_lane.cap']


def _order(db, user, code, at, total, number, status='DA_CHOT'):
    db.add(SalesOrder(number=number, customer_code=code, status=status, subtotal=total, total=total, receivable=total, confirmed_at=at,
                      confirmed_by=user.id, created_by=user.id, created_at=at))


def test_so_hai_nguon(db, one, boss):  # noqa: F811
    d = lambda n: NOW - timedelta(days=n)  # noqa: E731
    db.add(Customer(code='KTD-000009', name='Khách thử', is_test=True, search_text='ktd-000009'))
    db.flush()
    db.add_all([
        # App: hỏi thăm (có tính), xác nhận đơn (không tính), nhắc nợ nhân viên gửi (có tính), tin quá 30 ngày và khách thử (không tính)
        ZnsMessage(kind='HOI_THAM', customer_code='KTD-000002', phone='0912345678', status='DA_GUI', tracking_id='t1', sent_at=d(20)),
        ZnsMessage(kind='DON_HANG', customer_code='KTD-000002', phone='0912345678', status='DA_GUI', tracking_id='t2', sent_at=d(20)),
        ZnsMessage(kind='HOI_THAM', customer_code='KTD-000009', phone='0912345678', status='DA_GUI', tracking_id='t3', sent_at=d(20)),
        ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status='DA_GUI', tracking_id='t4', sent_at=d(40)),
        CustomerMessage(number='TG-1', kind='NHAC_NO', customer_code='KTD-000002', facts={}, draft_text='x', text='x', created_by=boss.id,
                        status='DA_GUI', sent_via='CA_NHAN', decided_by=boss.id, decided_at=d(18)),
        # ONE: một tin tới khách, một tin app bỏ
        OneOutbox(one_id=ID1, customer_code='KTD-000001', kind='repurchase.offer', result='sent', created_at=d(16)),
        OneOutbox(one_id=ID2, customer_code='KTD-000002', kind='repurchase.offer', result='no_chat', reason='app_sent', created_at=d(16))])
    chat = db.query(ZaloChat).filter_by(chat_id='kh-1').one()
    db.add(ZaloMessage(chat_pk=chat.id, zalo_message_id='in-1', direction='IN', kind='text', text='ok', status='DA_NHAN', message_at=d(15)))
    _order(db, boss, 'KTD-000001', d(10), 500_000, 'DB-1')        # 6 ngày sau tin ONE
    _order(db, boss, 'KTD-000001', d(1), 900_000, 'DB-2')         # 15 ngày sau: không tính
    _order(db, boss, 'KTD-000001', d(17), 100_000, 'DB-3')        # trước tin: không tính
    _order(db, boss, 'KTD-000002', d(19), 700_000, 'DB-4')        # sau cả hai tin app: chỉ cộng một lần
    _order(db, boss, 'KTD-000002', d(16), 200_000, 'DB-5', 'NHAP')
    db.commit()
    app_row, one_row = svc.compare(db, NOW)
    assert app_row == dict(label='App tự gửi', messages=2, customers=1, replied=0, back=1, percent=100, revenue=700_000)
    assert one_row == dict(label='ONE giao', messages=1, customers=1, replied=1, back=1, percent=100, revenue=500_000)


def test_goi_dich_vu_cung_tinh_la_quay_lai(db, one, boss):  # noqa: F811
    db.add_all([OneOutbox(one_id=ID1, customer_code='KTD-000001', result='sent', created_at=NOW - timedelta(days=5)),
                ServiceTicket(number='DV-1', customer_code='KTD-000001', symptom='kẹt giấy', created_by=boss.id, created_at=NOW - timedelta(days=2))])
    db.commit()
    assert [(r['back'], r['percent'], r['revenue']) for r in svc.compare(db, NOW)] == [(0, None, 0), (1, 100, 0)]


def test_trang_viec_one_giao(client, db, one, boss):  # noqa: F811
    sale = User(username='kd', full_name='Kinh doanh', password_hash=hash_password(PASSWORD), roles=['sales'])
    db.add(sale)
    db.commit()
    web_login(client, sale)
    assert client.get('/viec-one-giao').status_code == 403
    svc.set_take(db, boss, 'repurchase', False, _version(db))
    one['items'] = [item(), item(ID2, 'KTD-000002'), item(ID3, kind='repurchase.offer')]
    ob.run_once(db)
    client.cookies.clear()
    web_login(client, boss)
    html = client.get('/viec-one-giao').text
    assert 'Đã nối ONE' in html and 'Công ty An Phú' in html and 'App đang tắt nhận loại tin này' in html and '1/20' in html
    assert html.count('Không nhận</span>') == 1 and 'App tự gửi' in html
    for tt, name in (('gui', 'Tin nhắc nợ'), ('chua', 'Khách chưa gắn Zalo công ty'), ('bo', 'App đang tắt nhận')):
        page = client.get(f'/viec-one-giao?tt={tt}').text
        assert name in page and len(re.findall(r'class="lt-first"', page)) == 1, tt
    csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    key = re.search(r'name="form_key" value="([^"]+)"', html).group(1)
    r = client.post('/viec-one-giao/cong-tac', data=dict(csrf=csrf, form_key=key, version=_version(db), kind='debt', on='0'), follow_redirects=False)
    assert r.status_code == 303 and 'ok=' in r.headers['location']
    db.expire_all()
    assert svc.config(db).take_debt is False
    key = re.findall(r'name="form_key" value="([^"]+)"', html)[-1]
    r = client.post('/viec-one-giao/gioi-han', data=dict(csrf=csrf, form_key=key, version=1, daily_max='7'), follow_redirects=False)
    assert 'loi=' in r.headers['location']                        # bản cũ: không ghi đè
