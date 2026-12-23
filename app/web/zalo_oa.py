"""Zalo OA + tin ZNS (TUẤN 11/12/2026): trang kết nối (giám đốc) và đợt tin gửi khách (kinh doanh lập, giám đốc duyệt)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import zalo_oa as svc
from .. import zns_tu_gui as auto
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, SalesOrder, ServiceTicket, User, ZnsBatch, ZnsMessage
from . import checked_form, nav, paging, render, web_user

router = APIRouter()
PATH = '/zalo-oa'
DOT = '/zalo-oa/dot'
AUTO = '/zalo-oa/tu-gui'
LOG = '/zalo-oa/nhat-ky'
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
    return render(request, 'zalo_oa.jinja', cfg=cfg, state=svc.state(cfg), states=STATES, kinds=svc.KINDS, tabs=_tabs(session, PATH),
                  auto_params=auto.PARAMS, auto_kinds=auto.KINDS,
                  callback=svc.redirect_uri(_base(request)), params=svc.PARAMS, msg=request.query_params.get('ok', ''),
                  err=request.query_params.get('loi', ''))


@router.post(PATH)
def settings_save(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        svc.save_settings(session, user, app_id=str(form.get('app_id', '')), secret=str(form.get('secret', '')),
                          verify=str(form.get('verify', '')), template_hoi_tham=str(form.get('template_hoi_tham', '')),
                          template_nhac_muc=str(form.get('template_nhac_muc', '')), version=form.get('version'),
                          template_don_hang=form.get('template_don_hang'), template_sua_xong=form.get('template_sua_xong'))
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
        checks = [(k, label, svc.TEMPLATE_FIELD[k], svc.PARAMS[k]) for k, label in svc.KINDS.items()]
        checks += [(k, label, auto.TEMPLATE_FIELD[k], auto.PARAMS[k]) for k, label in auto.KINDS.items() if k != 'HOI_THAM']
        for kind, label, field, params in checks:
            tid = getattr(cfg, field)
            if not tid:
                notes.append(f'{label}: chưa có Template ID.')
                continue
            info = svc.template_info(session, tid)
            if not info['ok']:
                notes.append(f'{label}: Zalo báo {info["message"]}.')
                continue
            missing = [p for p in params if p not in info['params']]
            extra = [p for p in info['params'] if p not in params]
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


# ---------- tin tự gửi (0129, TUẤN duyệt mẫu 16/12/2026) ----------

def _tabs(session: Session, on: str) -> list[dict]:
    n = session.query(ZnsMessage).count()
    return [dict(label='Tin tự gửi', href=AUTO, on=on == AUTO), dict(label='Nhật ký tin', href=LOG, n=n, on=on == LOG),
            dict(label='Kết nối', href=PATH, on=on == PATH)]


@router.get(AUTO)
def auto_page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    cfg = svc.config(session)
    session.commit()
    stats = auto.month_stats(session)
    return render(request, 'zns_tu_gui.jinja', cfg=cfg, state=svc.state(cfg), states=STATES, tabs=_tabs(session, AUTO), kinds=auto.KINDS,
                  field=auto.TEMPLATE_FIELD, is_on=auto.is_on, price=auto.PRICE, when=auto.when_labels(), one_on=svc.one_picks_followups(), stats=stats,
                  wallet=auto.wallet_left(session, cfg), today=auto.sent_today(session, auto._now()),
                  previews={k: auto.preview(k, auto.SAMPLE[k]) for k in auto.KINDS}, hours=svc.SEND_HOURS,
                  msg=request.query_params.get('ok', ''), err=request.query_params.get('loi', ''))


@router.post(AUTO + '/cong-tac')
def auto_switch(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    kind, on = str(form.get('kind', '')), str(form.get('on', '')) == '1'
    try:
        auto.set_switch(session, user, kind, on, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(AUTO, loi=exc.message)
    label = auto.KINDS.get(kind, '')
    return _back(AUTO, ok=f'Đã {"bật" if on else "tắt"} tự gửi "{label}".')


@router.post(AUTO + '/gioi-han')
def auto_limits(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        auto.save_limits(session, user, form.get('daily_max', ''), form.get('wallet', ''), form.get('version'))
    except BusinessError as exc:
        session.rollback()
        return _back(AUTO, loi=exc.message)
    return _back(AUTO, ok='Đã lưu.')


@router.post(AUTO + '/gui-tiep')
def auto_resume(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    auto.resume(session, user)
    return _back(AUTO, ok='App gửi tiếp các tin đang chờ trong vòng 1 phút.')


@router.post(AUTO + '/gui-thu')
def auto_test(form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    try:
        auto.send_test(session, user, str(form.get('kind', '')), str(form.get('phone', '')))
    except BusinessError as exc:
        return _back(AUTO, loi=exc.message)
    return _back(AUTO, ok='Zalo đã nhận tin gửi thử. Anh mở Zalo trên điện thoại xem tin.')


LOG_FILTERS = {'': None, 'gui': ('DA_GUI',), 'cho': ('CHO', 'DANG'), 'bo': ('BO',), 'loi': ('LOI',)}


@router.get(LOG)
def log_page(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    qp = request.query_params
    tt = qp.get('tt', '') if qp.get('tt', '') in LOG_FILTERS else ''
    counts = dict(session.execute(select(ZnsMessage.status, func.count()).group_by(ZnsMessage.status)).all())
    stmt = select(ZnsMessage)
    if LOG_FILTERS[tt]:
        stmt = stmt.where(ZnsMessage.status.in_(LOG_FILTERS[tt]))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    fee = session.scalar(select(func.coalesce(func.sum(ZnsMessage.price), 0)).where(ZnsMessage.status == 'DA_GUI',
                                                                                   ZnsMessage.sent_at >= auto.month_start(auto._now()))) or 0
    page = paging.build(qp.get('trang'), qp.get('so'), total, dict(tt=tt))
    rows = list(session.scalars(stmt.order_by(ZnsMessage.id.desc()).offset(page['offset']).limit(page['size'])))
    names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_([m.customer_code for m in rows] or ['']))).all())
    orders = dict(session.execute(select(SalesOrder.id, SalesOrder.number).where(SalesOrder.id.in_([m.order_id for m in rows if m.order_id] or [0]))).all())
    tickets = dict(session.execute(select(ServiceTicket.id, ServiceTicket.number).where(ServiceTicket.id.in_([m.ticket_id for m in rows if m.ticket_id] or [0]))).all())
    n = lambda *st: sum(counts.get(s, 0) for s in st)  # noqa: E731
    tabs = [dict(label='Tất cả', n=sum(counts.values()), href=LOG, on=tt == ''), dict(label='Đã gửi', n=n('DA_GUI'), href=LOG + '?tt=gui', on=tt == 'gui'),
            dict(label='Chờ gửi', n=n('CHO', 'DANG'), href=LOG + '?tt=cho', on=tt == 'cho'), dict(label='Bỏ qua', n=n('BO'), href=LOG + '?tt=bo', on=tt == 'bo'),
            dict(label='Lỗi', n=n('LOI'), href=LOG + '?tt=loi', on=tt == 'loi')]
    return render(request, 'zns_nhat_ky.jinja', rows=rows, names=names, orders=orders, tickets=tickets, page=page, ltabs=tabs,
                  tabs=_tabs(session, LOG), mstatuses=svc.MESSAGE_STATUS, tones=TONES, label=auto.label, fee=fee,
                  in_hours=svc.in_hours(auto._now()), paused=svc.config(session).auto_paused)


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
