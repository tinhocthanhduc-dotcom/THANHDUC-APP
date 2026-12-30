"""Trang Khách web (TUẤN 30/12/2026): yêu cầu báo giá, đơn đặt trên website app tự đọc; giám đốc nối website ở cuối trang."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import khach_web as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, User, WebRequest
from . import checked_form, nav, paging, render, web_user

router = APIRouter()
PATH = '/khach-web'


def _back(**params) -> RedirectResponse:
    return RedirectResponse(PATH + '?' + '&'.join(f'{k}={quote(str(v))}' for k, v in params.items()), status_code=303)


@router.get(PATH)
def page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    qp = request.query_params
    tt = 'xong' if qp.get('tt') == 'xong' else ''
    cfg = svc.config(session)
    session.commit()
    counts = {k: session.scalar(select(func.count()).select_from(svc.listing(session, user, k).subquery())) or 0 for k in ('', 'xong')}
    pg = paging.build(qp.get('trang'), qp.get('so'), counts[tt], dict(tt=tt))
    order = (WebRequest.done_at.desc(), WebRequest.id.desc()) if tt else (WebRequest.due_at, WebRequest.id)
    rows = list(session.scalars(svc.listing(session, user, tt).order_by(*order).offset(pg['offset']).limit(pg['size'])))
    names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_([r.customer_code for r in rows if r.customer_code]))).all())
    people = dict(session.execute(select(User.id, User.full_name)).all())
    return render(request, 'khach_web.jinja', cfg=cfg, rows=rows, names=names, people=people, page=pg, tt=tt, now=svc._now(), need=svc.need,
                  kinds=svc.KINDS, results=svc.RESULTS, errors=svc.ERRORS, see_all=svc.can_all(user), director=svc.can_all(user),
                  ltabs=[dict(label=label, n=counts[k], href=PATH + (f'?tt={k}' if k else ''), on=tt == k)
                         for k, label in (('', 'Chờ trả lời'), ('xong', 'Đã xử lý'))],
                  msg=qp.get('ok', ''), err=qp.get('loi', ''))


@router.post(PATH + '/cai-dat')
def settings(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        cfg = svc.save_settings(session, user, feed_url=str(form.get('feed_url', '')), key=str(form.get('key', '')),
                                enabled=str(form.get('enabled', '')) == '1', version=form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(loi=exc.message)
    return _back(ok='Đã lưu. Sau 1–2 phút trạng thái hiện "Đọc tốt" là xong.' if cfg.enabled else 'Đã lưu, app đang không đọc web.')


@router.post(PATH + '/{request_id}/xong')
def finish(request_id: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    result = str(form.get('result', ''))
    try:
        svc.finish(session, user, request_id, result, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(loi=exc.message)
    return _back(ok='Đã bỏ yêu cầu này.' if result == 'BO' else 'Đã đánh dấu đã trả lời.')
