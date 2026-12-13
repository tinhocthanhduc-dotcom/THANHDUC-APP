"""Người lạ nhắn Zalo Bot → khách hỏi trong ONE (app/one_khach_hoi.py, TUẤN 13/12/2026)."""
from datetime import datetime, timedelta, timezone

import pytest

from app import one_khach_hoi as kh
from app import one_outbox as ob
from app.config import get_settings
from app.models import Customer, ZaloChat, ZaloMessage

NOW = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)


@pytest.fixture
def one(db, monkeypatch, make_user):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_test')
    monkeypatch.setitem(kh._state, 'next_at', None)
    state = dict(calls=[], fail=None)

    def fake_request(method, path, body=None, timeout=15):
        if state['fail']:
            raise ob.OneError('ONE trả 401', state['fail'])
        state['calls'].append((method, path, body))
        return dict(created=len(body['items']), replied=0, known=0, skipped={})

    monkeypatch.setattr(ob, '_request', fake_request)
    db.add(Customer(code='KTD-000001', name='Công ty An Phú', search_text='ktd-000001 cong ty an phu'))
    db.commit()
    state['staff'] = make_user('kh.sales', 'sales')
    return state


def chat(db, chat_id, **kw):
    row = ZaloChat(chat_id=chat_id, chat_type=kw.pop('chat_type', 'PRIVATE'), display_name='Nguyễn Văn Lạ', **kw)
    db.add(row)
    db.flush()
    return row


def msg(db, row, direction, at, text='', sent_by=None, status='DA_GUI'):
    db.add(ZaloMessage(chat_pk=row.id, direction=direction, kind='text', text=text, sent_by=sent_by, status=status,
                       message_at=at, raw={}))
    db.flush()


def test_nguoi_la_nhan_lan_dau_thanh_khach_hoi(db, one):
    new = chat(db, 'la-1')
    msg(db, new, 'OUT', NOW - timedelta(hours=2), 'Đây là tài khoản tự động')  # lời báo của bot: không tính trả lời
    msg(db, new, 'IN', NOW - timedelta(hours=1), 'Báo giá mực máy in HP 107a giúp em, gọi 0909123456')
    msg(db, new, 'IN', NOW - timedelta(minutes=50), 'Anh ơi')
    db.commit()
    assert kh.run_once(db, NOW) == 1
    [(method, path, body)] = one['calls']
    assert (method, path) == ('POST', '/ext/v1/inquiries')
    [item] = body['items']
    assert item == dict(id=f'zalo-chat-{new.id}', source='zalo', detail='Zalo Bot công ty',
                        received_at=(NOW - timedelta(hours=1)).isoformat(),
                        need='Báo giá mực máy in HP 107a giúp em, gọi 0909123456')
    assert 'Nguyễn' not in str(body) and 'la-1' not in str(body)  # không gửi tên Zalo, chat id


def test_gio_nguoi_cong_ty_tra_loi_dau_tien(db, one):
    new = chat(db, 'la-1')
    msg(db, new, 'IN', NOW - timedelta(hours=1), 'Hỏi giá')
    msg(db, new, 'OUT', NOW - timedelta(minutes=58), 'Trả lời tự động')  # máy tự trả lời: chưa tính
    msg(db, new, 'OUT', NOW - timedelta(minutes=57), 'Lỗi', sent_by=one['staff'].id, status='LOI')
    msg(db, new, 'OUT', NOW - timedelta(minutes=55), 'Dạ em gửi giá', sent_by=one['staff'].id)
    db.commit()
    kh.run_once(db, NOW)
    assert one['calls'][0][2]['items'][0]['replied_at'] == (NOW - timedelta(minutes=55)).isoformat()


def test_khong_gui_khach_nhan_vien_nhom_va_nguoi_nhan_tu_lau(db, one):
    linked = chat(db, 'kh-1', customer_code='KTD-000001')
    staff = chat(db, 'nv-1', user_id=one['staff'].id)
    group = chat(db, 'nhom-1', chat_type='GROUP')
    old = chat(db, 'cu-1')
    for row in (linked, staff, group):
        msg(db, row, 'IN', NOW - timedelta(hours=1), 'Chào')
    msg(db, old, 'IN', NOW - timedelta(days=3), 'Lần đầu từ lâu')
    msg(db, old, 'IN', NOW - timedelta(hours=1), 'Hôm nay nhắn lại')
    db.commit()
    assert kh.run_once(db, NOW) == 0
    assert one['calls'] == []


def test_tat_thieu_khoa_tat_cong_tac_gian_phut_va_loi_quyen(db, one, monkeypatch):
    row = chat(db, 'la-1')
    msg(db, row, 'IN', NOW - timedelta(hours=1), 'Hỏi giá')
    db.commit()
    monkeypatch.setattr(get_settings(), 'one_zalo_inquiries', False)
    assert kh.run_once(db, NOW) == 0
    monkeypatch.setattr(get_settings(), 'one_zalo_inquiries', True)
    monkeypatch.setattr(get_settings(), 'one_outbox_key', '')
    assert kh.run_once(db, NOW) == 0 and one['calls'] == []
    monkeypatch.setattr(get_settings(), 'one_outbox_key', 'one_app_test')
    one['fail'] = 401  # khóa chưa có quyền gửi khách hỏi: chỉ ghi log, không làm hỏng vòng nền
    assert kh.run_once(db, NOW) == 0
    one['fail'] = None
    assert kh.run_once(db, NOW + timedelta(minutes=1)) == 0 and one['calls'] == []  # chưa tới lượt
    assert kh.run_once(db, NOW + timedelta(minutes=2)) == 1
