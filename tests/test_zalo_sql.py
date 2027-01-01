"""Phân tích sâu (TUẤN duyệt 27/12/2026, Q1): giám đốc trên máy Z2, SQL chỉ đọc, che cột bí mật."""
import pytest

from app import zalo_agent as agent, zalo_sql as zs
from app.models import Customer, User
from test_zalo_tro_ly import call, last_log, linked, say, shop, texts, zalo  # noqa: F401


@pytest.mark.parametrize('sql', [
    "update customers set name = 'x'", "select 1; delete from customers", "with x as (delete from customers returning *) select * from x",
    "select * from public.users", "select pg_read_file('/etc/passwd')", "select password_hash from users",
    "select set_config('a', 'b', false)", "select 1 -- chú thích", "select query_to_xml('select 1', true, true, '')",
    "select * into t from customers", "copy customers to stdout", "select token from quick_quotes", "",
])
def test_chan_cau_khong_phai_chi_doc(sql):
    with pytest.raises(ValueError):
        zs.check(sql)


def test_cho_cau_doc_va_chuoi_co_tu_khoa(db):
    assert zs.check("select name from customers where name ilike '%update;%'") .startswith('select')
    assert zs.check('with t as (select 1 as a) select a from t;') == 'with t as (select 1 as a) select a from t'


def test_chay_doc_che_cot_bi_mat_va_gioi_han(db, make_user):
    u = make_user('sql.gd', 'director')
    db.add(Customer(code='KTD-000001', name='An Phú', search_text='an phu'))
    db.commit()
    secret = db.get(User, u.id).password_hash
    out = zs.run(db, "select count(*) as so_khach from customers")
    assert out['cot'] == ['so_khach'] and out['dong'] == [[1]]
    for sql in ('select * from users', 'select u from users u', 'with recursive r as (select 1 as n) select u.*, r.n from users u, r'):
        res = zs.run(db, sql)
        assert 'loi' not in res, res
        assert secret not in str(res) and 'password_hash' not in res['cot'], sql
    big = zs.run(db, 'select g from generate_series(1, 500) g')
    assert big['so_dong'] == 200 and big['con_nua']
    assert 'loi' in zs.run(db, "select nextval('users_id_seq')")  # giao dịch chỉ đọc
    assert 'Truy vấn lỗi' in zs.run(db, 'select khong_co from customers')['loi']
    db.expire_all()
    assert db.get(Customer, 'KTD-000001').name == 'An Phú'


def test_xem_bang():
    names = zs.tables()['bang']
    assert any(x.startswith('sales_orders') for x in names)
    cols = ' '.join(zs.tables('users')['cot'])
    assert 'full_name' in cols and 'password_hash' not in cols
    assert 'loi' in zs.tables('khong_co_bang')


def test_chi_giam_doc_tren_z2(client, db, shop, zalo, monkeypatch):
    assert zs.enabled(shop['director'], 'claude') and not zs.enabled(shop['director'], 'api') and not zs.enabled(shop['finance'], 'codex')
    monkeypatch.setattr(agent, '_staff_engine', lambda session: 'claude')
    monkeypatch.setattr(agent, 'ask_z2', lambda session, log, engine, messages, tools: agent.ask_ai(messages, tools))
    linked(client, db, chat='c-gd', user=shop['director'])
    zalo['script'] += [call('truy_van_sql', sql='select count(*) as n from customers', muc_dich='đếm khách'), say('Có 1 khách.')]
    client.post('/zalo/webhook', json=__import__('test_zalo_tin_nhan').event(mid='q1', text='bao nhiêu khách', chat='c-gd'), headers=zalo_headers())
    assert 'truy_van_sql' in zalo['ai'][0]['tools'] and texts(zalo)[-1] == 'Có 1 khách.'
    assert last_log(db).tools[0]['vao']['sql'].startswith('select count')
    linked(client, db, chat='c-kt', user=shop['finance'])
    zalo['script'] += [say('Dạ.')]
    client.post('/zalo/webhook', json=__import__('test_zalo_tin_nhan').event(mid='q2', text='bao nhiêu khách', chat='c-kt'), headers=zalo_headers())
    assert 'truy_van_sql' not in zalo['ai'][-1]['tools']


def zalo_headers():
    from test_zalo_tin_nhan import H
    return H
