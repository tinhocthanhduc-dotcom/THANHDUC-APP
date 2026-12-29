"""Trang Việc ONE giao (TUẤN 29/12/2026): việc nhận từ ONE, công tắc nhận, trần riêng và so với tin app tự gửi. Chỉ giám đốc."""
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import kpi, one_outbox
from .. import viec_one_giao as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, OneOutbox, User
from . import checked_form, nav, paging, render, web_user

router = APIRouter()
PATH = '/viec-one-giao'


def _back(**params) -> RedirectResponse:
    return RedirectResponse(PATH + '?' + '&'.join(f'{k}={quote(str(v))}' for k, v in params.items()), status_code=303)


@router.get(PATH)
def lane_page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    qp = request.query_params
    tt = qp.get('tt', '') if qp.get('tt', '') in svc.FILTERS else ''
    cfg = svc.config(session)
    session.commit()
    counts = svc.counts(session)
    stmt = svc.listing(session, tt)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = paging.build(qp.get('trang'), qp.get('so'), total, dict(tt=tt))
    rows = list(session.scalars(stmt.order_by(OneOutbox.created_at.desc(), OneOutbox.one_id).offset(page['offset']).limit(page['size'])))
    names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_([r.customer_code for r in rows]))).all())
    month = datetime.now(svc.TZ).date().replace(day=1)
    return render(request, 'viec_one_giao.jinja', cfg=cfg, takes=svc.TAKES, on=svc.takes, rows=rows, names=names, page=page, shown=svc.shown,
                  group=svc.group, today=svc.sent_today(session), compare=svc.compare(session), connected=one_outbox.configured(),
                  targets=len(kpi.one_suggested(session, month)), days=svc.COMPARE_DAYS, order_days=svc.ORDER_DAYS, reply_days=svc.REPLY_DAYS,
                  ltabs=[dict(label=label, n=counts[k], href=PATH + (f'?tt={k}' if k else ''), on=tt == k) for k, label in svc.FILTER_LABELS.items()],
                  msg=qp.get('ok', ''), err=qp.get('loi', ''))


@router.post(PATH + '/cong-tac')
def lane_switch(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    key, on = str(form.get('kind', '')), str(form.get('on', '')) == '1'
    try:
        svc.set_take(session, user, key, on, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(loi=exc.message)
    return _back(ok=f'Đã {"nhận" if on else "ngừng nhận"} "{svc.TAKES[key][0]}" từ ONE.')


@router.post(PATH + '/gioi-han')
def lane_cap(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        svc.set_cap(session, user, form.get('daily_max'), form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(loi=exc.message)
    return _back(ok='Đã lưu.')
