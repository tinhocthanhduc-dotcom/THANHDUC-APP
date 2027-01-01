"""Gửi Zalo tin anh duyệt trong ONE (app/one_outbox.py, TUẤN 13/12/2026)."""
from datetime import datetime, timedelta, timezone

import pytest

from app import one_outbox as ob
from app import viec_one_giao, zalo_bot
from app.config import get_settings
from app.models import Customer, OneOutbox, ZaloChat, ZaloMessage

ID1 = '11111111-2222-4333-8444-555555555551'
ID2 = '11111111-2222-4333-8444-555555555552'
ID3 = '11111111-2222-4333-8444-555555555553'


@pytest.fixture
def one(db, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_test')
    monkeypatch.setattr(cfg, 'zalo_bot_token', 'tok')
    monkeypatch.setitem(ob._state, 'next_at', None)
    state = dict(items=[], reports=[], zalo=[], reactions=[], limits=[], skipped=[], old_one=False, fail_report=None, fail_zalo=False)

    def fake_fetch(limit=ob.MAX_ITEMS):
        state['limits'].append(limit)
        return list(state['items'])

    def fake_report(one_id, result, app_ref=None, reason=None):
        if result == 'skipped' and state['old_one']:
            raise ob.OneError('ONE trả 422', 422)
        if reason:
            state['skipped'].append((one_id, reason))
        if state['fail_report']:
            raise ob.OneError('mạng', state['fail_report'])
        state['reports'].append((one_id, result))

    def fake_call(method, payload=None, timeout=15):
        if state['fail_zalo']:
            raise zalo_bot.ZaloError('Zalo bận')
        state['zalo'].append(payload)
        return dict(message_id=f"z-{len(state['zalo'])}")

    monkeypatch.setattr(ob, 'fetch', fake_fetch)
    monkeypatch.setattr(ob, 'report_reactions', lambda items: state['reactions'].append(items))
    monkeypatch.setattr(ob, 'report', fake_report)
    monkeypatch.setattr(zalo_bot, 'call', fake_call)
    db.add_all([Customer(code='KTD-000001', name='Công ty An Phú', search_text='ktd-000001 cong ty an phu'),
                Customer(code='KTD-000002', name='Cửa hàng Minh Long', search_text='ktd-000002 cua hang minh long')])
    db.add(ZaloChat(chat_id='kh-1', chat_type='PRIVATE', display_name='Kế toán An Phú', customer_code='KTD-000001',
                    last_message_at=datetime.now(timezone.utc)))
    db.commit()
    return state


def item(one_id=ID1, code='KTD-000001', text='Chào anh, công nợ 1.200.000 đ đến hạn.', kind='collect.remind1'):
    return dict(id=one_id, customer_code=code, kind=kind, text=text, queued_at='2026-12-13T06:00:00+00:00')


def test_gui_dung_khach_da_gan_zalo_va_bao_one(db, one):
    one['items'] = [item()]
    assert ob.run_once(db) == 1
    assert one['zalo'] == [dict(chat_id='kh-1', text='Chào anh, công nợ 1.200.000 đ đến hạn.')]
    assert one['reports'] == [(ID1, 'sent')]
    row = db.get(OneOutbox, ID1)
    assert row.result == 'sent' and row.reported_at and row.zalo_message_id
    assert db.get(ZaloMessage, row.zalo_message_id).status == 'DA_GUI'


def test_khach_chua_gan_hoac_ngung_nhan_thi_tra_ve_one(db, one):
    chat = db.query(ZaloChat).one()
    one['items'] = [item(ID1, 'KTD-000002')]
    ob.run_once(db)
    chat.opt_out_at = datetime.now(timezone.utc)
    db.commit()
    one['items'] = [item(ID2)]
    ob._state['next_at'] = None
    ob.run_once(db)
    assert one['zalo'] == []
    assert one['reports'] == [(ID1, 'no_chat'), (ID2, 'no_chat')]


def test_khong_bao_gio_gui_mot_tin_hai_lan(db, one):
    one['items'] = [item()]
    ob.run_once(db)
    ob._state['next_at'] = None
    ob.run_once(db)  # ONE trả lại tin (chưa nhận được kết quả): chỉ báo lại
    assert len(one['zalo']) == 1
    assert one['reports'] == [(ID1, 'sent'), (ID1, 'sent')]
    # Lượt trước dừng sau khi ghi dòng, trước khi có kết quả: không gửi lại, báo lỗi để anh tự xem.
    db.add(OneOutbox(one_id=ID3, customer_code='KTD-000001', kind='x'))
    db.commit()
    one['items'] = [item(ID3)]
    ob._state['next_at'] = None
    ob.run_once(db)
    assert len(one['zalo']) == 1 and one['reports'][-1] == (ID3, 'failed')


def test_zalo_loi_bao_failed_khong_gui_lai(db, one):
    one['fail_zalo'] = True
    one['items'] = [item()]
    assert ob.run_once(db) == 0
    assert one['reports'] == [(ID1, 'failed')]
    assert db.get(OneOutbox, ID1).result == 'failed'


def test_bao_one_loi_mang_thi_luot_sau_bao_lai(db, one):
    one['items'] = [item()]
    one['fail_report'] = None
    one['fail_report'] = 503
    ob.run_once(db)
    assert db.get(OneOutbox, ID1).reported_at is None and len(one['zalo']) == 1
    one['fail_report'] = None
    one['items'] = []
    ob._state['next_at'] = None
    ob.run_once(db)
    db.expire_all()
    assert one['reports'] == [(ID1, 'sent')] and db.get(OneOutbox, ID1).reported_at
    assert len(one['zalo']) == 1


def test_one_da_dong_tin_thi_thoi_bao(db, one):
    one['items'] = [item()]
    one['fail_report'] = 409
    ob.run_once(db)
    db.expire_all()
    assert db.get(OneOutbox, ID1).reported_at is not None


def test_tin_sai_dang_bi_bo(db, one):
    one['items'] = [item('khong-phai-id'), item(ID2, code='KTD 1; drop'), item(ID3, text=''),
                    item(ID1, text='x' * (zalo_bot.MAX_TEXT + 1)), 'rác']
    assert ob.run_once(db) == 0
    assert one['zalo'] == [] and one['reports'] == [] and db.query(OneOutbox).count() == 0


def test_tat_khi_thieu_cau_hinh_va_gian_theo_phut(db, one, monkeypatch):
    one['items'] = [item()]
    monkeypatch.setattr(get_settings(), 'one_outbox_key', '')
    assert ob.run_once(db) == 0 and one['zalo'] == []
    monkeypatch.setattr(get_settings(), 'one_outbox_key', 'one_app_test')
    now = datetime.now(timezone.utc)
    assert ob.run_once(db, now) == 1
    one['items'] = [item(ID2)]
    assert ob.run_once(db, now + timedelta(seconds=60)) == 0  # chưa tới lượt (mặc định 2 phút)
    assert ob.run_once(db, now + timedelta(minutes=2)) == 1


def test_goi_one_dung_khoa_va_duong(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000/')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_abc')
    seen = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b'{"items": []}'

    def fake_open(req, timeout):
        seen.append((req.get_method(), req.full_url, req.get_header('Authorization'), req.data))
        return Resp()

    monkeypatch.setattr(ob.urllib.request, 'urlopen', fake_open)
    assert ob.fetch() == []
    ob.report(ID1, 'sent', '12')
    assert seen[0][:3] == ('POST', 'http://one-api:8000/ext/v1/outbox/take', 'Bearer one_app_abc')
    assert seen[1][:2] == ('POST', f'http://one-api:8000/ext/v1/outbox/{ID1}/result')
    assert seen[1][3] == b'{"result": "sent", "app_ref": "12"}'


def khach_nhan(db, text, at, chat=None):
    chat = chat or db.query(ZaloChat).filter_by(chat_id='kh-1').one()
    db.add(ZaloMessage(chat_pk=chat.id, zalo_message_id=f'in-{at.timestamp()}', direction='IN', kind='text', text=text,
                       status='DA_NHAN', message_at=at))
    db.commit()


@pytest.mark.parametrize('text,kind', [
    ('Bên em làm ăn kiểu gì vậy, tôi rất bực mình', 'complaint'), ('Nhắn nhầm rồi, bên chị trả rồi mà', 'complaint'),
    ('Sai số tiền rồi em ơi', 'complaint'), ('Đừng gửi tin nữa', 'opt_out'), ('STOP', 'opt_out'),
    ('Ok em, chiều chị chuyển khoản', ''), ('Chị chuyển khoản rồi nhé', ''), ('Xin công nợ tới cuối tháng trả', '')])
def test_loai_phan_ung_cua_khach(text, kind):
    assert ob.reaction_kind(text) == kind


def test_bao_one_khach_phan_nan_truoc_khi_lay_tin(db, one):
    now = datetime.now(timezone.utc)
    khach_nhan(db, 'tệ quá, khiếu nại', now - timedelta(hours=1))  # trước tin ONE: không phải trả lời tin ONE
    one['items'] = [item()]
    ob.run_once(db, now)
    assert one['reactions'] == [[]]  # chưa có gì vẫn báo: ONE biết app đang theo dõi
    khach_nhan(db, 'Nhắn nhầm rồi em', now + timedelta(minutes=5))
    one['items'] = []
    ob.run_once(db, now + timedelta(minutes=10))
    assert one['reactions'][-1] == [dict(id=ID1, kind='complaint')]
    # Tin ONE sau đó: lời phàn nàn cũ vẫn tính cho tin trước nó; quá 7 ngày thì thôi.
    db.add(OneOutbox(one_id=ID2, customer_code='KTD-000001', kind='x', result='sent', created_at=now + timedelta(minutes=20),
                     chat_pk=db.get(OneOutbox, ID1).chat_pk))
    db.commit()
    assert ob.reactions(db, now + timedelta(minutes=30)) == [dict(id=ID1, kind='complaint')]
    khach_nhan(db, 'ngừng nhận tin', now + timedelta(minutes=40))
    assert dict(id=ID2, kind='opt_out') in ob.reactions(db, now + timedelta(hours=1))
    assert ob.reactions(db, now + timedelta(days=8)) == []


def test_ngung_nhan_ghi_o_hoi_thoai_cung_bao(db, one):
    now = datetime.now(timezone.utc)
    one['items'] = [item()]
    ob.run_once(db, now)
    db.query(ZaloChat).one().opt_out_at = now + timedelta(minutes=1)  # nhân viên đánh dấu, khách không nhắn đúng từ
    db.commit()
    assert ob.reactions(db, now + timedelta(minutes=2)) == [dict(id=ID1, kind='opt_out')]


def test_bao_phan_ung_loi_thi_khong_lay_tin_moi(db, one, monkeypatch):
    def loi(items):
        raise ob.OneError('mạng', 503)
    monkeypatch.setattr(ob, 'report_reactions', loi)
    one['items'] = [item()]
    assert ob.run_once(db) == 0 and one['zalo'] == []


def test_duong_bao_phan_ung_va_one_ban_cu(monkeypatch):
    seen = []
    monkeypatch.setattr(ob, '_request', lambda *a: seen.append(a))
    ob.report_reactions([])
    assert seen == [('POST', '/ext/v1/outbox/reactions', dict(items=[]))]
    ob.report_reactions([dict(id=ID1, kind='complaint')] * 51)
    assert [len(a[2]['items']) for a in seen[1:]] == [50, 1]

    def cu(status):
        def call(*a):
            raise ob.OneError('x', status)
        return call
    monkeypatch.setattr(ob, '_request', cu(404))
    ob.report_reactions([])  # ONE bản cũ chưa có đường này: app vẫn lấy tin như trước
    monkeypatch.setattr(ob, '_request', cu(422))
    with pytest.raises(ob.OneError):
        ob.report_reactions([])


def test_compose_passes_every_one_setting():
    """Mọi biến TD_ONE_* trong deploy/env.example phải được compose truyền vào container api
    (lỗi 15/12/2026: có trong .env nhưng container không thấy)."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1] / 'deploy'
    keys = set(re.findall(r'^#?\s*(TD_ONE_[A-Z_]+)=', (root / 'env.example').read_text(), re.M))
    compose = (root / 'docker-compose.yml').read_text()
    assert 'TD_ONE_CHI_TIEU' in keys and 'TD_ONE_QUYET_NHAC' not in keys
    missing = [k for k in sorted(keys) if f'{k}: ${{{k}' not in compose]
    assert missing == []


@pytest.mark.parametrize('status,days,sent', [('DA_GUI', 2, 0), ('DA_GUI', 8, 1), ('BO', 2, 1)])
def test_app_da_nhan_khach_trong_7_ngay_thi_khong_gui_tin_one(db, one, status, days, sent):
    """29/12/2026: việc của app đi trước, khách không nhận hai tin; ONE nhận lý do."""
    from app.models import ZnsMessage
    at = datetime.now(timezone.utc) - timedelta(days=days)
    db.add(ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status=status, tracking_id='td-x', created_at=at,
                      sent_at=at if status == 'DA_GUI' else None))
    db.commit()
    one['items'] = [item()]
    assert ob.run_once(db) == sent and len(one['zalo']) == sent
    row = db.get(OneOutbox, ID1)
    assert (row.result, row.error) == (('sent', '') if sent else ('no_chat', viec_one_giao.WHY['app_sent']))
    assert one['reports'] == [(ID1, 'sent' if sent else 'skipped')] and one['skipped'] == ([] if sent else [(ID1, 'app_sent')])


def test_tin_giao_dich_khong_chan_tin_one(db, one):
    from app.models import ZnsMessage
    db.add(ZnsMessage(kind='DON_HANG', customer_code='KTD-000001', phone='0912345678', status='DA_GUI', tracking_id='td-dh',
                      sent_at=datetime.now(timezone.utc)))
    db.commit()
    one['items'] = [item()]
    assert ob.run_once(db) == 1


def test_hop_thu_gan_nhan_one_giao(client, db, one):
    from app.models import User
    from app.security import hash_password
    from conftest import PASSWORD
    from test_tk_tai_khoan import web_login
    one['items'] = [item()]
    assert ob.run_once(db) == 1
    chat = db.query(ZaloChat).filter_by(chat_id='kh-1').one()
    db.add(ZaloMessage(chat_pk=chat.id, zalo_message_id='tay-1', direction='OUT', kind='text', text='Tin nhân viên', status='DA_GUI',
                       message_at=datetime.now(timezone.utc)))
    db.commit()
    boss = User(username='giamdoc', full_name='Giám đốc', password_hash=hash_password(PASSWORD), roles=['director'])
    db.add(boss)
    db.commit()
    web_login(client, boss)
    for path in ('/zalo/hop-thu', '/zalo/tin-nhan'):
        html = client.get(f'{path}?chat={chat.id}').text
        assert 'Tin nhân viên' in html and html.count('ONE giao</span>') == 1, path


@pytest.mark.parametrize('via', ['zns_dot', 'zns_dang', 'nhan_vien'])
def test_moi_kieu_tin_cham_soc_cua_app_deu_chan_tin_one(db, one, via):
    """Ba nhánh của care_sent: đợt ZNS nhắc mực, tin đang gửi dở, tin nhân viên gửi (kể cả Zalo cá nhân)."""
    from app.models import CustomerMessage, User, ZnsBatch, ZnsMessage
    from app.security import hash_password
    now = datetime.now(timezone.utc)
    user = User(username='nv', full_name='Nhân viên', password_hash=hash_password('mat-khau-thu-1'), roles=['finance'])
    db.add(user)
    db.flush()
    if via == 'nhan_vien':
        db.add(CustomerMessage(number='TG-1', kind='NHAC_NO', customer_code='KTD-000001', facts={}, draft_text='x', text='x',
                               created_by=user.id, status='DA_GUI', sent_via='CA_NHAN', decided_by=user.id, decided_at=now))
    elif via == 'zns_dang':
        db.add(ZnsMessage(kind='HOI_THAM', customer_code='KTD-000001', phone='0912345678', status='DANG', tracking_id='td-d'))
    else:
        batch = ZnsBatch(kind='NHAC_MUC', template_id='1', created_by=user.id)
        db.add(batch)
        db.flush()
        db.add(ZnsMessage(batch_id=batch.id, customer_code='KTD-000001', phone='0912345678', status='DA_GUI', tracking_id='td-m', sent_at=now))
    db.commit()
    one['items'] = [item()]
    assert ob.run_once(db) == 0 and one['zalo'] == []
    assert db.get(OneOutbox, ID1).error == viec_one_giao.WHY['app_sent']
