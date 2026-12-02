"""NS5: director drafting, finance payment, private slips and advance workflow."""
import csv
import io
from datetime import date

from fastapi import APIRouter,Depends,Request
from fastapi.responses import RedirectResponse,Response
from sqlalchemy import select,func
from sqlalchemy.orm import Session

from .. import payroll as svc,attendance,employees,cash_docs
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import User,Fund,PayrollMonth,AttendanceMonthLock,CommissionMonth,Employee
from ..security import has_role
from . import web_user,checked_form,render
from .money_input import parse_money
from .dispatch import _csv_text

router=APIRouter()


def director_user(user:User=Depends(web_user)):svc.director(user);return user

def reader_user(user:User=Depends(web_user)):svc.reader(user);return user


def _month(request,session=None,latest=False):
    raw=request.query_params.get('thang')
    if raw:
        try:return date.fromisoformat(raw+'-01')
        except ValueError:raise BusinessError('BAD_MONTH','Tháng không hợp lệ.')
    if latest:
        last=session.scalar(select(func.max(PayrollMonth.month)))
        if last:return last
    return svc._now().astimezone(svc.TZ).date().replace(day=1)


def _funds(session):return list(session.scalars(select(Fund).where(Fund.active.is_(True)).order_by(Fund.code)))


def _render(request,template,**ctx):
    response=render(request,template,labels=svc.LABELS,statuses=svc.STATUSES,tz=svc.TZ,**ctx)
    response.headers['Cache-Control']='private, no-store';return response


def _board(request,session,user,error=None,data=None):
    month=_month(request);rows=svc.draft(session,user,month)
    from .. import nhan_su_ai
    check=None if session.get(PayrollMonth,month) else nhan_su_ai.payroll_check(session,month)
    return _render(request,'luong.jinja',month=month,rows=rows,ai_check=check,total=sum(r['net'] for r in rows),
        approved=session.get(PayrollMonth,month),attendance_locked=attendance.is_locked(session.get(AttendanceMonthLock,month)),
        commission_required=month>=attendance.month_day(get_settings().commission_start),commission_locked=session.get(CommissionMonth,month),
        d=data or {},error=error.message if error else None,error_code=error.code if error else '',status=error.status if error else 200)


@router.get('/luong')
def board(request:Request,user:User=Depends(director_user),session:Session=Depends(get_session)):return _board(request,session,user)


@router.post('/luong/luu')
def save(request:Request,form=Depends(checked_form),user:User=Depends(director_user),session:Session=Depends(get_session)):
    month=_month(request)
    try:
        rows=[]
        for ident in form.getlist('employee_id'):
            values={k:parse_money(form.get(k+':'+ident),'Mục nhập') for k in svc.FIELDS}
            rows.append(dict(employee_id=ident,version=form.get('version:'+ident),note=form.get('note:'+ident,''),**values))
        svc.save_inputs(session,user,month,rows)
    except BusinessError as exc:return _board(request,session,user,exc,form)
    return RedirectResponse('/luong?thang='+month.strftime('%Y-%m'),status_code=303)


@router.post('/luong/duyet')
def approve(request:Request,form=Depends(checked_form),user:User=Depends(director_user),session:Session=Depends(get_session)):
    try:svc.approve(session,user,_month(request))
    except BusinessError as exc:return _board(request,session,user,exc,form)
    return RedirectResponse('/luong?thang='+_month(request).strftime('%Y-%m'),status_code=303)


def _csv(rows,month):
    output=io.StringIO();writer=csv.writer(output);keys=tuple(svc.LABELS)
    writer.writerow(['Tháng','Mã NV','Nhân viên',*[svc.LABELS[k] for k in keys],'Ghi chú','Phiếu chi'])
    for r in rows:writer.writerow([r['month'].strftime('%Y-%m'),_csv_text(r['code']),_csv_text(r['full_name']),*[r[k] for k in keys],_csv_text(r['note']),r.get('cash_number') or ''])
    writer.writerow(['TỔNG','','',*['' if k!='net' else sum(r['net'] for r in rows) for k in keys]])
    return Response(('\ufeff'+output.getvalue()).encode(),media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition':f'attachment; filename="luong-{month:%Y-%m}.csv"','Cache-Control':'private, no-store'})


@router.get('/luong.csv')
def download(request:Request,user:User=Depends(director_user),session:Session=Depends(get_session)):
    month=_month(request);return _csv(svc.draft(session,user,month),month)


def _payments(request,session,user,error=None,data=None):
    month=_month(request,session,True);rows=svc.approved(session,user,month)
    return _render(request,'luong_chi.jinja',month=month,rows=rows,total=sum(r['net'] for r in rows),
        months=list(session.scalars(select(PayrollMonth.month).order_by(PayrollMonth.month.desc()))),funds=_funds(session),
        d=data or {},pay_day=cash_docs.today(),error=error.message if error else None,error_code=error.code if error else '',status=error.status if error else 200)


@router.get('/luong/chi')
def payments(request:Request,user:User=Depends(reader_user),session:Session=Depends(get_session)):return _payments(request,session,user)


@router.get('/luong/chi.csv')
def payment_csv(request:Request,user:User=Depends(reader_user),session:Session=Depends(get_session)):
    month=_month(request,session,True);return _csv(svc.approved(session,user,month),month)


@router.post('/luong/chi')
def pay(request:Request,form=Depends(checked_form),user:User=Depends(reader_user),session:Session=Depends(get_session)):
    try:svc.pay(session,user,form.getlist('line_ids'),str(form.get('fund_code','')),str(form.get('pay_date','')))
    except BusinessError as exc:return _payments(request,session,user,exc,form)
    return RedirectResponse('/luong/chi?thang='+_month(request,session,True).strftime('%Y-%m'),status_code=303)


@router.get('/phieu-luong')
def mine(request:Request,user:User=Depends(web_user),session:Session=Depends(get_session)):
    return _render(request,'phieu_luong.jinja',rows=svc.my_payslips(session,user))


@router.get('/phieu-luong/{ident}')
def slip(request:Request,ident:int,user:User=Depends(web_user),session:Session=Depends(get_session)):
    row=svc.payslip(session,user,ident)
    from ..models import SalaryAdvance
    advances=list(session.scalars(select(SalaryAdvance).where(SalaryAdvance.payroll_line_id==ident).order_by(SalaryAdvance.id)))
    return _render(request,'phieu_luong_chi_tiet.jinja',r=row,advances=advances)


SOURCES={'DON_BAN':'Đơn bán','PHIEU_DV':'Phiếu dịch vụ','PHIEU_SX':'Sản xuất','GIAO_DON':'Giao đơn bán',
         'NHAN_MAY':'Chuyến nhận máy','TRA_MAY':'Chuyến trả máy','DIEU_CHINH':'Điều chỉnh'}


def _slips(request,session,rows,month,approved,back):
    """Phiếu lương A4 (duyệt 02/12/2026): mỗi người một tờ, kèm chi tiết hoa hồng đã khóa.
    Chỉ in cột công khai của hoa hồng (không cơ sở lãi gộp, %), vì phiếu đưa tận tay nhân viên."""
    from ..commissions import _stored as commission_lines
    from ..models import SalaryAdvance,CommissionMonth
    from ..money_words import money_words
    raw=request.query_params.get('nv')
    if raw:
        rows=[r for r in rows if str(r['employee_id'])==raw]
        if not rows:raise BusinessError('NOT_FOUND','Không tìm thấy phiếu lương.',status=404)
    uids=[r['user_id'] for r in rows];by_user={}
    # Lương chỉ cộng hoa hồng tháng đã khóa (commissions.month_total), nên chi tiết cũng chỉ lấy tháng đã khóa.
    if uids and session.get(CommissionMonth,month):
        for c in commission_lines(session,month,uids):
            if c['amount']:by_user.setdefault(c['user_id'],[]).append(c)
    positions=dict(session.execute(select(Employee.id,Employee.position).where(Employee.id.in_([r['employee_id'] for r in rows]))).all()) if rows else {}
    line_ids=[r['id'] for r in rows if r.get('id')];advances={}
    if line_ids:
        for a in session.scalars(select(SalaryAdvance).where(SalaryAdvance.payroll_line_id.in_(line_ids)).order_by(SalaryAdvance.id)):
            advances.setdefault(a.payroll_line_id,[]).append(a)
    slips=[dict(r=r,position=positions.get(r['employee_id'],''),commissions=by_user.get(r['user_id'],[]),
                advances=advances.get(r.get('id'),[]),words=money_words(int(r['net'])) if r['net']>=0 else '') for r in rows]
    from calendar import monthrange
    last=month.replace(day=monthrange(month.year,month.month)[1])
    response=render(request,'luong_in.jinja',slips=slips,month=month,last=last,approved=approved,sources=SOURCES,
        company=get_settings(),back=back,tz=svc.TZ)
    response.headers['Cache-Control']='private, no-store';return response


@router.get('/luong/in')
def print_board(request:Request,user:User=Depends(director_user),session:Session=Depends(get_session)):
    month=_month(request);rows=svc.draft(session,user,month)
    return _slips(request,session,rows,month,session.get(PayrollMonth,month) is not None,'/luong?thang='+month.strftime('%Y-%m'))


@router.get('/luong/chi/in')
def print_payments(request:Request,user:User=Depends(reader_user),session:Session=Depends(get_session)):
    month=_month(request,session,True);rows=svc.approved(session,user,month)
    return _slips(request,session,rows,month,True,'/luong/chi?thang='+month.strftime('%Y-%m'))


@router.get('/phieu-luong/{ident}/in')
def print_slip(request:Request,ident:int,user:User=Depends(web_user),session:Session=Depends(get_session)):
    row=svc.payslip(session,user,ident)
    return _slips(request,session,[row],row['month'],True,'/phieu-luong/'+str(ident))


def _advances(request,session,user,error=None,data=None):
    from . import paging
    # Phiếu còn chờ duyệt/chờ chi lên đầu để luôn ở trang 1; ô đếm tính trên mọi phiếu.
    every=sorted(svc.advances(session,user),key=lambda r:r['item'].status not in ('CHO_DUYET','DA_DUYET'))
    page,rows=paging.slice_rows(every,request.query_params.get('trang'),request.query_params.get('so'),{})
    employee=session.scalar(select(Employee).where(Employee.user_id==user.id))
    today=svc._now().astimezone(svc.TZ).date()
    eligible=bool(employee and employee.start_date<=today and (not employee.end_date or employee.end_date>=today) and employees.salary_on(session,employee.id,today))
    return _render(request,'tam_ung.jinja',rows=rows,every=every,page=page,can_request=eligible,is_director=has_role(user,'director'),is_finance=has_role(user,'finance'),
        max_pct=get_settings().advance_max_pct,funds=_funds(session) if has_role(user,'finance') else [],pay_day=cash_docs.today(),
        d=data or {},error=error.message if error else None,error_code=error.code if error else '',status=error.status if error else 200)


@router.get('/tam-ung')
def advances(request:Request,user:User=Depends(web_user),session:Session=Depends(get_session)):return _advances(request,session,user)


@router.post('/tam-ung')
def request_advance(request:Request,form=Depends(checked_form),user:User=Depends(web_user),session:Session=Depends(get_session)):
    try:svc.request_advance(session,user,parse_money(form.get('amount'),'Tạm ứng',False),str(form.get('reason','')))
    except BusinessError as exc:return _advances(request,session,user,exc,form)
    return RedirectResponse('/tam-ung',status_code=303)


@router.post('/tam-ung/{ident}/{action}')
def advance_action(request:Request,ident:int,action:str,form=Depends(checked_form),user:User=Depends(web_user),session:Session=Depends(get_session)):
    try:
        if action=='huy':svc.cancel_advance(session,user,ident,form.get('version'))
        elif action in ('duyet','tu-choi'):svc.decide_advance(session,user,ident,form.get('version'),action=='duyet',str(form.get('note','')))
        elif action=='chi':svc.pay_advance(session,user,ident,str(form.get('fund_code','')),str(form.get('pay_date','')),form.get('version'))
        else:raise BusinessError('NOT_FOUND',status=404)
    except BusinessError as exc:return _advances(request,session,user,exc,form)
    return RedirectResponse('/tam-ung#tu-'+str(ident),status_code=303)
