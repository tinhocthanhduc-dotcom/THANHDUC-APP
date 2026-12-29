"""Chỉ tiêu doanh thu từng nhân viên do ONE chia, app ghi vào Mục tiêu KPI và khóa ô (TUẤN 20/12/2026, ADR-0009 ONE chỗ 1)."""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from app import kpi as svc
from app import one_chi_tieu as oc
from app import one_outbox as ob
from app.config import get_settings
from app.models import AuditLog, KpiTarget
from test_ns3_kpi import MONTH, change, err, p  # noqa: F401  (fixture p)
from test_purchase_orders import purchase_people  # noqa: F401  (fixture)
from test_tk_tai_khoan import web_login


def item(code, target, kpi='sales.revenue'):
    return dict(seller_code=str(code), kpi=kpi, target=target, unit='vnd', set_by='split',
                updated_at='2026-11-01T00:00:00+00:00')


def target(db, uid, key='kd_doanh_thu'):
    return db.scalar(select(KpiTarget).where(KpiTarget.month == MONTH, KpiTarget.user_id == uid,
                                             KpiTarget.metric_key == key))


def test_ghi_chi_tieu_one_dung_nguoi_bo_dong_sai(db, p):
    sales, tech = p['sales'].id, p['technician'].id
    items = [item(sales, 6_250_000), item(sales, 3, 'sales.orders'), item(tech, 1_000_000), item(999999, 5),
             item('NV01', 5), item(sales, -1), dict(seller_code=str(sales), kpi='sales.revenue', target=True)]
    assert oc.apply(db, MONTH, items) == 1
    row = target(db, sales)
    assert row.target == Decimal(6_250_000) and row.set_by != p['director'].id
    assert target(db, tech) is None  # thợ không có ô doanh thu kinh doanh
    assert oc.apply(db, MONTH, [item(sales, 6_250_000)]) == 0  # số không đổi: không ghi lại
    v = target(db, sales).version
    assert oc.apply(db, MONTH, [item(sales, 7_000_000)]) == 1 and target(db, sales).version == v + 1
    logs = db.scalars(select(AuditLog).where(AuditLog.action == 'kpi.target')).all()
    assert len(logs) == 2 and all(log.after['source'] == 'ONE' for log in logs)


def test_giam_doc_sua_duoc_o_one_va_one_khong_ghi_de(db, p):
    """TUẤN 29/12/2026: ô luôn sửa được trong app; ô người nhập thì ONE không ghi đè."""
    gd, sales = p['director'], p['sales'].id
    oc.apply(db, MONTH, [item(sales, 6_250_000)])
    assert svc.one_suggested(db, MONTH) == {sales} and svc.one_suggested(db, date(2026, 10, 1)) == set()
    row = target(db, sales)
    # Lưu cả bảng mà không đổi số ONE: vẫn là số ONE, ONE còn cập nhật được.
    svc.save_targets(db, gd, MONTH, [change('kd_doanh_thu', 6_250_000, sales, row.version), change('kd_tien_thu', 3_000_000, sales)])
    assert svc.one_suggested(db, MONTH) == {sales} and target(db, sales, 'kd_tien_thu').target == 3_000_000
    assert oc.apply(db, MONTH, [item(sales, 7_000_000)]) == 1
    db.refresh(row)
    svc.save_targets(db, gd, MONTH, [change('kd_doanh_thu', 5_000_000, sales, row.version)])
    assert svc.one_suggested(db, MONTH) == set()
    assert oc.apply(db, MONTH, [item(sales, 9_000_000)]) == 0 and target(db, sales).target == 5_000_000
    assert oc.apply(db, MONTH, [item(sales, 0)]) == 0 and target(db, sales).target == 5_000_000


def test_one_rut_nguoi_chi_tieu_0_thi_khong_tinh_dat(db, p):
    gd, sales = p['director'], p['sales'].id
    assert oc.apply(db, MONTH, [item(sales, 0)]) == 0 and target(db, sales) is None  # chưa có ô: không tạo ô 0
    svc.save_targets(db, gd, MONTH, [change('kd_doanh_thu', 2_000_000)])  # mục tiêu chung
    oc.apply(db, MONTH, [item(sales, 6_250_000)])
    assert oc.apply(db, MONTH, [item(sales, 0)]) == 1 and target(db, sales).target == 0  # rút: ô về 0
    goals = svc.targets(db, MONTH)
    assert svc.target_for(goals, sales, 'kd_doanh_thu') is None  # không "đạt 200%", không lấy mục tiêu chung
    assert svc.target_for(goals, p['director'].id, 'kd_doanh_thu') == Decimal(2_000_000)


def test_run_once_hoi_thang_nay_va_thang_sau_khoa_thieu_quyen_cho_1_gio(db, p, monkeypatch):
    monkeypatch.setattr(get_settings(), 'one_url', 'http://one-api:8000')
    monkeypatch.setattr(get_settings(), 'one_outbox_key', 'one_app_' + 'k' * 43)
    monkeypatch.setitem(oc._state, 'next_at', None)
    paths = []

    def fake(method, path, body=None, timeout=15):
        paths.append((method, path))
        return dict(items=[item(p['sales'].id, 4_000_000)] if path.endswith('2026-11') else [])
    monkeypatch.setattr(ob, '_request', fake)
    now = datetime(2026, 11, 5, 3, tzinfo=timezone.utc)
    assert oc.run_once(db, now) == 1
    assert paths == [('GET', '/ext/v1/staff-targets?month=2026-11'), ('GET', '/ext/v1/staff-targets?month=2026-12')]
    assert oc.run_once(db, now) == 0 and len(paths) == 2  # chưa tới 30 phút

    def refused(method, path, body=None, timeout=15):
        raise ob.OneError('ONE trả 401', 401)
    monkeypatch.setattr(ob, '_request', refused)
    monkeypatch.setitem(oc._state, 'next_at', None)
    assert oc.run_once(db, now) == 0 and oc._state['next_at'] > now.replace(minute=50)
    monkeypatch.setattr(get_settings(), 'one_chi_tieu', False)
    monkeypatch.setitem(oc._state, 'next_at', None)
    assert not oc.enabled() and oc.run_once(db, now) == 0


def test_chep_thang_truoc_giu_o_da_co(db, p):
    gd, sales = p['director'], p['sales'].id
    svc.save_targets(db, gd, date(2026, 10, 1), [change('kd_doanh_thu', 9, sales), change('kd_tien_thu', 8, sales)])
    oc.apply(db, MONTH, [item(sales, 6_250_000)])
    svc.save_targets(db, gd, MONTH, [], copy=True)
    assert target(db, sales).target == Decimal(6_250_000) and target(db, sales, 'kd_tien_thu').target == 8


def test_trang_muc_tieu_o_one_sua_duoc_va_co_nhan(client, db, p):
    web_login(client, p['director'])
    assert 'ONE đề xuất' not in client.get('/kpi/muc-tieu?thang=2026-11').text
    oc.apply(db, MONTH, [item(p['sales'].id, 6_250_000)])
    html = client.get('/kpi/muc-tieu?thang=2026-11').text
    assert 'data-kpi-one' in html and html.count('<small class="kt-sub">ONE đề xuất</small>') == 1
    assert f"name=\"target:{p['sales'].id}:kd_doanh_thu\"" in html
