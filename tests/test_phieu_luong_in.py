"""Phiếu lương A4 từng người + in tất cả (duyệt 02/12/2026)."""
from sqlalchemy import select

from app import payroll as svc
from app.models import AttendanceMonthLock,CommissionLine,CommissionMonth
from test_ns5_payroll import JAN,p,money,ready,summary  # noqa: F401 (fixture)
from test_tk_tai_khoan import web_login


def _commission(db,p,amount=150000,note='Điều chỉnh: thưởng phiếu khó'):
    db.add(CommissionLine(month=JAN,user_id=p['technician'].id,source='DIEU_CHINH',base=987654,pct=0,fixed_amount=0,paid_ratio=0,
        entitled=amount,previous=0,amount=amount,note=note,created_by=p['director'].id,created_at=svc._now()));db.commit()


def test_director_prints_draft_all_and_one(client,db,p,money,monkeypatch):
    summary(monkeypatch);ready(db,p)
    web_login(client,p['director'])
    board=client.get('/luong?thang=2027-01').text
    assert 'In tất cả (3 phiếu)' in board and '/luong/in?thang=2027-01&nv=' in board
    page=client.get('/luong/in?thang=2027-01');assert page.status_code==200
    assert page.text.count('data-payslip=')==3 and 'BẢN NHÁP' in page.text and 'Cache-Control' in page.headers
    assert 'PHIẾU LƯƠNG' in page.text and 'THỰC NHẬN' in page.text
    one=db.scalar(select(svc.Employee).where(svc.Employee.user_id==p['sales'].id))
    single=client.get(f'/luong/in?thang=2027-01&nv={one.id}').text
    assert single.count('data-payslip=')==1 and p['sales'].full_name in single and p['technician'].full_name not in single
    assert client.get('/luong/in?thang=2027-01&nv=999999').status_code==404


def test_approved_slip_has_commission_detail_without_base(client,db,p,money,monkeypatch):
    summary(monkeypatch);_commission(db,p)
    db.add(AttendanceMonthLock(month=JAN,locked_by=p['director'].id,locked_at=svc._now()))
    db.add(CommissionMonth(month=JAN,locked_by=p['director'].id,locked_at=svc._now(),total=150000));db.commit()
    svc.approve(db,p['director'],JAN);rows=svc.approved(db,p['finance'],JAN)
    own=next(r for r in rows if r['user_id']==p['technician'].id);other=next(r for r in rows if r['user_id']==p['sales'].id)
    assert own['commission']==150000
    web_login(client,p['technician'])
    assert f'/phieu-luong/{own["id"]}/in' in client.get(f'/phieu-luong/{own["id"]}').text
    page=client.get(f'/phieu-luong/{own["id"]}/in');assert page.status_code==200
    assert 'BẢN NHÁP' not in page.text and 'thưởng phiếu khó' in page.text and '150.000' in page.text
    assert '987.654' not in page.text  # không in cơ sở tính hoa hồng
    assert 'bằng chữ' in page.text
    assert client.get(f'/phieu-luong/{other["id"]}/in').status_code==404
    web_login(client,p['finance'])
    chi=client.get('/luong/chi?thang=2027-01').text
    assert 'In tất cả (3 phiếu)' in chi and '/luong/chi/in?thang=2027-01&nv=' in chi
    all_=client.get('/luong/chi/in?thang=2027-01');assert all_.status_code==200 and all_.text.count('data-payslip=')==3


def test_print_routes_forbidden(client,db,p,money,monkeypatch):
    summary(monkeypatch);ready(db,p);svc.approve(db,p['director'],JAN)
    line=svc.approved(db,p['finance'],JAN)[0]
    for role in ('technician','sales','finance','admin'):
        web_login(client,p[role]);assert client.get('/luong/in?thang=2027-01').status_code==403,role
    for role in ('technician','sales','admin'):
        web_login(client,p[role]);assert client.get('/luong/chi/in?thang=2027-01').status_code==403,role
    web_login(client,p['admin']);assert client.get(f'/phieu-luong/{line["id"]}/in').status_code==403

