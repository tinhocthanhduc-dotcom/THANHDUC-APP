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
    one['fail'] = 401  # khóa chưa có quyền gửi khách hỏi: chỉ ghi log, không làm hỏng vòng nền, chờ 1 giờ mới thử lại
    assert kh.run_once(db, NOW) == 0
    one['fail'] = None
    assert kh.run_once(db, NOW + timedelta(minutes=2)) == 0 and one['calls'] == []
    assert kh.run_once(db, NOW + timedelta(minutes=61)) == 1
    db.expire_all()
    assert db.get(ZaloChat, row.id).one_inquiry_at == NOW + timedelta(minutes=61)


def test_gan_khach_sau_khi_gui_van_bao_gio_tra_loi(db, one):
    """Review #523 M1: người lạ hóa ra khách cũ, nhân viên gắn khách rồi trả lời → ONE vẫn nhận giờ trả lời."""
    row = chat(db, 'la-1')
    msg(db, row, 'IN', NOW - timedelta(minutes=10), 'Hỏi giá')
    db.commit()
    assert kh.run_once(db, NOW) == 1
    row = db.get(ZaloChat, row.id)
    row.customer_code = 'KTD-000001'
    msg(db, row, 'OUT', NOW + timedelta(minutes=1), 'Dạ em gửi giá', sent_by=one['staff'].id)
    db.commit()
    kh.run_once(db, NOW + timedelta(minutes=2))
    [item] = one['calls'][1][2]['items']
    assert item['id'] == f'zalo-chat-{row.id}' and item['replied_at'] == (NOW + timedelta(minutes=1)).isoformat()
    kh.run_once(db, NOW + timedelta(minutes=4))  # đã báo xong: không gửi nữa
    assert len(one['calls']) == 2


def test_tra_loi_sau_48_gio_van_bao_trong_7_ngay(db, one):
    """Review #523 L2: trả lời muộn (sau 48 giờ) vẫn báo ONE, quá 7 ngày thì thôi."""
    late, gone = chat(db, 'la-1'), chat(db, 'la-2')
    msg(db, late, 'IN', NOW - timedelta(hours=1), 'Hỏi giá')
    msg(db, gone, 'IN', NOW - timedelta(minutes=30), 'Hỏi giá 2')
    db.commit()
    kh.run_once(db, NOW)
    msg(db, late, 'OUT', NOW + timedelta(days=3), 'Dạ xin lỗi trả lời trễ', sent_by=one['staff'].id)
    db.commit()
    kh.run_once(db, NOW + timedelta(days=3, minutes=1))
    assert [i['id'] for i in one['calls'][-1][2]['items']] == [f'zalo-chat-{late.id}', f'zalo-chat-{gone.id}']
    assert one['calls'][-1][2]['items'][0]['replied_at'] == (NOW + timedelta(days=3)).isoformat()
    kh.run_once(db, NOW + timedelta(days=8))
    assert len(one['calls']) == 2  # quá 7 ngày: chat chưa trả lời cũng thôi gửi


def test_tin_gui_truoc_tin_dau_khong_tinh_la_tra_loi(db, one):
    """Review #523 L1: tin người của công ty gửi trước tin đầu của khách không phải là trả lời."""
    row = chat(db, 'la-1')
    msg(db, row, 'OUT', NOW - timedelta(hours=2), 'Chào anh', sent_by=one['staff'].id)
    msg(db, row, 'IN', NOW - timedelta(hours=1), 'Hỏi giá')
    db.commit()
    kh.run_once(db, NOW)
    assert 'replied_at' not in one['calls'][0][2]['items'][0]


def test_nguoi_la_moi_truoc_chat_cu_chua_tra_loi(db, one, monkeypatch):
    """Review #523 lần 2: hàng chat cũ chưa trả lời đầy chỗ thì người lạ mới vẫn được gửi trước."""
    monkeypatch.setattr(kh, 'MAX_ITEMS', 1)
    old = chat(db, 'la-1')
    msg(db, old, 'IN', NOW - timedelta(hours=1), 'Tin rác')
    db.commit()
    kh.run_once(db, NOW)
    new = chat(db, 'la-2')
    msg(db, new, 'IN', NOW + timedelta(minutes=1), 'Hỏi giá')
    db.commit()
    kh.run_once(db, NOW + timedelta(minutes=2))
    assert [i['id'] for i in one['calls'][-1][2]['items']] == [f'zalo-chat-{new.id}']
