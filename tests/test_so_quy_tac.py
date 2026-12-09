"""C2 Sổ quy tắc (TUẤN duyệt mẫu 09/12/2026): một chỗ ghi luật đang chạy, nhân viên xem luật vai trò mình,
đổi hạn mức/hoa hồng/KPI mặc định áp từ ngày 1 tháng sau, luật đổi 2 lần trong 30 ngày có ⚠."""
from datetime import date, timedelta

import pytest

from app import approval_limits as limits_svc
from app import commissions
from app import rulebook as book
from app.config import get_settings
from app.errors import BusinessError
from app.models import ApprovalLimit
from test_tk_tai_khoan import web_login


def _rule(db, boss, **kw):
    data = dict(target='THO', pct=2, fixed_amount=10000, effective_from='2026-11-01', reason='Thử sổ quy tắc')
    data.update(kw)
    return commissions.add_rule(db, boss, data)


def test_registry_is_consistent():
    keys = [r.key for r in book.CODE_RULES]
    assert len(keys) == len(set(keys))
    valid_roles = set(book.STAFF_ROLES)
    for r in book.CODE_RULES:
        assert r.chapter in book.CHAPTER_KEYS and r.source in book.SOURCES and set(r.roles) <= valid_roles, r.key
        assert all(day <= r.since for day, _, _ in r.history) or r.history == (), r.key
        if r.history:
            assert r.history[-1][0] == r.since, r.key
    rows = book._code_rows(book.today())
    assert all('{' not in x['value'] for x in rows)
    s = get_settings()
    gio = next(x for x in rows if x['key'] == 'gio_lam')['value']
    assert gio.startswith(f'{s.work_start.hour}:{s.work_start.minute:02d}') and f'{s.work_end.hour}:{s.work_end.minute:02d}' in gio
    # Luật trong code khớp code: công chuẩn mặc định 26, nút đổi hạn mức đọc đúng bảng.
    from app.models import EmployeeSalaryVersion
    assert str(EmployeeSalaryVersion.__table__.c.standard_days.server_default.arg) == '26'
    assert set(book.LIMIT_ROLES) == set(limits_svc.KEYS)


def test_director_book_and_staff_view(client, db, make_user):
    boss, tho, tho2, kt = (make_user('sq.boss', 'director'), make_user('sq.tho', 'technician'),
                           make_user('sq.tho2', 'technician'), make_user('sq.kt', 'finance'))
    _rule(db, boss)
    _rule(db, boss, user_id=tho2.id, pct=0, fixed_amount=20000, reason='Riêng thợ 2')
    chapters = {c['key']: c for c in book.current(db, boss)}
    assert set(chapters) == set(book.CHAPTER_KEYS)
    luong = [r['title'] for r in chapters['luong']['rows']]
    assert 'Hoa hồng Thợ · mặc định' in luong and any('riêng' in t for t in luong)
    assert any(r['key'] == 'hm:TU_XAC_NHAN' for r in chapters['tien']['rows'])

    mine = {r['key'] for c in book.current(db, tho) for r in c['rows']}
    assert 'dung_han' not in mine and 'dung_hen' in mine and 'muc_hop' in mine
    assert not any(k.startswith('hm:') for k in mine)          # thợ không thấy hạn mức duyệt
    assert not any(k.endswith(f':{tho2.id}:') for k in mine)    # không thấy mức riêng của người khác
    assert any(k.endswith(f':{tho2.id}:') for c in book.current(db, tho2) for k in [r['key'] for r in c['rows']])
    kt_keys = {r['key'] for c in book.current(db, kt) for r in c['rows']}
    assert 'hm:TU_XAC_NHAN' in kt_keys and 'muc_hop' not in kt_keys
    with pytest.raises(BusinessError):
        book.history(db, tho)

    web_login(client, tho)
    assert client.get('/so-quy-tac').status_code == 403
    page = client.get('/quy-tac-cua-toi')
    assert page.status_code == 200 and 'Quy tắc của tôi' in page.text and 'Đúng hẹn' in page.text and 'Kế toán tự xác nhận' not in page.text
    client.cookies.clear()
    web_login(client, boss)
    for tab in ('dang', 'lich-su', 'sap', 'in'):
        r = client.get('/so-quy-tac?tab=' + tab)
        assert r.status_code == 200 and 'Sổ quy tắc' in r.text, tab
    assert 'Giờ làm và chấm công' in client.get('/so-quy-tac').text


def test_limits_default_next_month_and_upcoming(client, db, make_user):
    boss = make_user('sq2.boss', 'director')
    today = limits_svc.today()
    nxt = limits_svc.next_month_first(today)
    with pytest.raises(BusinessError) as exc:
        limits_svc.save(db, boss, dict(limits_svc.DEFAULTS), today - timedelta(days=1))
    assert exc.value.code == 'BAD_LIMIT_DATE'
    limits_svc.save(db, boss, {**limits_svc.DEFAULTS, 'TAM_UNG': 3_000_000}, nxt)
    assert limits_svc.limits(db)['TAM_UNG'] == 2_000_000             # hôm nay vẫn mức cũ
    assert limits_svc.limits(db, nxt)['TAM_UNG'] == 3_000_000        # tới ngày thì mức mới
    assert [p['key'] for p in limits_svc.pending(db)] == ['TAM_UNG']
    soon = book.upcoming(db, boss)
    assert soon and soon[0]['since'] == nxt and '3.000.000' in soon[0]['value']
    hist = book.history(db, boss)
    assert any(h['key'] == 'hm:TAM_UNG' and h['day'] == nxt for h in hist)
    # Lưu lại đúng mức đang chạy với ngày tương lai = bỏ mức chờ.
    limits_svc.save(db, boss, dict(limits_svc.DEFAULTS), nxt)
    assert limits_svc.pending(db) == [] and db.get(ApprovalLimit, 'TAM_UNG', populate_existing=True).pending_value is None
    # Áp ngay hôm nay.
    limits_svc.save(db, boss, {**limits_svc.DEFAULTS, 'TAM_UNG': 4_000_000}, today)
    assert limits_svc.limits(db)['TAM_UNG'] == 4_000_000

    csrf = web_login(client, boss)
    page = client.get('/han-muc-duyet').text
    assert f'name="effective_from" value="{nxt.isoformat()}"' in page and 'Ngày 1 tháng sau' in page
    form = {k: str(v) for k, v in limits_svc.DEFAULTS.items()}
    r = client.post('/han-muc-duyet', data=dict(csrf=csrf, **{**form, 'HUY_HANG': '700.000'}, effective_from=nxt.isoformat()))
    assert r.status_code == 200 and 'Mức mới chờ áp dụng' in r.text
    assert limits_svc.limits(db)['HUY_HANG'] == 500_000


def test_warn_on_second_change_within_30_days(db, make_user):
    boss = make_user('sq3.boss', 'director')
    _rule(db, boss, effective_from='2026-11-01')
    _rule(db, boss, effective_from='2026-11-20', pct=3, reason='Đổi lần 1')
    _rule(db, boss, effective_from='2026-12-01', pct=4, reason='Đổi lần 2')
    hist = [h for h in book.history(db, boss) if h['key'] == 'hh:THO:0:']
    assert len(hist) == 3 and all(h['warn'] for h in hist)
    assert hist[0]['old'].startswith('3%') and hist[0]['new'].startswith('4%')
    assert book.changed_keys([dict(key='a', day=date(2026, 1, 1)), dict(key='a', day=date(2026, 3, 1))]) == set()


def test_commission_and_kpi_forms_default_next_month(client, db, make_user, monkeypatch):
    boss = make_user('sq4.boss', 'director')
    web_login(client, boss)
    nxt = limits_svc.next_month_first(commissions._now().astimezone(commissions.TZ).date())
    page = client.get('/hoa-hong/quy-tac').text
    assert f'name="effective_from" value="{nxt.isoformat()}"' in page
    r = _rule(db, boss, effective_from='2026-01-01')
    page = client.get('/hoa-hong/quy-tac').text
    assert 'Đổi từ tháng sau' in page
    # Thay bản (sửa sai) giữ ngày của bản cũ như trước.
    assert 'value="2026-01-01"' in client.get(f'/hoa-hong/quy-tac?thay={r.id}').text
