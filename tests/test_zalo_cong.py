"""Hộp thư khách đợt 1, chỉ Zalo Bot (TUẤN duyệt 05/12/2026): cổng tự trả lời chung + đính kèm tệp.

- Mọi việc mặc định Tắt; công tắc chung tắt thì không gửi gì.
- Mỗi tin khách tối đa một tin tự động; nhân viên trả lời / bấm Nhận xử lý thì máy dừng.
- Khách nhắn ngừng nhận tin thì máy ngừng tự nhắn, tin Hỏi thăm bị chặn; nhắn "nhận lại tin" thì bật lại.
- Khiếu nại, xin giảm giá, công nợ, máy lỗi lại, xin gặp người: dừng máy, vào tab Cần người xử lý.
- Đính kèm: ảnh gửi bằng sendPhoto qua link có chữ ký, PDF gửi link; tệp khác bị từ chối.
"""
import io
import re

import pytest
from PIL import Image
from sqlalchemy import select

from app import zalo_bot, zalo_cong as cong, zalo_tu_tra_loi
from app.models import AuditLog, Customer, ZaloAutoAction, ZaloChat, ZaloMessage, ZaloTroLy
from test_web import service_login
from test_zalo_tin_nhan import H, event, zalo  # noqa: F401

FK = '00000000-0000-4000-8000-0000000002{:02d}'


@pytest.fixture
def shop(db):
    db.add(Customer(code='KTD-000001', name='Công ty An Phú', search_text='ktd-000001 cong ty an phu'))
    db.add(ZaloTroLy(id=1, enabled=False, auto_on=True, auto_ngung_nhan='TU_GUI', auto_chuyen_nguoi='TU_GUI', auto_nguoi_la='TU_GUI'))
    db.commit()


def chat_of(db, chat='c1') -> ZaloChat:
    db.expire_all()
    return db.scalars(select(ZaloChat).where(ZaloChat.chat_id == chat)).one()


def texts(state):
    return [p.get('text') or p.get('caption') for m, p in state['sent'] if m in ('sendMessage', 'sendPhoto')]


def link(db, chat='c1', customer='KTD-000001'):
    row = chat_of(db, chat)
    row.customer_code = customer
    db.commit()
    return row


def test_nhan_dien_cum_tu():
    assert cong.opt_out_said('Đừng nhắn tin nữa nhé') and cong.opt_out_said('ngừng nhận tin') and cong.opt_out_said('STOP')
    assert not cong.opt_out_said('Đúng, nhận được rồi em') and not cong.opt_out_said('đúng nhận hàng rồi')
    assert cong.opt_in_said('Cho mình nhận lại tin') and not cong.opt_in_said('em nhắn tin lại cho anh nhé')
    assert cong.handoff_reason('Tôi muốn khiếu nại máy in') == 'Khiếu nại'
    assert cong.handoff_reason('giảm giá chút được không em') == 'Xin giảm giá'
    assert cong.handoff_reason('cho ghi nợ cuối tháng') == 'Công nợ'
    assert cong.handoff_reason('máy hôm qua sửa giờ lỗi lại rồi') == 'Máy lỗi lại / bảo hành'
    assert cong.handoff_reason('cho tôi gặp quản lý') == 'Xin gặp người'
    assert cong.handoff_reason('còn mực 12A không') == ''


def test_ngung_nhan_va_nhan_lai(client, db, shop, zalo):
    client.post('/zalo/webhook', json=event(mid='m0', text='chào'), headers=H)
    first = len(zalo['sent'])
    client.post('/zalo/webhook', json=event(mid='m1', text='Đừng nhắn tin nữa nhé'), headers=H)
    chat = chat_of(db)
    assert chat.opt_out_at is not None
    assert texts(zalo)[first:] == [cong.OPT_OUT_TEXT]  # chỉ một câu, Trả lời tự động không gửi thêm
    assert cong.block_reason(db, chat, 'nguoi_la') == 'Khách đã ngừng nhận tin.'
    client.post('/zalo/webhook', json=event(mid='m2', text='alo'), headers=H)
    assert len(zalo['sent']) == first + 1
    client.post('/zalo/webhook', json=event(mid='m3', text='cho mình nhận lại tin'), headers=H)
    assert chat_of(db).opt_out_at is None and texts(zalo)[-1] == cong.OPT_IN_TEXT
    decisions = [a.decision for a in db.scalars(select(ZaloAutoAction).order_by(ZaloAutoAction.id))]
    assert 'NGUNG_NHAN' in decisions and 'NHAN_LAI' in decisions


def test_cong_tat_thi_van_ghi_ngung_nhan_nhung_khong_nhan(client, db, shop, zalo):
    db.get(ZaloTroLy, 1).auto_on = False
    db.commit()
    client.post('/zalo/webhook', json=event(mid='m1', text='ngừng nhận tin'), headers=H)
    assert chat_of(db).opt_out_at is not None
    assert texts(zalo) == [zalo_bot.NOTICE]


def test_khieu_nai_chuyen_nguoi_va_dung_may(client, db, shop, zalo, make_user):
    client.post('/zalo/webhook', json=event(mid='m0', text='chào'), headers=H)
    link(db)
    n = len(zalo['sent'])
    client.post('/zalo/webhook', json=event(mid='m1', text='Tôi muốn khiếu nại, máy sửa xong vẫn lỗi'), headers=H)
    chat = chat_of(db)
    assert chat.ai_hold and 'khiếu nại' in chat.ai_pause_reason and texts(zalo)[n:] == [cong.HANDOFF_TEXT]
    client.post('/zalo/webhook', json=event(mid='m2', text='giảm giá được không'), headers=H)
    assert len(zalo['sent']) == n + 1  # đang chờ người: không báo lại, không tự trả lời
    service_login(client, make_user('kd', 'sales'))
    html = client.get('/zalo/hop-thu?loc=can-nguoi').text
    assert 'Công ty An Phú' in html and 'Cần người xử lý' in html
    html = client.get(f'/zalo/hop-thu?chat={chat.id}').text
    assert 'Trả lại tự trả lời' in html and 'Máy đã làm gì gần đây' in html


def test_moi_tin_khach_toi_da_mot_tin_tu_dong(db, shop, zalo):
    chat = ZaloChat(chat_id='c9', chat_type='PRIVATE')
    db.add(chat)
    db.flush()
    msg = ZaloMessage(chat_pk=chat.id, direction='IN', kind='text', text='alo', status='DA_NHAN', message_at=cong._now())
    db.add(msg)
    db.commit()
    assert cong.send(db, chat, msg.id, 'tinh_trang', 'Câu 1', mode='TU_GUI') is not None
    assert cong.send(db, chat, msg.id, 'ngoai_gio', 'Câu 2', mode='TU_GUI') is None
    assert texts(zalo) == ['Câu 1']
    reasons = [a.reason for a in db.scalars(select(ZaloAutoAction).where(ZaloAutoAction.decision == 'BO_QUA'))]
    assert reasons == ['Tin này đã có tin tự động khác.']
    db.get(ZaloTroLy, 1).auto_on = False
    db.commit()
    assert cong.send(db, chat, None, 'tinh_trang', 'Câu 3', mode='TU_GUI') is None  # công tắc chung tắt


def test_nhan_vien_tra_loi_thi_may_dung_va_nut_nhan_tra(client, db, shop, zalo, make_user):
    client.post('/zalo/webhook', json=event(mid='m0', text='chào'), headers=H)
    chat = chat_of(db)
    csrf = service_login(client, make_user('kd', 'sales'))
    assert client.post(f'/zalo/hop-thu/{chat.id}/tra-loi', data={'csrf': csrf, 'form_key': FK.format(1), 'noi_dung': 'Dạ em nghe'},
                       follow_redirects=False).status_code == 303
    chat = chat_of(db)
    assert chat.ai_paused_until is not None and 'vừa trả lời' in chat.ai_pause_reason
    msg = ZaloMessage(chat_pk=chat.id, direction='IN', kind='text', text='alo', status='DA_NHAN', message_at=cong._now())
    db.add(msg)
    db.commit()
    n = len(zalo['sent'])
    zalo_tu_tra_loi._act(db, chat, 'TU_GUI', 'tự động', 'nguoi_la', msg.id)
    assert len(zalo['sent']) == n
    assert client.post(f'/zalo/hop-thu/{chat.id}/tra-lai', data={'csrf': csrf, 'form_key': FK.format(2)}).status_code == 200
    chat = chat_of(db)
    assert not chat.ai_hold and chat.ai_paused_until is None and cong.block_reason(db, chat, 'nguoi_la') == ''
    client.post(f'/zalo/hop-thu/{chat.id}/nhan-xu-ly', data={'csrf': csrf, 'form_key': FK.format(3)})
    assert chat_of(db).ai_hold
    actions = {a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == 'zalo_chat'))}
    assert {'zalo.take_over', 'zalo.release', 'zalo.reply'} <= actions


def _png() -> bytes:
    out = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 10, 10)).save(out, 'PNG')
    return out.getvalue()


def test_dinh_kem_anh_va_pdf(client, db, shop, zalo, make_user):
    client.post('/zalo/webhook', json=event(mid='m0', text='chào'), headers=H)
    chat = chat_of(db)
    csrf = service_login(client, make_user('kd', 'sales'))
    r = client.post(f'/zalo/hop-thu/{chat.id}/tra-loi', data={'csrf': csrf, 'form_key': FK.format(4), 'noi_dung': 'Ảnh máy sau sửa'},
                    files={'tep': ('may.png', _png(), 'image/png')}, follow_redirects=False)
    assert r.status_code == 303 and 'gui=ok' in r.headers['location']
    method, payload = zalo['sent'][-1]
    assert method == 'sendPhoto' and payload['caption'] == 'Ảnh máy sau sửa'
    path = re.search(r'https?://[^/]+(/zt/\d+/[0-9a-f]+)$', payload['photo']).group(1)
    client.cookies.clear()
    got = client.get(path)
    assert got.status_code == 200 and got.headers['content-type'] == 'image/jpeg'
    assert client.get(path[:-4] + '0000').status_code == 404
    csrf = service_login(client, make_user('kd2', 'sales'))
    client.post(f'/zalo/hop-thu/{chat.id}/tra-loi', data={'csrf': csrf, 'form_key': FK.format(5), 'noi_dung': ''},
                files={'tep': ('bao-gia.pdf', b'%PDF-1.4\n%test\n', 'application/pdf')})
    method, payload = zalo['sent'][-1]
    assert method == 'sendMessage' and payload['text'].startswith('Tệp bao-gia.pdf: http') and '/zt/' in payload['text']
    bad = client.post(f'/zalo/hop-thu/{chat.id}/tra-loi', data={'csrf': csrf, 'form_key': FK.format(6), 'noi_dung': 'x'},
                      files={'tep': ('a.txt', b'hello', 'text/plain')})
    assert bad.status_code in (400, 422)
    html = client.get(f'/zalo/hop-thu?chat={chat.id}').text
    assert 'bao-gia.pdf' in html and 'zht-img' in html and 'Đính kèm' in html
    outs = db.scalars(select(ZaloMessage).where(ZaloMessage.chat_pk == chat.id, ZaloMessage.kind.in_(('image', 'file')))).all()
    assert sorted(m.kind for m in outs) == ['file', 'image']
