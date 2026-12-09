"""B7 Dọn khách (TUẤN duyệt mẫu 09/12/2026): tab "Có thể trùng" + "Thiếu thông tin", xác nhận gộp. Luật ở app/customer_cleanup.py."""
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from .. import customer_cleanup as cleanup
from .. import customers as customer_svc
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from ..routers.customers import WRITERS as CUSTOMER_WRITERS
from ..schemas import CustomerPatch
from ..security import has_role
from . import checked_form, paging, render, web_user

router = APIRouter()
TABS = (('trung', 'Có thể trùng'), ('thieu', 'Thiếu thông tin'))
BASE = '/khach-hang/don-dep'


def _guard(user: User):
    if not cleanup.can_view(user):
        raise BusinessError('FORBIDDEN', 'Tài khoản không có quyền dọn khách.', status=403)


def _back(tab: str, **extra) -> str:
    query = {'tab': tab if tab in dict(TABS) else 'trung', **{k: v for k, v in extra.items() if v}}
    return f'{BASE}?{urlencode(query)}'


@router.get(BASE)
def listing(request: Request, tab: str = 'trung', trang: str = '', so: str = '', user: User = Depends(web_user),
            session: Session = Depends(get_session)):
    _guard(user)
    tab = tab if tab in dict(TABS) else 'trung'
    groups = cleanup.duplicate_groups(session)
    lack = cleanup.missing_info(session)
    active = cleanup.active_count(session)
    rows = groups if tab == 'trung' else lack
    query = dict(tab=tab)
    page, shown = paging.slice_rows(rows, trang, so, query)
    link = paging.linker(BASE, query)
    by_kind = {k: sum(1 for r in lack if k in r['lack']) for k in ('MST', 'SĐT', 'Địa chỉ')}
    busy = sum(1 for g in groups if g['active'])
    tiles = [dict(label=f'Đang giao dịch {cleanup.ACTIVE_DAYS} ngày', n=active, sub=f'đủ thông tin {max(active - len(lack), 0)}', href=None, on=False),
             dict(label='Còn thiếu thông tin', n=len(lack), sub=' · '.join(f'{k} {n}' for k, n in by_kind.items()), href=link(tab='thieu'),
                  on=tab == 'thieu', tone='huy' if lack else 'xong'),
             dict(label='Nhóm có thể trùng', n=len(groups), sub=f'{busy} nhóm có giao dịch', href=link(tab='trung'), on=tab == 'trung',
                  tone='cho' if groups else 'xong'),
             dict(label='Đã gộp 7 ngày', n=cleanup.merged_since(session), sub='theo nhật ký', href='/khach-hang?trang_thai=DA_GOP', on=False, tone='xong')]
    tabs = [dict(label=label, n=len(groups) if key == 'trung' else len(lack), href=link(tab=key), on=tab == key) for key, label in TABS]
    return render(request, 'khach_don_dep.jinja', rows=shown, page=page, tiles=tiles, tabs=tabs, tab=tab,
                  can_merge=cleanup.can_merge(user), can_fill=has_role(user, *CUSTOMER_WRITERS), days=cleanup.ACTIVE_DAYS,
                  saved=request.query_params.get('da_luu', ''), merged=request.query_params.get('da_gop', ''),
                  error=request.query_params.get('loi', ''))


@router.get(BASE + '/gop')
def confirm(request: Request, giu: str = '', bo: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    _guard(user)
    if not cleanup.can_merge(user):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được gộp khách.', status=403)
    info = cleanup.preview(session, bo[:32], giu[:32])
    counts = [(cleanup.LABELS.get(k, k), n) for k, n in sorted(info['counts'].items(), key=lambda x: -x[1])]
    return render(request, 'khach_don_dep_gop.jinja', info=info, counts=counts, source=info['source'], target=info['target'])


@router.post(BASE + '/gop')
def do_merge(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    _guard(user)
    source, target = str(form.get('source', ''))[:32], str(form.get('target', ''))[:32]
    try:
        kept = cleanup.merge(session, user, source, target, int(form.get('source_version') or 0), int(form.get('target_version') or 0))
    except BusinessError as exc:
        session.rollback()
        return RedirectResponse(_back('trung', loi=exc.message), status_code=303)
    return RedirectResponse(_back('trung', da_gop=f'{source} → {kept.code}'), status_code=303)


@router.post(BASE + '/khong-trung')
def not_duplicate(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    codes = [str(c)[:32] for c in form.getlist('codes')][:20]
    try:
        cleanup.dismiss(session, user, codes)
    except BusinessError as exc:
        session.rollback()
        return RedirectResponse(_back('trung', loi=exc.message), status_code=303)
    return RedirectResponse(_back('trung', da_luu='Đã xếp nhóm ' + ', '.join(sorted(codes)) + ' là không trùng'), status_code=303)


@router.post(BASE + '/bo-sung/{code}')
def fill(request: Request, code: str, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    _guard(user)
    if not has_role(user, *CUSTOMER_WRITERS):
        raise BusinessError('FORBIDDEN', 'Tài khoản không có quyền sửa khách.', status=403)
    c = customer_svc.load(session, code, resolve_merged=False)
    data = {'version': int(form.get('version') or 0)}
    tax, phone, address = (str(form.get(k, '')).strip() for k in ('tax_code', 'phone', 'address'))
    if tax:
        data['tax_code'] = tax
    if phone:
        data['phones'] = [p.phone for p in c.phones if not p.is_contact] + [phone]
    if address:
        data['address'] = address
    if len(data) == 1:
        return RedirectResponse(_back('thieu', loi='Chưa nhập gì để lưu.'), status_code=303)
    try:
        customer_svc.update(session, user, c.code, CustomerPatch(**data, reason='Dọn khách: bổ sung thông tin'))
    except ValidationError:
        return RedirectResponse(_back('thieu', loi=f'Thông tin khách {c.code} chưa đúng mẫu.'), status_code=303)
    except BusinessError as exc:
        session.rollback()
        return RedirectResponse(_back('thieu', loi=f'{c.code}: {exc.message}'), status_code=303)
    return RedirectResponse(_back('thieu', da_luu=f'Đã lưu {c.code} · {c.name}') + f'#k-{quote(c.code)}', status_code=303)
