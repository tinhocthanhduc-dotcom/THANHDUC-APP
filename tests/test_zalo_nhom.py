"""Trợ lý Zalo trả lời trong nhóm khi @Trợ lý (TUẤN duyệt 27/12/2026, đợt 3): chỉ nhóm nội bộ, chỉ nhân viên đã gắn, tiền gửi riêng."""
from sqlalchemy import select

from app import zalo_nhom
from app.models import AuditLog, ZaloAgentLog, ZaloChat
from test_web import service_login
from test_zalo_tin_nhan import H, event
from test_zalo_tro_ly import call, chat_of, last_log, linked, say, shop, texts, zalo  # noqa: F401


def group_msg(client, mid, text, sender, chat='g'):
    e = event(mid=mid, text=text, chat=chat, chat_type='GROUP', name='Ai đó')
    e['message']['from']['id'] = sender
    return client.post('/zalo/webhook', json=e, headers=H)


def sent_to(zalo, chat_id):
    return [p['text'] for m, p in zalo['sent'] if m == 'sendMessage' and p['chat_id'] == chat_id]


def open_group(client, db, chat='g'):
    group_msg(client, f'{chat}-0', '@Trợ lý chào', 'u-x', chat)
    row = chat_of(db, chat)
    row.bot_answer = True
    db.commit()
    return row


def test_nhom_chua_tich_hoac_nguoi_la_khong_tra_loi(client, db, shop, zalo):
    linked(client, db, chat='u-sale', user=shop['sales'])
    group_msg(client, 'g1', '@Trợ lý còn 12A không', 'u-sale')
    assert db.scalars(select(ZaloAgentLog).where(ZaloAgentLog.chat_pk == chat_of(db, 'g').id)).all() == []
    open_group(client, db)
    n = len(zalo['sent'])
    group_msg(client, 'g2', '@Trợ lý còn 12A không', 'u-la')  # người gửi chưa gắn Zalo riêng
    assert zalo['ai'] == [] and len(zalo['sent']) == n
    assert db.scalars(select(ZaloAgentLog).where(ZaloAgentLog.chat_pk == chat_of(db, 'g').id)).all() == []


def test_nhan_vien_hoi_ton_tra_loi_ngay_trong_nhom(client, db, shop, zalo):
    linked(client, db, chat='u-sale', user=shop['sales'])
    g = open_group(client, db)
    zalo['script'] += [call('tra_ton', tu_khoa='12A'), say('Mực 12A: Kho 58 còn 8.')]
    group_msg(client, 'g1', '@Trợ lý còn 12A không', 'u-sale')
    assert sent_to(zalo, 'g')[-1] == 'Mực 12A: Kho 58 còn 8.'
    log = last_log(db)
    assert log.chat_pk == g.id and log.user_id == shop['sales'].id and log.result == 'TRA_LOI'
    first = zalo['ai'][0]['messages']
    assert 'NHÓM Zalo' in first[0]['content'] and first[1]['content'].startswith(shop['sales'].full_name + ' nhắn trong nhóm:')
    assert 'Em đang tra' not in ' '.join(sent_to(zalo, 'g'))


def test_cau_co_so_tien_gui_rieng_nguoi_hoi(client, db, shop, zalo):
    linked(client, db, chat='u-kt', user=shop['finance'])
    open_group(client, db)
    zalo['script'] += [call('doanh_thu', ky='thang_nay'), say('Doanh thu tháng này 0 đồng.')]
    group_msg(client, 'g1', '@Trợ lý doanh thu tháng này bao nhiêu', 'u-kt')
    assert sent_to(zalo, 'u-kt')[-1] == 'Doanh thu tháng này 0 đồng.'
    note = sent_to(zalo, 'g')[-1]
    assert 'gửi riêng' in note and 'đồng' not in note
    assert last_log(db).result == 'TRA_RIENG'


def test_chi_giam_doc_chon_nhom(client, db, shop, zalo):
    group_msg(client, 'g0', '@Trợ lý chào', 'u-x')
    gid = chat_of(db, 'g').id
    csrf = service_login(client, shop['director'])
    html = client.get('/zalo/tro-ly?tab=gan').text
    assert 'Nhóm Zalo bot trả lời khi @Trợ lý' in html and f'name="chat_ids" value="{gid}"' in html
    r = client.post('/zalo/tro-ly/nhom', data=dict(csrf=csrf, chat_ids=[str(gid)]), follow_redirects=False)
    assert r.status_code == 303 and chat_of(db, 'g').bot_answer
    assert db.scalars(select(AuditLog).where(AuditLog.action == 'zalo_tro_ly.group')).one().after == dict(on=True)
    csrf = service_login(client, shop['sales'])
    assert client.post('/zalo/tro-ly/nhom', data=dict(csrf=csrf)).status_code == 403
    assert chat_of(db, 'g').bot_answer


def test_khong_co_chat_rieng_thi_khong_noi_so(db, shop):
    assert zalo_nhom.sender(db, type('M', (), dict(sender_id=''))()) is None
    db.add(ZaloChat(chat_id='u-z', chat_type='PRIVATE', user_id=shop['technician'].id))
    db.commit()
    assert zalo_nhom.sender(db, type('M', (), dict(sender_id='u-z'))()).id == shop['technician'].id
    assert '{name}' in zalo_nhom.NO_PRIVATE
