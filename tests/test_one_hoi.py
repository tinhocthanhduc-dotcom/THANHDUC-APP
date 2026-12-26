"""Giám đốc hỏi ONE qua Zalo (ONE-228): chỉ giám đốc, gửi nguyên văn, AI không thấy số."""
import pytest

from app import one_hoi, one_outbox, truong_nhom_chat, zalo_agent as agent
from app.config import get_settings
from test_zalo_tin_nhan import H, event
from test_zalo_tro_ly import call, last_log, linked, say, shop, texts, zalo  # noqa: F401 - fixture

ANSWER = 'Khách nào đang nợ nhiều nhất\n1. Công ty Thử: 5.000.000 đ'


@pytest.fixture
def one(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_test')
    state = dict(asked=[], reply=[dict(understood=True, text=ANSWER, suggestions=[])])

    def request(method, path, body=None, timeout=15):
        state['asked'].append((method, path, body))
        step = state['reply'].pop(0)
        if isinstance(step, Exception):
            raise step
        return step
    monkeypatch.setattr(one_outbox, '_request', request)
    return state


def ask(client, db, zalo, who, script, text='tháng này ai nợ nhiều nhất'):  # noqa: F811
    linked(client, db, user=who)
    zalo['script'], before = script, len(texts(zalo))
    client.post('/zalo/webhook', json=event(mid='m1', text=text), headers=H)
    return '\n\n'.join(texts(zalo)[before:])


def test_giam_doc_nhan_nguyen_van_ai_khong_thay_so(client, db, shop, zalo, one):  # noqa: F811
    said = ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='Tháng này ai nợ nhiều nhất'), say('XONG.')])
    assert said == ANSWER
    assert one['asked'] == [('POST', '/ext/v1/ask', dict(question='Tháng này ai nợ nhiều nhất'))]
    assert '5.000.000' not in str(zalo['ai']) and 'Công ty Thử' not in str(zalo['ai'])
    log = last_log(db)
    assert log.result == 'TRA_LOI' and log.tools[0]['ra'] == 'ONE trả lời, gửi nguyên văn'


def test_ai_noi_them_thi_dat_sau_cau_cua_one(client, db, shop, zalo, one):  # noqa: F811
    said = ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='ai nợ nhiều nhất'), say('Mực 12A còn 8 hộp.')])
    assert said == ANSWER + '\n\nMực 12A còn 8 hộp.'


@pytest.mark.parametrize('role', ['sales', 'technician', 'finance'])
def test_nguoi_khac_khong_co_cong_cu(client, db, shop, zalo, one, role):  # noqa: F811
    said = ask(client, db, zalo, shop[role], [call('hoi_one', cau_hoi='ai nợ nhiều nhất'), say('Em không xem được.')])
    assert 'hoi_one' not in zalo['ai'][0]['tools'] and one['asked'] == [] and said == 'Em không xem được.'


def test_khong_noi_one_hoac_da_tat_thi_nhu_cu(client, db, shop, zalo, one, monkeypatch):  # noqa: F811
    assert one_hoi.enabled(shop['director']) is True
    monkeypatch.setattr(get_settings(), 'one_hoi', False)
    assert one_hoi.enabled(shop['director']) is False
    monkeypatch.setattr(get_settings(), 'one_hoi', True)
    monkeypatch.setattr(get_settings(), 'one_outbox_key', '')
    ask(client, db, zalo, shop['director'], [say('Dạ.')])
    assert 'hoi_one' not in zalo['ai'][0]['tools'] and 'hoi_one' not in zalo['ai'][0]['messages'][0]['content']


def test_one_chua_hieu_thi_hoi_lai_cau_goi_y(client, db, shop, zalo, one):  # noqa: F811
    one['reply'] = [dict(understood=False, text='ONE chưa hiểu', suggestions=['Khách nào nợ quá hạn', 5]), *one['reply']]
    said = ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='ai bùng tiền'), call('hoi_one', cau_hoi='Khách nào nợ quá hạn'),
                                                    say('XONG')])
    assert said == ANSWER and 'Khách nào nợ quá hạn' in zalo['ai'][1]['messages'][-1]['content']


@pytest.mark.parametrize(('step', 'word'), [
    (one_outbox.OneError('x', 401), 'App kết nối'), (one_outbox.OneError('x', 404), 'bản cũ'), (one_outbox.OneError('x'), 'chưa trả lời được'),
    ([], 'sai dạng'), (dict(understood=True, text=' '), 'sai dạng')])
def test_one_loi(one, step, word):
    one['reply'], out, errors = [step], [], []
    assert word in one_hoi.handler(out.append, errors)(dict(cau_hoi='a'))['loi'] and out == [] and word in errors[0]


def test_gioi_han_so_lan_hoi(one):
    one['reply'] = [dict(understood=True, text=str(i)) for i in range(5)]
    out = []
    run = one_hoi.handler(out.append, [])
    assert run({})['loi'] == 'Thiếu câu hỏi.'
    assert [('loi' in run(dict(cau_hoi='a ' * 300))) for _ in range(5)] == [False, False, False, True, True]
    assert out == ['0', '1', '2'] and max(len(a[2]['question']) for a in one['asked']) <= 200


def test_cau_dai_khong_mat_va_moi_cau_mot_tin(client, db, shop, zalo, one):  # noqa: F811
    one['reply'] = [dict(understood=True, text='A' * 1800), dict(understood=True, text='B' * 2500)]
    ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='câu một'), call('hoi_one', cau_hoi='câu hai'), say('Mực 12A còn 8 hộp.')])
    a, b, c = texts(zalo)[-3:]
    assert a == 'A' * 1800 and len(b) == one_hoi.MAX_TEXT and b.endswith(one_hoi.MORE) and c == 'Mực 12A còn 8 hộp.'
    assert last_log(db).answer.endswith(c) and last_log(db).answer.startswith('A')


@pytest.mark.parametrize('said', ['XONG', 'Xong.', ''])
def test_one_loi_thi_bao_loi_khong_gui_chu_xong(client, db, shop, zalo, one, said):  # noqa: F811
    one['reply'] = [one_outbox.OneError('x', 403)]
    out = ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='ai nợ'), say(said)])
    assert out.startswith('ONE chưa cho app hỏi') and 'tích quyền' in out


@pytest.mark.parametrize('last', [agent.AiError('hết giờ'), RuntimeError('hỏng'), say('')])
def test_ai_hong_luot_sau_van_giu_cau_cua_one(client, db, shop, zalo, one, last):  # noqa: F811
    out = ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='ai nợ'), last])
    assert out == ANSWER and last_log(db).answer == ANSWER


def test_tin_ke_tiep_khong_dua_so_cua_one_cho_ai(client, db, shop, zalo, one, monkeypatch):  # noqa: F811
    """Trưởng nhóm AI bật: mỗi tin gửi kèm đoạn chat trước cho AI; câu của ONE chỉ còn dấu đã trả lời."""
    monkeypatch.setattr(truong_nhom_chat, 'enabled', lambda *a: True)
    ask(client, db, zalo, shop['director'], [call('hoi_one', cau_hoi='ai nợ nhiều nhất'), say('XONG')])
    zalo['script'] = [say('Còn 8 hộp.')]
    client.post('/zalo/webhook', json=event(mid='m2', text='còn mực 12A không'), headers=H)
    asked = str(zalo['ai'][-1]['messages'])
    assert 'còn mực 12A không' in asked and one_hoi.SEEN in asked
    assert '5.000.000' not in str(zalo['ai']) and 'Công ty Thử' not in str(zalo['ai'])
