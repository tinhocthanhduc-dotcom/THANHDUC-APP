"""Tài chính › Cần xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026). Kế toán và giám đốc xem, đánh dấu Đã xuất / Không xuất.
Giám đốc chọn nhóm Zalo công việc nhận tin. Không đụng tiền, công nợ, kho."""
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .. import invoice_requests as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from ..security import has_role
from . import checked_form, paging, render, web_user
from .lists import _today

router = APIRouter()
TABS = {'cho-xuat': 'CHO_XUAT', 'da-xuat': 'DA_XUAT', 'khong-xuat': 'KHONG_XUAT', 'tat-ca': None}
TAB_LABELS = {'cho-xuat': 'Chờ xuất', 'da-xuat': 'Đã xuất', 'khong-xuat': 'Không xuất', 'tat-ca': 'Tất cả'}


def finance_user(user: User = Depends(web_user)):
    svc.check_finance(user)
    return user


def page(request, session, user, tab='cho-xuat', trang=None, so=None, error=None, code='', status=200, form=None, saved=''):
    tab = tab if tab in TABS else 'cho-xuat'
    counts = svc.counts(session)
    total = sum(counts.values()) if TABS[tab] is None else counts.get(TABS[tab], 0)
    p = paging.build(trang, so, total, {'tab': tab})
    rows, _, money = svc.listing(session, TABS[tab], p['offset'], p['size'])
    late = svc.service_sla_now() - timedelta(days=svc.LATE_DAYS)
    for r in rows:
        r['late'] = r['row'].status == 'CHO_XUAT' and r['row'].requested_at < late
    today = _today()
    pending_money = money if tab == 'cho-xuat' else svc.listing(session, 'CHO_XUAT', 0, 1)[2]
    tiles = [dict(label='Chờ xuất', n=counts.get('CHO_XUAT', 0), sub=f"{pending_money:,} đ".replace(',', '.'), href='/hoa-don-can-xuat', on=tab == 'cho-xuat'),
             dict(label='Đã xuất tháng này', n=svc.done_this_month(session, today), href='/hoa-don-can-xuat?tab=da-xuat', on=tab == 'da-xuat'),
             dict(label='Không xuất', n=counts.get('KHONG_XUAT', 0), href='/hoa-don-can-xuat?tab=khong-xuat', on=tab == 'khong-xuat')]
    tabs = [dict(label=TAB_LABELS[k], n=(sum(counts.values()) if v is None else counts.get(v, 0)), href='/hoa-don-can-xuat' + ('' if k == 'cho-xuat' else '?tab=' + k), on=k == tab)
            for k, v in TABS.items()]
    director = has_role(user, 'director')
    return render(request, 'hoa_don_can_xuat.jinja', tab=tab, tabs=tabs, tiles=tiles, rows=rows, p=p, money=money, today=today.isoformat(),
                  groups=svc.groups(session) if director else [], director=director, error=error, error_code=code, status=status,
                  d=form or {}, saved=saved)


@router.get('/hoa-don-can-xuat')
def listing(request: Request, tab: str = 'cho-xuat', trang: str | None = None, so: str | None = None, luu: str = '',
            user: User = Depends(finance_user), session: Session = Depends(get_session)):
    return page(request, session, user, tab, trang, so, saved=luu)


@router.post('/hoa-don-can-xuat/{ident}/{action}')
def decide(request: Request, ident: int, action: str, form=Depends(checked_form), user: User = Depends(finance_user),
           session: Session = Depends(get_session)):
    if action not in ('da-xuat', 'khong-xuat'):
        raise BusinessError('NOT_FOUND', 'Không có thao tác này.', status=404)
    try:
        if action == 'da-xuat':
            svc.mark_done(session, user, ident, form.get('version'), str(form.get('invoice_number', '')), str(form.get('invoice_date', '')))
        else:
            svc.mark_skip(session, user, ident, form.get('version'), str(form.get('reason', '')))
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return page(request, session, user, 'cho-xuat', error=exc.message, code=exc.code, status=exc.status, form={**dict(form), 'ident': str(ident), 'action': action})
    return RedirectResponse(f'/hoa-don-can-xuat?luu={action}', status_code=303)


@router.post('/hoa-don-can-xuat/nhom-zalo')
def save_groups(request: Request, form=Depends(checked_form), user: User = Depends(finance_user), session: Session = Depends(get_session)):
    svc.set_groups(session, user, form.getlist('chat_ids'))
    return RedirectResponse('/hoa-don-can-xuat?luu=nhom', status_code=303)
