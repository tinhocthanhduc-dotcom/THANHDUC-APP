"""B1 đo việc dùng thật (TUẤN duyệt mẫu 09/12/2026): lượt mở màn ghi người; tab Ai dùng gì; việc anh làm thay; tin tuần."""
import shutil
from datetime import datetime

from app import audit, perf, usage
from app.models import User
from test_tk_tai_khoan import web_login


def fresh():
    shutil.rmtree(perf.folder(), ignore_errors=True)


def opened(route, uid, n=1, st=200, m='GET'):
    perf.write([dict(k='s', m=m, r=route, st=st, ms=5, q=1, db=1, b=10, u=uid) for _ in range(n)])


def test_open_logs_user_id_and_polling_not_counted(client, make_user, db):
    fresh()
    sales = make_user('dung.banhang', 'sales')
    web_login(client, sales)
    assert client.get('/don-ban').status_code == 200
    client.get('/ca-nhan/thong-bao')
    rows = [r for r in perf.read(1) if r['k'] == 's']
    assert any(r['r'] == '/don-ban' and r['u'] == sales.id for r in rows)
    people = usage.who_uses(db, 7)
    me = next(p for p in people if p['id'] == sales.id)
    labels = dict(me['top'] + me['rest'])
    assert labels.get('Đơn bán', 0) >= 1 and '/ca-nhan/thong-bao' not in labels
    # Trang chỉ giám đốc/quản trị: nhân viên bị chặn.
    assert client.get('/toc-do?tab=dung').status_code == 403


def test_sub_account_merged_and_page_lists(client, make_user, db):
    fresh()
    boss = make_user('dung.gd', 'director')
    thanh = make_user('dung.thanh', 'dispatcher', 'warehouse')
    kt = make_user('dung.thanh_kt', 'technician')
    kt.main_user_id = thanh.id
    thanh.full_name, kt.full_name = 'Nguyễn Bình Thạnh', 'Thạnh_KT'
    db.commit()
    opened('/tho', kt.id, 3)
    opened('/dieu-phoi', thanh.id, 2)
    opened('/don-ban', thanh.id, 1, st=403)           # bị chặn: không tính
    opened('/don-ban', thanh.id, 1, m='POST')         # lưu: không tính
    people = usage.who_uses(db, 7)
    p = next(x for x in people if x['id'] == thanh.id)
    assert p['n'] == 5 and p['subs'] == ['Thạnh_KT'] and dict(p['top']) == {'Hôm nay': 3, 'Điều phối': 2}
    assert not any(x['id'] == kt.id for x in people)
    web_login(client, boss)
    page = client.get('/toc-do?tab=dung&ky=30-ngay')
    assert page.status_code == 200
    assert 'Nguyễn Bình Thạnh' in page.text and 'gồm Thạnh_KT' in page.text and 'Ai dùng gì · 30 ngày' in page.text
    assert 'Màn không ai mở trong 30 ngày' in page.text and 'Mới có 1 ngày số liệu' in page.text
    # Tab Tốc độ vẫn như cũ.
    assert 'Trên máy người dùng' in client.get('/toc-do').text


def test_idle_screens_from_menu(db):
    fresh()
    opened('/don-ban/{order_id}', 1)
    labels = {m['label'] for m in usage.idle_screens()}
    assert 'Đơn bán' not in labels and 'Bảng lương' in labels
    assert not any(m['label'] == 'Sửa báo thu' for m in usage.idle_screens())   # mục ẩn không liệt kê


def test_director_doing_staff_work(db, make_user):
    boss = make_user('dung.gd2', 'director')
    boss_kt = make_user('dung.gd2_kt', 'technician')
    boss_kt.main_user_id = boss.id
    staff = make_user('dung.kt2', 'finance')
    db.commit()
    for user, n in ((boss, 2), (boss_kt, 1), (staff, 3)):
        for i in range(n):
            audit.record(db, user, 'sales_receipt.report', 'sales_receipt', f'{user.id}-{i}', None, {})
    audit.record(db, staff, 'cash_doc.create', 'cash_doc', '1', None, {})
    audit.record(db, boss, 'customer.update', 'customer', '1', None, {})   # không phải việc trong danh sách
    db.commit()
    rows = {t['label']: t for t in usage.done_for_staff(db, now=datetime.now(perf.VN))}
    assert rows['Lập báo thu'] == dict(label='Lập báo thu', me=3, staff=3, share=50, warn=True)
    assert rows['Lập phiếu thu chi']['me'] == 0 and not rows['Lập phiếu thu chi']['warn']
    assert 'Nhận đơn dịch vụ' not in rows


def test_weekly_text(db, make_user):
    fresh()
    boss = make_user('dung.gd3', 'director')
    phong = make_user('dung.phong', 'technician')
    phong.full_name = 'Đoàn Cảnh Phong'
    db.commit()
    opened('/tho', phong.id, 4)
    audit.record(db, boss, 'sales_receipt.report', 'sales_receipt', 'x', None, {})
    db.commit()
    body = usage.weekly_text(db, 'https://app')
    assert body.startswith('📊 DÙNG APP TUẦN') and 'Phong 4 lượt' in body and 'Hôm nay' in body
    assert '1 lập báo thu (100%)' in body and 'https://app/toc-do?tab=dung' in body
    fresh()
    assert usage.weekly_text(db, 'https://app') is None
