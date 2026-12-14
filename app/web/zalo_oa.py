"""Zalo OA + tin ZNS (TUẤN 11/12/2026): trang kết nối (giám đốc) và đợt tin gửi khách (kinh doanh lập, giám đốc duyệt)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import zalo_oa as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, User, ZnsBatch
from . import checked_form, nav, render, web_user

router = APIRouter()
PATH = '/zalo-oa'
DOT = '/zalo-oa/dot'
STATES = {'CHUA_CAI': ('Chưa cài app Zalo', 'nhap'), 'CHUA_KET_NOI': ('Chưa kết nối', 'cho'),
          'DA_KET_NOI': ('Đã kết nối', 'xong'), 'MAT': ('Mất kết nối, bấm Kết nối lại', 'huy')}
TONES = {'CHO_DUYET': 'cho', 'DANG_GUI': 'cho', 'TAM_DUNG': 'huy', 'XONG': 'xong', 'DA_BO': 'nhap',
         'CHO': 'cho', 'BO': 'nhap', 'DANG': 'cho', 'DA_GUI': 'xong', 'LOI': 'huy'}


def _base(request: Request) -> str:
    from ..dispatch_alerts import base_url
    return base_url()


def _back(path: str, **params) -> RedirectResponse:
    query = '&'.join(f'{k}={quote(str(v))}' for k, v in params.items() if v not in (None, ''))
    return RedirectResponse(path + ('?' + query if query else ''), status_code=303)


@router.get(PATH)
def settings_page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    cfg = svc.config(session)
    session.commit()
    return render(request, 'zalo_oa.jinja', cfg=cfg, state=svc.state(cfg), states=STATES, kinds=svc.KINDS,
                  callback=svc.redirect_uri(_base(request)), params=svc.PARAMS, msg=request.query_params.get('ok', ''),
                  err=request.query_params.get('loi', ''))


@router.post(PATH)
def settings_save(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        svc.save_settings(session, user, app_id=str(form.get('app_id', '')), secret=str(form.get('secret', '')),
                          verify=str(form.get('verify', '')), template_hoi_tham=str(form.get('template_hoi_tham', '')),
                          template_nhac_muc=str(form.get('template_nhac_muc', '')), version=form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(PATH, loi=exc.message)
    return _back(PATH, ok='Đã lưu cài đặt Zalo OA.')


@router.post(PATH + '/ket-noi')
def connect(request: Request, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        url = svc.start_connect(session, user, _base(request))
    except BusinessError as exc:
        return _back(PATH, loi=exc.message)
    return RedirectResponse(url, status_code=303)


@router.get(svc.CALLBACK_PATH)
def callback(request: Request, code: str = '', state: str = '', oa_id: str = '', user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    if not code:
        return _back(PATH, loi='Zalo không trả mã kết nối (anh bấm Từ chối hoặc Zalo lỗi). Thử Kết nối lại.')
    try:
        svc.finish_connect(session, user, _base(request), code, state, oa_id)
    except BusinessError as exc:
        return _back(PATH, loi=exc.message)
    return _back(PATH, ok='Đã kết nối Zalo OA.')


@router.post(PATH + '/kiem-mau')
def check_templates(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    cfg = svc.config(session)
    notes = []
    try:
        for kind, label in svc.KINDS.items():
            tid = getattr(cfg, svc.TEMPLATE_FIELD[kind])
            if not tid:
                notes.append(f'{label}: chưa có Template ID.')
                continue
            info = svc.template_info(session, tid)
            if not info['ok']:
                notes.append(f'{label}: Zalo báo {info["message"]}.')
                continue
            missing = [p for p in svc.PARAMS[kind] if p not in info['params']]
            extra = [p for p in info['params'] if p not in svc.PARAMS[kind]]
            line = f'{label}: {info["name"] or tid}, trạng thái {info["status"] or "?"}.'
            if missing or extra:
                line += f' Lệch tham số (thiếu: {", ".join(missing) or "không"}; thừa: {", ".join(extra) or "không"}). Báo em sửa trước khi gửi.'
            else:
                line += ' Tham số khớp.'
            notes.append(line)
    except BusinessError as exc:
        return _back(PATH, loi=exc.message)
    return _back(PATH, ok=' '.join(notes))


@router.post(PATH + '/gui-thu')
def send_test(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        svc.send_test(session, user, str(form.get('kind', '')), str(form.get('phone', '')))
    except BusinessError as exc:
        return _back(PATH, loi=exc.message)
    return _back(PATH, ok='Zalo đã nhận tin gửi thử. Anh mở Zalo trên điện thoại xem tin.')


# ---------- đợt tin ----------

@router.get(DOT)
def batches(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    rows = list(session.scalars(select(ZnsBatch).order_by(ZnsBatch.id.desc()).limit(30)))
    cfg = svc.config(session)
    session.commit()
    users = dict(session.execute(select(User.id, User.full_name)).all())
    return render(request, 'zns_dot.jinja', rows=rows, kinds=svc.KINDS, statuses=svc.BATCH_STATUS, tones=TONES, users=users,
                  counts=svc.counts, state=svc.state(cfg), states=STATES, director='director' in user.roles and user.active,
                  ready={k: bool(getattr(cfg, svc.TEMPLATE_FIELD[k])) for k in svc.KINDS},
                  one_owned={k: svc.one_owned(k) for k in svc.KINDS}, err=request.query_params.get('loi', ''))


@router.post(DOT + '/moi')
def batch_new(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    try:
        batch = svc.create_batch(session, user, str(form.get('kind', '')))
    except BusinessError as exc:
        session.rollback()
        return _back(DOT, loi=exc.message)
    return _back(f'{DOT}/{batch.id}')


@router.get(DOT + '/{batch_id}')
def batch_page(request: Request, batch_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    batch = session.get(ZnsBatch, batch_id)
    if batch is None:
        raise BusinessError('NOT_FOUND', 'Không có đợt tin này.', status=404)
    names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_([m.customer_code for m in batch.messages] or ['']))).all())
    users = dict(session.execute(select(User.id, User.full_name)).all())
    return render(request, 'zns_dot_chi_tiet.jinja', batch=batch, kinds=svc.KINDS, statuses=svc.BATCH_STATUS, mstatuses=svc.MESSAGE_STATUS,
                  tones=TONES, names=names, users=users, n=svc.counts(batch), preview=svc.preview,
                  director='director' in user.roles and user.active, hours=svc.SEND_HOURS,
                  one_stop=batch.status == 'TAM_DUNG' and svc.one_owned(batch.kind),
                  msg=request.query_params.get('ok', ''), err=request.query_params.get('loi', ''))


@router.post(DOT + '/{batch_id}/duyet')
def batch_approve(batch_id: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    try:
        batch = svc.approve(session, user, batch_id, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(f'{DOT}/{batch_id}', loi=exc.message)
    svc.start_send(batch.id)
    return _back(f'{DOT}/{batch_id}', ok='Đã duyệt. App đang gửi từng tin, tải lại trang để xem kết quả.')


@router.post(DOT + '/{batch_id}/bo')
def batch_drop(batch_id: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    try:
        svc.drop_batch(session, user, batch_id, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(f'{DOT}/{batch_id}', loi=exc.message)
    return _back(DOT)


@router.post(DOT + '/{batch_id}/tin/{message_id}')
def message_action(batch_id: int, message_id: int, form=Depends(checked_form), user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    action = str(form.get('action', ''))
    try:
        if action == 'chan':
            svc.block(session, user, message_id, str(form.get('note', '')))
        else:
            svc.toggle(session, user, message_id, action == 'gui')
    except BusinessError as exc:
        session.rollback()
        return _back(f'{DOT}/{batch_id}', loi=exc.message)
    return RedirectResponse(f'{DOT}/{batch_id}#tin-{message_id}', status_code=303)
