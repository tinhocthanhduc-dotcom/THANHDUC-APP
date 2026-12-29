"""B5: trang báo cáo và CSV, chỉ gọi các truy vấn đọc."""
import csv
import io
from calendar import monthrange
from datetime import date, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import sales_reports as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from ..security import can_see_cost, has_role
from ..text import fold
from . import paging, render, web_user
from .dispatch import _csv_text

router = APIRouter()


def report_user(user: User=Depends(web_user)):
    svc.check_reader(user)
    return user


def _period(request):
    today=svc._today()
    preset=request.query_params.get('period','')
    if preset=='today':
        return today,today
    if preset=='month':
        return svc.date_range()
    if preset=='last_month':
        end=today.replace(day=1)-timedelta(days=1)
        return end.replace(day=1),end
    try:
        start=date.fromisoformat(request.query_params['from']) if request.query_params.get('from') else None
        end=date.fromisoformat(request.query_params['to']) if request.query_params.get('to') else None
    except ValueError:
        raise BusinessError('BAD_DATE_RANGE','Khoảng ngày chưa hợp lệ, hãy nhập ngày theo lịch.')
    return svc.date_range(start,end)


def _links(start,end):
    return urlencode({'from':start.isoformat(),'to':end.isoformat()})


TABS = {'san-pham':'Theo sản phẩm','ngay':'Theo ngày','nhan-vien':'Nhân viên','khach-hang':'Khách hàng','nguon-khach':'Theo nguồn khách','tuoi-no':'Tuổi nợ','bao-gia':'Báo giá thành đơn'}
SORTS = {'lai':'Lãi nhiều nhất','dt':'Doanh thu','pt':'% thấp nhất'}


def _change(now,before):
    if now is None or before is None or not before:
        return None
    return round((now-before)*100/abs(before))


def _products(rows,view,sort,q,cost):
    if view=='nhom':
        rows=svc.by_product_group(rows)
    if q:
        key=fold(q)
        rows=[r for r in rows if key in fold(f"{r['code'] or ''} {r['name'] or ''} {r['group']}")]
    if sort=='dt' or not cost:
        rows=sorted(rows,key=lambda r:(-r['revenue'],r['name'] or ''))
    elif sort=='pt':
        rows=sorted(rows,key=lambda r:(r['rate'] if r['rate'] is not None else 1e9,r['name'] or ''))
    else:
        rows=sorted(rows,key=lambda r:(-r['profit'],r['name'] or ''))
    return rows


@router.get('/bao-cao/ban-hang')
def page(request: Request,user: User=Depends(report_user),session: Session=Depends(get_session)):
    today=svc._today()
    last=today.replace(day=1)-timedelta(days=1)
    q=request.query_params
    bucket=q.get('nhom','')
    tab=q.get('tab') or ('tuoi-no' if bucket else 'san-pham')
    if tab not in TABS:
        tab='san-pham'
    cost=can_see_cost(user)
    try:
        start,end=_period(request)
        detail=svc.aging_orders(session,user,bucket) if bucket else []
        totals=svc.totals(session,user,start,end)
        pstart,pend=svc.previous_range(start,end)
        before=svc.totals(session,user,pstart,pend)
        products=svc.by_product(session,user,start,end)
        summary=svc.product_summary(products)
        view='nhom' if q.get('xem')=='nhom' else 'ma'
        sort=q.get('sap') if q.get('sap') in SORTS else 'lai'
        search=q.get('q','').strip()
        listed=_products(products['rows'],view,sort,search,cost)
        base={'from':start.isoformat(),'to':end.isoformat()}
        keep={**base,'tab':'san-pham','xem':view if view!='ma' else '','sap':sort if sort!='lai' else '','q':search}
        pager,shown=paging.slice_rows(listed,q.get('trang'),q.get('so'),keep)
        link=paging.linker('/bao-cao/ban-hang',keep)
        aging=svc.aging(session,user)
        conversion=svc.quote_conversion(session,user,start,end)
        reject_reasons=svc.quote_reject_reasons(session,user,start,end) if tab=='bao-gia' else []
        daily=svc.daily(session,user,start,end) if tab=='ngay' else []
        employees=svc.by_employee(session,user,start,end) if tab=='nhan-vien' else []
        customers=svc.by_customer(session,user,start,end) if tab=='khach-hang' else []
        sources=svc.by_source(session,user,start,end) if tab=='nguon-khach' else []
        counts={'san-pham':len([r for r in products['rows'] if r['code']]),'tuoi-no':sum(r['orders'] for r in aging),
                'bao-gia':conversion['quotes']}
        tabs=[dict(label=label,href=f"/bao-cao/ban-hang?{urlencode({**base,'tab':key})}",on=key==tab,n=counts.get(key,'')) for key,label in TABS.items()]
        return render(request,'bao_cao_ban_hang.jinja',start=start.isoformat(),end=end.isoformat(),tab=tab,tabs=tabs,cost=cost,
            report_all=has_role(user,'finance'),daily=daily,totals=totals,before=before,previous=(pstart,pend),
            change=dict(revenue=_change(totals['subtotal'],before['subtotal']),profit=_change(totals.get('profit'),before.get('profit'))),
            employees=employees,customers=customers,sources=sources,products=shown,summary=summary,expenses=products['expenses'],
            view=view,sort=sort,sorts=SORTS,q=search,page=pager,link=link,listed=len(listed),
            aging=aging,conversion=conversion,reject_reasons=reject_reasons,
            detail=detail,bucket=bucket,buckets=svc.BUCKETS,query=_links(start,end),as_of=today.isoformat(),error=None,
            presets=[('Hôm nay','today',start==today and end==today),
                     ('Tháng này','month',start==today.replace(day=1) and end==today.replace(day=monthrange(today.year,today.month)[1])),
                     ('Tháng trước','last_month',start==last.replace(day=1) and end==last)])
    except BusinessError as exc:
        return render(request,'bao_cao_ban_hang.jinja',report_all=has_role(user,'finance'),start=q.get('from',''),end=q.get('to',''),
                      tab=tab,tabs=[],cost=cost,
                      presets=[('Hôm nay','today',False),('Tháng này','month',False),('Tháng trước','last_month',False)],
                      error=exc.message,error_code=exc.code,status=exc.status)


@router.get('/bao-cao/ban-hang/{table}.csv')
def download(request: Request,table: str,user: User=Depends(report_user),session: Session=Depends(get_session)):
    start,end=_period(request)
    output=io.StringIO()
    writer=csv.writer(output)
    if table=='ngay':
        writer.writerow(['Ngày','Số đơn','Trước VAT','VAT','Tổng'])
        rows=svc.daily(session,user,start,end)
        for r in rows:
            writer.writerow([r['day'].isoformat(),r['orders'],r['subtotal'],r['vat_total'],r['total']])
        r=svc.totals(session,user,start,end)
        writer.writerow(['Cộng',r['orders'],r['subtotal'],r['vat_total'],r['total']])
    elif table in ('nhan-vien','khach-hang'):
        writer.writerow(['Mã nhân viên' if table=='nhan-vien' else 'Mã khách','Nhân viên' if table=='nhan-vien' else 'Khách hàng',
                         'Số đơn','Trước VAT','VAT','Tổng'])
        rows=svc.by_employee(session,user,start,end) if table=='nhan-vien' else svc.by_customer(session,user,start,end)
        for r in rows:
            writer.writerow([_csv_text(r.get('user_id',r.get('customer_code'))),_csv_text(r['name']),r['orders'],r['subtotal'],r['vat_total'],r['total']])
    elif table=='tuoi-no':
        writer.writerow(['Nhóm tuổi nợ','Số đơn','Còn nợ','Chờ xác nhận'])
        for r in svc.aging(session,user):
            writer.writerow([r['label'],r['orders'],r['remaining'],r['pending']])
    elif table=='don-no':
        writer.writerow(['Số đơn','Khách hàng','Nhân viên','Ngày phát sinh nợ','Số ngày','Phải thu','Đã thu','Chờ xác nhận','Còn nợ'])
        for r in svc.aging_orders(session,user,request.query_params.get('nhom','')):
            writer.writerow([_csv_text(r['number']),_csv_text(r['customer_name']),_csv_text(r['employee_name']),
                r['confirmed_at'].astimezone(svc.TZ).date().isoformat(),r['days'],r['receivable'],r['paid'],r['pending'],r['remaining']])
    elif table=='san-pham':
        cost=can_see_cost(user)
        data=svc.by_product(session,user,start,end)
        summary=svc.product_summary(data)
        writer.writerow(['Mã hàng','Tên hàng','Nhóm hàng','SL bán','Doanh thu trước VAT']+(['Giá vốn','Lãi gộp','% bù đắp chi phí','Góp vào tổng lãi (%)'] if cost else []))
        for r in sorted(data['rows'],key=lambda r:-(r['profit'] if cost else r['revenue'])):
            extra=[r['cost'],r['profit'],'' if r['rate'] is None else f"{r['rate']:.1f}",'' if r.get('share') is None else f"{r['share']:.1f}"] if cost else []
            writer.writerow([_csv_text(r['code'] or ''),_csv_text(r['name'] or ''),_csv_text(r['group']),r['qty'] if r['code'] else '',r['revenue']]+extra)
        t=summary['total']
        if cost:
            writer.writerow(['','Chi phí phát sinh gắn đơn','','','',data['expenses'],-data['expenses'],'',''])
            writer.writerow(['Cộng','','',t['qty'],t['revenue'],t['cost'],t['profit'],'' if t['rate'] is None else f"{t['rate']:.1f}",'100.0' if t['profit'] else ''])
        else:
            writer.writerow(['Cộng','','',t['qty'],t['revenue']])
    elif table=='bao-gia':
        writer.writerow(['Số báo giá','Có đơn chưa hủy','Tỷ lệ (%)'])
        r=svc.quote_conversion(session,user,start,end)
        writer.writerow([r['quotes'],r['converted'],f"{r['rate']:.2f}"])
    else:
        raise BusinessError('NOT_FOUND','Không tìm thấy bảng báo cáo.',status=404)
    return Response(('\ufeff'+output.getvalue()).encode('utf-8'),media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition':f'attachment; filename="ban-hang-{table}-{start}-{end}.csv"','Cache-Control':'private, no-store'})
