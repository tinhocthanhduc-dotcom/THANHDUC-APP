"""Tài khoản phụ của cùng một người (TUẤN duyệt 08/12/2026): Thạnh_KT → Thạnh; Tuấn_KT → giám đốc."""
from datetime import date

import pytest
from sqlalchemy import select

from app import commissions as svc, kpi, payroll, users
from app.errors import BusinessError
from app.models import AuditLog, Employee
from test_ns3_kpi import p, purchase_people, stamp  # noqa: F401
from test_ns4_commissions import people, rule, receipt, _g05_ticket, JAN  # noqa: F401


def link(db, p, sub, main):
    db.refresh(sub)
    return users.update(db, p['admin'], sub.id, list(sub.roles), users.marker(sub), main_user_id=main.id if main else '')


def test_sub_account_merges_kpi_and_commission_into_main(db, people, make_user):
    p = people
    kt = make_user('kpi.dispatcher_kt', 'technician')
    link(db, p, kt, p['dispatcher'])
    assert kt.main_user_id == p['dispatcher'].id
    entry = db.scalar(select(AuditLog).where(AuditLog.entity == 'user', AuditLog.entity_id == str(kt.id)).order_by(AuditLog.id.desc()))
    assert entry.before['main_user_id'] is None and entry.after['main_user_id'] == p['dispatcher'].id
    rule(db, p, 'THO')
    t = _g05_ticket(db, p, 'DV-KT', kt, kt)
    receipt(db, p, t, 540000)
    line = next(r for r in svc.draft(db, JAN) if r['ticket_id'] == t.id)
    assert line['user_id'] == kt.id and line['amount'] > 0          # phiếu vẫn ghi đúng tài khoản đã làm
    actual = kpi.compute(db, JAN)
    assert kt.id not in actual                                       # không còn thẻ KPI riêng
    assert actual[p['dispatcher'].id]['tho_hoan_thanh'] == 1          # vai trò thợ cộng vào người chính
    assert 'dp_giao_viec' in actual[p['dispatcher'].id]
    detail = kpi.detail(db, p['director'], JAN, p['dispatcher'].id, 'tho_hoan_thanh')
    assert [r['number'] for r in detail] == ['DV-KT']
    svc.lock(db, p['director'], JAN)
    assert svc.month_total(db, [p['dispatcher'].id], JAN)[p['dispatcher'].id] == line['amount']
    assert kt.id not in {e.user_id for e, _ in payroll._people(db, JAN)}


def test_director_sub_account_earns_no_commission(db, people, make_user):
    p = people
    gd_kt = make_user('kpi.gd_kt', 'technician')
    link(db, p, gd_kt, p['director'])
    rule(db, p, 'THO')
    t = _g05_ticket(db, p, 'DV-GD', gd_kt, gd_kt)
    other = _g05_ticket(db, p, 'DV-T', p['technician'], p['technician'])
    for x in (t, other):
        receipt(db, p, x, 540000)
    owners = {r['ticket_id'] for r in svc.draft(db, JAN) if r['source'] == 'PHIEU_DV'}
    assert t.id not in owners and other.id in owners
    assert gd_kt.id not in kpi.compute(db, JAN)


def test_link_validation(db, people, make_user):
    p = people
    kt = make_user('kpi.kt2', 'technician')
    with pytest.raises(BusinessError) as e:
        link(db, p, p['technician'], p['dispatcher'])                # còn hồ sơ nhân viên
    assert e.value.code == 'SUB_HAS_EMPLOYEE'
    with pytest.raises(BusinessError) as e:
        link(db, p, kt, kt)
    assert e.value.code == 'BAD_MAIN_USER'
    with pytest.raises(BusinessError) as e:
        link(db, p, p['director'], p['dispatcher'])                  # giám đốc không làm tài khoản phụ
    assert e.value.code == 'BAD_MAIN_USER'
    link(db, p, kt, p['dispatcher'])
    kt3 = make_user('kpi.kt3', 'technician')
    with pytest.raises(BusinessError) as e:
        link(db, p, kt3, kt)                                         # chính là tài khoản phụ
    assert e.value.code == 'BAD_MAIN_USER'
    # Kết thúc hồ sơ trước thì gắn được; bỏ chọn thì về tài khoản chính.
    emp = db.scalar(select(Employee).where(Employee.user_id == p['technician'].id))
    emp.end_date = date(2026, 11, 30)
    db.commit()
    assert link(db, p, p['technician'], p['dispatcher']).main_user_id == p['dispatcher'].id
    assert link(db, p, p['technician'], None).main_user_id is None


def test_account_pages_show_link(client, db, people, make_user):
    from test_tk_tai_khoan import web_login
    p = people
    kt = make_user('kpi.kt4', 'technician')
    link(db, p, kt, p['dispatcher'])
    web_login(client, p['admin'])
    page = client.get(f'/tai-khoan/{kt.id}/sua').text
    assert 'Tài khoản phụ của' in page and f'value="{p["dispatcher"].id}" selected' in page
    assert 'data-main-user' in client.get(f'/tai-khoan/{kt.id}').text
    assert 'data-sub-users' in client.get(f'/tai-khoan/{p["dispatcher"].id}').text
