"""Khách gửi form trên website: app tự đọc, giao người, không cần ONE (app/khach_web.py, TUẤN 30/12/2026)."""
import http.client
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import dispatch_alerts, khach_web as kw, my_work, one_outbox as ob, truong_nhom
from app.config import get_settings
from app.errors import BusinessError
from app.models import AuditLog, Customer, CustomerPhone, DispatchZaloSent, WebRequest, ZaloChat
from test_web import csrf_of, service_login

URL, KEY = 'https://web.example.vn/wp-json/thanhduc-tools/v1/one/yeu-cau', 'k' * 48
NOW = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)   # thứ Tư 10:00 giờ Việt Nam


def feed_item(ident='q-1', kind='quote', at=NOW - timedelta(minutes=1), **more):
    return dict(id=ident, kind=kind, received_at=at.isoformat().replace('+00:00', 'Z'), **more)


@pytest.fixture
def web(db, make_user, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'zalo_bot_token', 'tok')
    monkeypatch.setattr(kw, '_now', lambda: NOW - timedelta(hours=1))
    monkeypatch.setitem(kw._one, 'next_at', None)
    monkeypatch.setitem(ob._hang, 'until', None)
    users = {n: make_user(n, r) for n, r in (('an', 'sales'), ('binh', 'sales'), ('sep', 'director'), ('kt', 'finance'))}
    db.add_all([ZaloChat(chat_id=f'c-{n}', chat_type='PRIVATE', display_name=n, user_id=users[n].id) for n in ('an', 'sep')])
    db.add(Customer(code='KTD-000001', name='Công ty An Phú', search_text='an phu'))
    db.flush()
    db.add(CustomerPhone(customer_code='KTD-000001', phone='0900000001'))
    db.commit()
    kw.save_settings(db, users['sep'], feed_url=URL, key=KEY, enabled=True, version=kw.config(db).version)
    state = dict(items=[], error=None, sent=[], users=users, calls=[])

    def fetch(url, key, now):
        state['calls'].append((url, key))
        if state['error']:
            raise kw.FeedError(state['error'])
        return state['items']

    def send(session, chat, body, user, kind):
        state['sent'].append((chat.chat_id, body))
    state['send'] = send
    monkeypatch.setattr(kw, 'fetch', fetch)
    return state


def run(db, web, now=NOW):
    return kw.run_once(db, now, web['send'])


def rows(db):
    db.expire_all()
    return db.query(WebRequest).order_by(WebRequest.id).all()


def test_khach_moi_duoc_giao_bao_zalo_va_hien_viec(db, web):
    web['items'] = [feed_item(phone='+84 900 000 001', product='Hộp mực TN-2385', quantity=2, area='Bình Tân', campaign_code='td136x')]
    assert run(db, web) == 1 and web['calls'] == [(URL, KEY)]
    row, = rows(db)
    an = web['users']['an']
    assert (row.owner_id, row.customer_code, row.phone, row.campaign_code, row.due_at) == (an.id, 'KTD-000001', '0900000001', 'TD136X', NOW + kw.REPLY_IN)
    assert len(web['sent']) == 1 and web['sent'][0][0] == 'c-an' and 'TN-2385 × 2' in web['sent'][0][1] and '0900' not in web['sent'][0][1]
    group = next(g for g in my_work.collect(db, an) if g['key'] == 'web_requests')
    assert group['count'] == 1 and group['rows'][0]['link'] == f'/khach-web#kw-{row.id}' and group['rows'][0]['customer'] == 'Công ty An Phú'
    assert run(db, web) == 0 and len(rows(db)) == 1 and len(web['sent']) == 1     # web gửi lại cùng mã: không nhân đôi
    truong_nhom.sync(db, NOW)
    task = next(t for t in truong_nhom.open_tasks(db) if t.item_key == 'web_requests')
    assert task.owner_id == an.id and task.due_at == row.due_at and task.item_key in truong_nhom.INSTANT


def test_chia_deu_va_giao_lai_khi_nguoi_cu_nghi(db, web):
    web['items'] = [feed_item('q-1'), feed_item('o-2', 'order', order_number='1024', order_total=1250000)]
    assert run(db, web) == 2
    an, binh = web['users']['an'], web['users']['binh']
    assert [r.owner_id for r in rows(db)] == [an.id, binh.id] and '1.250.000đ' in kw.need(rows(db)[1])
    an.active = False
    db.commit()
    run(db, web)
    assert [r.owner_id for r in rows(db)] == [binh.id, binh.id]


def test_khach_gui_truoc_khi_noi_khong_giao_viec(db, web):
    web['items'] = [feed_item('q-0', at=NOW - timedelta(hours=5))]
    assert run(db, web) == 0
    row, = rows(db)
    assert row.result == 'TRUOC_NOI' and row.owner_id is None and web['sent'] == []


def test_ngoai_gio_khong_nhan_dau_ca_moi_nhan(db, web):
    night = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)   # 22:00
    web['items'] = [feed_item(at=night)]
    assert run(db, web, night) == 1 and web['sent'] == []
    morning = datetime(2026, 12, 31, 1, 0, tzinfo=timezone.utc)  # 8:00
    assert rows(db)[0].due_at.astimezone(timezone.utc) == kw.zalo_doc_tin.work_start_after(db, night).astimezone(timezone.utc) + kw.REPLY_IN
    run(db, web, morning)
    assert len(web['sent']) == 1


def test_muc_sai_dang_bo_qua_khong_chan_muc_khac(db, web):
    web['items'] = ['x', feed_item('A!'), dict(id='q-2', kind='quote', received_at='hôm qua'), feed_item('q-3', at=NOW + timedelta(hours=2)),
                    feed_item('q-4', kind='xx'), feed_item('q-5', phone=5, quantity=True, order_total=-1, page='javascript:alert(1)', campaign_code='<b>', name='A\0B')]
    assert run(db, web) == 1
    row, = rows(db)
    assert (row.ext_id, row.phone, row.quantity, row.order_total, row.page, row.campaign_code, row.name) == ('q-5', '', None, None, '', '', 'AB')


def test_web_hong_bao_giam_doc_mot_lan_moi_ngay(db, web):
    web['error'] = 'khoa'
    run(db, web)
    assert kw.config(db).error == 'khoa' and web['sent'] == []
    for minutes in (31, 32, 90):
        run(db, web, NOW + timedelta(minutes=minutes))
    assert [c for c, _ in web['sent']] == ['c-sep'] and 'Cổng ONE' in web['sent'][0][1]
    web['error'] = None
    run(db, web, NOW + timedelta(minutes=95))
    assert kw.config(db).error == '' and kw.config(db).failing_since is None


def test_tat_thi_khong_doc(db, web):
    kw.save_settings(db, web['users']['sep'], feed_url=URL, key='', enabled=False, version=kw.config(db).version)
    assert run(db, web) == 0 and web['calls'] == []


def test_cai_dat_quyen_dia_chi_khoa(db, web):
    boss, v = web['users']['sep'], kw.config(db).version

    def save(**kwargs):
        return kw.save_settings(db, kwargs.pop('user', boss), **{**dict(feed_url=URL, key='', enabled=True, version=v), **kwargs})
    with pytest.raises(BusinessError) as exc:
        save(user=web['users']['an'])
    assert exc.value.status == 403
    for bad in ('http://web.example.vn/a', 'https://192.168.1.2/a', 'https://localhost/a', 'https://a:b@web.example.vn/a', 'https://web.example.vn:8443/a',
                'https://web.example.vn/a?x=1', 'https://web.example.vn'):
        with pytest.raises(BusinessError):
            save(feed_url=bad, key=KEY)
    with pytest.raises(BusinessError):
        save(key='ngan')
    with pytest.raises(BusinessError):
        save(feed_url='https://khac.example.vn/a')   # đổi địa chỉ phải dán lại khóa: khóa cũ không gửi sang nơi khác
    with pytest.raises(BusinessError) as exc:
        save(version=v - 1)
    assert exc.value.code == 'VERSION_CONFLICT'
    logged = json.dumps([[a.before, a.after] for a in db.query(AuditLog).filter(AuditLog.action == 'web_form.settings')])
    assert KEY not in logged and KEY not in kw.config(db).key_enc


def test_goi_web_that(monkeypatch):
    """Khóa ở tiêu đề, không theo chuyển hướng, không gọi địa chỉ nội bộ, mã lỗi đúng loại."""
    seen = {}

    class Opener:
        def open(self, req, timeout):
            seen.update(url=req.full_url, auth=req.get_header('Authorization'), timeout=timeout)
            if isinstance(seen.get('give'), Exception):
                raise seen['give']
            return io.BytesIO(seen['give'])
    monkeypatch.setattr(kw.urllib.request, 'build_opener', lambda *h: seen.update(handlers=h) or Opener())
    monkeypatch.setattr(kw.socket, 'getaddrinfo', lambda *a, **k: [(0, 0, 0, '', (seen.get('ip', '8.8.8.8'), 443))])
    seen['give'] = b'{"items": [{"id": "q-1"}]}'
    assert kw.fetch(URL, KEY, NOW) == [{'id': 'q-1'}]
    assert seen['url'].endswith('?since=2026-12-28T03%3A00%3A00Z') and seen['auth'] == f'Bearer {KEY}' and seen['handlers'] == (kw._NoRedirect,)
    assert kw._NoRedirect().redirect_request(None, None, 302, '', {}, 'https://x') is None
    for give, code in ((urllib.error.HTTPError(URL, 401, '', {}, None), 'khoa'), (urllib.error.HTTPError(URL, 404, '', {}, None), 'dia_chi'),
                       (urllib.error.HTTPError(URL, 302, '', {}, None), 'web'), (TimeoutError(), 'mang'), (http.client.IncompleteRead(b'{'), 'mang'),
                       (http.client.BadStatusLine('x'), 'mang'), (b'<html>', 'du_lieu'), (b'[]', 'du_lieu')):
        seen['give'] = give
        with pytest.raises(kw.FeedError) as exc:
            kw.fetch(URL, KEY, NOW)
        assert exc.value.code == code
    seen.update(ip='127.0.0.1', give=b'{"items": []}', url='')
    with pytest.raises(kw.FeedError):
        kw.fetch(URL, KEY, NOW)
    assert seen['url'] == ''


# ---------- ONE ----------

@pytest.fixture
def one(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_test')
    state = dict(sent=[], reply=dict(website=['q-1', 'q-la']))

    def request(method, path, body=None, timeout=15):
        state['sent'].append(body['items'])
        if isinstance(state['reply'], Exception):
            raise state['reply']
        return state['reply']
    monkeypatch.setattr(ob, '_request', request)
    return state


def test_bao_one_chi_ma_va_gio(db, web, one):
    web['items'] = [feed_item(phone='0900000001', name='Chị Test', note='bí mật')]
    run(db, web)
    row, = rows(db)
    kw.report_one(db, NOW)
    assert set(one['sent'][0][0]) == {'id', 'source', 'received_at'} and rows(db)[0].one_done_at is None
    kw.finish(db, web['users']['an'], row.id, 'DA_TRA_LOI', row.version)
    assert kw.report_one(db, NOW + timedelta(minutes=1)) == 0 and len(one['sent']) == 1        # 2 phút một lần
    assert kw.report_one(db, NOW + timedelta(minutes=3)) == 1 and 'replied_at' in one['sent'][1][0]
    assert kw.report_one(db, NOW + timedelta(minutes=6)) == 0 and len(one['sent']) == 2        # báo xong thì thôi


@pytest.mark.parametrize('reply', [dict(created=0, skipped={'source': 1}), ob.OneError('x', 422), ob.OneError('x'), []])
def test_one_cu_hoac_tat_khong_anh_huong(db, web, one, reply):
    web['items'], one['reply'] = [feed_item()], reply
    assert run(db, web) == 1 and kw.report_one(db, NOW) == 0
    assert rows(db)[0].one_done_at is None and rows(db)[0].owner_id


def test_khong_noi_one_thi_khong_goi(db, web, one, monkeypatch):
    monkeypatch.setattr(get_settings(), 'one_outbox_key', '')
    web['items'] = [feed_item()]
    assert run(db, web) == 1 and kw.report_one(db, NOW) == 0 and one['sent'] == []


def test_one_treo_chi_cho_mot_lan(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(cfg, 'one_outbox_key', 'one_app_test')
    monkeypatch.setitem(ob._hang, 'until', None)
    ticks, calls = iter([0, 15, 0, 0, 0, 0.1]), []
    monkeypatch.setattr(ob, 'clock', SimpleNamespace(monotonic=lambda: next(ticks)))

    def hang(req, timeout):
        calls.append(req.full_url)
        raise TimeoutError
    monkeypatch.setattr(ob.urllib.request, 'urlopen', hang)
    for _ in range(5):
        with pytest.raises(ob.OneError) as exc:
            ob._request('GET', '/x')
        assert exc.value.status is None
    assert len(calls) == 1
    ob._hang['until'] = None
    for _ in range(2):                 # ONE tắt hẳn: từ chối ngay, không cần nghỉ
        with pytest.raises(ob.OneError):
            ob._request('GET', '/x')
    assert len(calls) == 3


def test_ba_vong_nen_khoa_rieng_va_viec_one_khong_o_vong_chinh():
    from app import attendance_auto, debt_reminder, morning_report, web_push, zns_tu_gui
    ids = [lock for _, lock, _ in dispatch_alerts.LOOPS] + [m.LOCK_ID for m in (attendance_auto, debt_reminder, morning_report, web_push, zns_tu_gui)]
    assert len(ids) == len(set(ids)) == 8
    main, one_jobs, web_jobs = (jobs() for _, _, jobs in dispatch_alerts.LOOPS)
    assert not any(j.__module__.startswith(('app.one_', 'app.khach_web')) for j in main)
    assert len(main) == 6 and len(one_jobs) == 6 and web_jobs == (kw.run_once,)


def test_mot_viec_loi_khong_chan_viec_sau(engine):
    ran = []

    def bad(session):
        raise RuntimeError('hỏng')
    dispatch_alerts._round(engine, (bad, lambda session: ran.append(1)))
    assert ran == [1]


# ---------- màn hình ----------

def test_man_hinh_quyen_va_danh_dau(client, db, web):
    web['items'] = [feed_item('q-1', phone='0900000009', product='Máy in <b>', name='Chị Test', campaign_code='TD1')]
    run(db, web)
    row, = rows(db)
    path = f'/khach-web/{row.id}/xong'

    def key(page):
        return page.split('name="form_key" value="')[1].split('"')[0]
    service_login(client, web['users']['an'])
    page = client.get('/khach-web').text
    assert 'tel:0900000009' in page and 'Máy in &lt;b&gt;' in page and 'Nối website' not in page
    quote = client.get(f'/bao-gia/moi?khach_web={row.id}').text
    assert 'WEB-q-1' in quote and 'TD1' in quote
    r = client.post('/khach-web/cai-dat', data=dict(csrf=csrf_of(page), form_key=key(page), feed_url=URL, key=KEY, version=2), follow_redirects=False)
    assert 'loi=' in r.headers['location']

    service_login(client, web['users']['binh'])
    other = client.get('/khach-web').text
    assert '0900000009' not in other and 'WEB-q-1' not in client.get(f'/bao-gia/moi?khach_web={row.id}').text
    with pytest.raises(BusinessError):
        kw.finish(db, web['users']['binh'], row.id, 'BO', row.version)
    db.rollback()   # nhả khóa dòng

    service_login(client, web['users']['kt'])
    assert client.get('/khach-web').status_code == 403

    service_login(client, web['users']['sep'])
    page = client.get('/khach-web').text
    assert 'Nối website' in page and KEY not in page and '0900000009' in page
    old = client.post(path, data=dict(csrf=csrf_of(page), form_key=key(page), version=row.version - 1, result='DA_TRA_LOI'), follow_redirects=False)
    assert 'loi=' in old.headers['location'] and rows(db)[0].done_at is None
    page = client.get('/khach-web').text
    client.post(path, data=dict(csrf=csrf_of(page), form_key=key(page), version=row.version, result='DA_TRA_LOI'), follow_redirects=False)
    row, = rows(db)
    assert row.result == 'DA_TRA_LOI' and row.done_by == web['users']['sep'].id
    assert 'Đã trả lời' in client.get('/khach-web?tt=xong').text
    assert db.query(AuditLog).filter(AuditLog.action == 'web_request.done').count() == 1
    assert db.query(DispatchZaloSent).filter(DispatchZaloSent.mark == f'kw:{row.id}').count() == 1
