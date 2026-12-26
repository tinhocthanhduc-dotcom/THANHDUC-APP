"""Giám đốc hỏi ONE qua Zalo (ONE-228): chỉ giám đốc, gửi nguyên văn, AI không thấy số."""
import pytest

from app import one_hoi, one_outbox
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
    zalo['script'] = script
    client.post('/zalo/webhook', json=event(mid='m1', text=text), headers=H)
    return texts(zalo)[-1]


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
    one['reply'], out = [step], []
    assert word in one_hoi.handler(out)(dict(cau_hoi='a'))['loi'] and out == []


def test_gioi_han_so_lan_hoi(one):
    one['reply'] = [dict(understood=True, text=str(i)) for i in range(5)]
    out = []
    run = one_hoi.handler(out)
    assert run({})['loi'] == 'Thiếu câu hỏi.'
    assert [('loi' in run(dict(cau_hoi='a ' * 300))) for _ in range(5)] == [False, False, False, True, True]
    assert out == ['0', '1', '2'] and max(len(a[2]['question']) for a in one['asked']) <= 200
