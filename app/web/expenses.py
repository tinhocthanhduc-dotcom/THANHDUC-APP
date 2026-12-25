"""Chi phí phát sinh (TUẤN 30/10/2026 mẫu DuHangChiPhi 2c; 16/11/2026 mọi đơn): kế toán duyệt từng khoản trong hạn mức,
gộp theo người nhận (người ứng hoặc đối tác) lập một phiếu chi.
25/12/2026 thiết kế lại (mẫu 2mJxGpdtCcBwzKPN5rNQDd): 4 ô số thay dải tab; Chờ trả tiền xem theo người (một khung trả);
Chờ duyệt lọc theo người + duyệt nhiều khoản một lần; Đã trả/Từ chối bảng gọn 25 dòng mỗi trang."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import service_expenses as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import Attachment, Fund, User
from . import checked_form, paging, render, web_user
from .lists import _today

router = APIRouter()
TABS = {'cho-duyet': ('CHO_DUYET', 'Chờ duyệt'), 'cho-hoan': ('DA_DUYET', 'Chờ trả tiền'), 'da-hoan': ('DA_HOAN', 'Đã trả tiền'), 'tu-choi': ('TU_CHOI', 'Từ chối')}
TONES = {'cho-duyet': 'cho', 'cho-hoan': '', 'da-hoan': 'xong', 'tu-choi': 'huy'}


def finance_user(user: User = Depends(web_user)):
    svc.check_finance(user)
    return user


def _key(row):
    k = svc._payee(row)
    return f'{k[0]}-{k[1]}'


def page(request, session, user, tab='cho-duyet', error=None, code='', status=200, form=None, who='', trang=None, so=None):
    tab = tab if tab in TABS else 'cho-duyet'
    rows = svc.listing(session, user, TABS[tab][0])
    groups, people, pager, selected = [], [], None, None
    if tab == 'cho-hoan':  # gộp theo người nhận (người ứng hoặc đối tác): một phiếu chi cho nhiều khoản
        index = {}
        for r in rows:
            key = _key(r['row'])
            if key not in index:
                index[key] = dict(key=key, technician_id=key, technician=r['payee'], partner=r['row'].payer == 'DOI_TAC', rows=[])
                groups.append(index[key])
            index[key]['rows'].append(r)
        for g in groups:
            g['total'] = sum(r['row'].amount for r in g['rows'])
        selected = index.get(who) or (groups[0] if groups else None)
        shown = selected['rows'] if selected else []
    elif tab == 'cho-duyet':
        seen = {}
        for r in rows:
            seen.setdefault(r['row'].technician_id, dict(id=str(r['row'].technician_id), name=r['technician'], n=0))['n'] += 1
        people = list(seen.values())
        who = who if who in {p['id'] for p in people} else ''
        shown = [r for r in rows if not who or str(r['row'].technician_id) == who]
    else:
        pager, shown = paging.slice_rows(rows, trang, so, dict(tab=tab))
    photos = {}
    if shown:
        for a in session.scalars(select(Attachment).where(Attachment.entity == 'service_expense', Attachment.entity_id.in_([str(r['row'].id) for r in shown]),
                                                          Attachment.hidden.is_(False)).order_by(Attachment.id)):
            photos.setdefault(int(a.entity_id), a.id)
    stats = svc.totals(session)
    tiles = [dict(label=label, n=stats.get(st, (0, 0))[0], sub=f"{stats.get(st, (0, 0))[1]:,} đ".replace(',', '.'), href='/chi-phi-tho?tab=' + k,
                  on=k == tab, tone=TONES[k]) for k, (st, label) in TABS.items()]
    funds = list(session.scalars(select(Fund).where(Fund.active.is_(True)).order_by(Fund.code)))
    return render(request, 'chi_phi_tho.jinja', tab=tab, tiles=tiles, rows=rows, shown=shown, groups=groups, selected=selected, people=people, who=who,
                  pager=pager, photos=photos, kinds=svc.KINDS, payers=svc.PAYERS, funds=funds, pay_day=_today().isoformat(),
                  total=sum(r['row'].amount for r in rows), error=error, error_code=code, status=status, d=form or {})


@router.get('/chi-phi-tho')
def expenses(request: Request, tab: str = 'cho-duyet', nguoi: str = '', trang: str = '', so: str = '', user: User = Depends(finance_user),
             session: Session = Depends(get_session)):
    return page(request, session, user, tab, who=nguoi, trang=trang, so=so)


@router.post('/chi-phi-tho/duyet-nhieu')
def decide_many(request: Request, form=Depends(checked_form), user: User = Depends(finance_user), session: Session = Depends(get_session)):
    """Duyệt nhiều khoản một lần: mỗi khoản kiểm hạn mức + phiên bản riêng như bấm Duyệt từng dòng."""
    ids = form.getlist('expense_ids')
    if not ids:
        return page(request, session, user, 'cho-duyet', 'Chọn các khoản cần duyệt.', 'BAD_LINES', 400, dict(form))
    failed = []
    for raw in ids:
        try:
            ident = int(raw)
            svc.decide(session, user, ident, int(form.get(f'v{ident}', 0) or 0), True)
        except (BusinessError, ValueError) as exc:
            session.rollback()
            failed.append(getattr(exc, 'message', 'Dữ liệu không hợp lệ.'))
    if failed:
        done = len(ids) - len(failed)
        return page(request, session, user, 'cho-duyet', f'Đã duyệt {done} khoản, {len(failed)} khoản chưa duyệt: {failed[0]}', 'PARTIAL', 409)
    return RedirectResponse('/chi-phi-tho?tab=cho-duyet', status_code=303)


@router.post('/chi-phi-tho/{ident}/{action}')
def decide(request: Request, ident: int, action: str, form=Depends(checked_form), user: User = Depends(finance_user), session: Session = Depends(get_session)):
    from .services import _version
    if action not in ('duyet', 'tu-choi'):
        raise BusinessError('NOT_FOUND', 'Không có thao tác này.', status=404)
    try:
        svc.decide(session, user, ident, _version(form), action == 'duyet', str(form.get('note', '')))
    except BusinessError as exc:
        return page(request, session, user, 'cho-duyet', exc.message, exc.code, exc.status, dict(form))
    return RedirectResponse('/chi-phi-tho?tab=cho-duyet', status_code=303)


@router.post('/chi-phi-tho/hoan-tien')
def pay(request: Request, form=Depends(checked_form), user: User = Depends(finance_user), session: Session = Depends(get_session)):
    try:
        doc = svc.pay(session, user, form.getlist('expense_ids'), str(form.get('fund_code', '')), str(form.get('pay_date', '')))
    except BusinessError as exc:
        return page(request, session, user, 'cho-hoan', exc.message, exc.code, exc.status, dict(form), who=str(form.get('nguoi', '')))
    return RedirectResponse(f'/thu-chi/{doc.id}', status_code=303)
