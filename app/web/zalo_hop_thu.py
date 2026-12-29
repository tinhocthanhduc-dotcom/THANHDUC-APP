"""Tất cả tin Zalo (TUẤN duyệt mẫu 19/11/2026): xem lại hội thoại theo từng khách, trả lời qua Zalo Bot."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .. import zalo_bot as bot
from .. import one_outbox, zalo_cong
from ..config import get_settings
from ..errors import BusinessError
from .. import zalo_hop_thu as svc
from ..db import get_session
from ..models import User
from . import checked_form, hubs, nav, render, web_user
from .paging import build
from .zalo import STATUS, _when

router = APIRouter()
PATH = '/zalo/hop-thu'


@router.get(PATH)
def page(request: Request, q: str = '', loc: str = 'tat-ca', chat: str = '', trang: str = '', so: str = '', tin: str = '', gui: str = '', ai: str = '',
         user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    q = q.strip()[:200]
    tabs = svc.tabs(user)
    loc = loc if loc in dict(tabs) else 'tat-ca'
    current = svc.get_chat(session, user, int(chat)) if chat.isdecimal() and len(chat) < 10 else None
    if current is not None:
        bot.mark_read(session, current.id)
    query = {'q': q, 'loc': loc if loc != 'tat-ca' else '', 'chat': current.id if current else ''}
    n = svc.counts(session, user, q)
    p = build(trang, so, n[loc], query)
    chats = svc.list_chats(session, user, loc, q, p['offset'], p['size'])
    shown = chats + ([current] if current is not None and current not in chats else [])
    messages, pm, side, draft, files, gate, gate_log = [], None, None, None, {}, '', []
    if current is not None:
        pm = build(tin, 50, bot.count_messages(session, current.id), {**query, 'trang': p['page'] if p['page'] > 1 else ''}, key='tin')
        messages = bot.list_messages(session, current.id, pm['offset'], pm['size'])
        side = svc.panel(session, user, current)
        draft = svc.draft_state(session, current) if current.chat_type == 'PRIVATE' and not current.user_id else None
        files = bot.message_files(session, [m.id for m in messages])
        gate = zalo_cong.block_reason(session, current, '') if zalo_cong.customer_chat(current) else ''
        gate_log = zalo_cong.actions(session, 0, 5, current.id) if zalo_cong.customer_chat(current) else []
    tab_rows = [dict(key=k, label=label, n=n[k], on=k == loc) for k, label in tabs]
    return render(request, 'zalo_hop_thu.jinja', hub=hubs.zalo(session, user, PATH), q=q, loc=loc, tabs=tab_rows,
                  chats=chats, p=p, current=current, messages=messages, pm=pm, side=side, when=_when, gui=gui,
                  waiting=svc.waiting(session, [c.id for c in shown]), names=svc.customers(session, shown),
                  send_states=STATUS, kind_labels=bot.KIND_LABELS, max_text=bot.MAX_TEXT, director=svc.is_director(user), draft=draft, ai=ai,
                  files=files, file_url=bot.file_url, one_ids=one_outbox.given_ids(session, [m.id for m in messages]), gate=gate, gate_log=gate_log, tasks=zalo_cong.TASKS, decisions=zalo_cong.DECISIONS)


@router.post(PATH + '/{chat_pk}/tra-loi')
async def answer(chat_pk: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    draft = str(form.get('ban_soan') or '')
    upload = form.get('tep')
    file = None
    if isinstance(upload, UploadFile) and upload.filename:
        limit = get_settings().max_upload_mb * 1024 * 1024
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise BusinessError('FILE_TOO_LARGE', f'Tệp quá lớn (tối đa {get_settings().max_upload_mb} MB).', status=422)
        file = (upload.filename, data)
    row = await run_in_threadpool(svc.reply, session, user, chat_pk, str(form.get('noi_dung') or ''),
                                  int(draft) if draft.isdecimal() and len(draft) < 15 else None, file)
    suffix = _loc(form, user) + ('&gui=loi' if row.status == 'LOI' else '&gui=ok')
    return RedirectResponse(f'{PATH}?chat={chat_pk}{suffix}#cuoi', status_code=303)


@router.post(PATH + '/{chat_pk}/nhan-xu-ly')
def take_over(chat_pk: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Hộp thư đợt 1: người nhận xử lý thì máy dừng tự trả lời hội thoại này tới khi bấm Trả lại."""
    nav.check_access(user, PATH)
    zalo_cong.take_over(session, user, chat_pk)
    return RedirectResponse(f'{PATH}?chat={chat_pk}{_loc(form, user)}#tra-loi', status_code=303)


@router.post(PATH + '/{chat_pk}/tra-lai')
def release(chat_pk: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    zalo_cong.release(session, user, chat_pk)
    return RedirectResponse(f'{PATH}?chat={chat_pk}{_loc(form, user)}#tra-loi', status_code=303)


@router.post(PATH + '/{chat_pk}/bo-ngung-nhan')
def opt_in(chat_pk: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    zalo_cong.clear_opt_out(session, user, chat_pk)
    return RedirectResponse(f'{PATH}?chat={chat_pk}{_loc(form, user)}#tra-loi', status_code=303)


public_router = APIRouter(include_in_schema=False)


@public_router.get(bot.FILE_PATH + '/{attachment_id}/{sig}')
def public_file(attachment_id: int, sig: str, session: Session = Depends(get_session)):
    """Ảnh / PDF đã gửi khách qua Zalo: Zalo tải ảnh và khách mở tệp bằng link có chữ ký, không cần đăng nhập."""
    path, a = bot.public_file(session, attachment_id, sig[:64])
    return FileResponse(path, media_type=a.content_type, filename=a.filename if not a.content_type.startswith('image/') else None,
                        content_disposition_type='inline', headers={'Cache-Control': 'private, max-age=86400',
                                                                    'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer'})


def _loc(form, user) -> str:
    loc = str(form.get('loc') or '')
    return '&loc=' + loc if loc in dict(svc.tabs(user)) and loc != 'tat-ca' else ''


@router.post(PATH + '/{chat_pk}/ai-soan')
def ai_draft(chat_pk: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Đợt 2: nhờ AI trên Z2 soạn câu trả lời; Z2 không chạy thì báo để gõ tay (không lỗi trang)."""
    nav.check_access(user, PATH)
    from ..errors import BusinessError
    try:
        svc.request_draft(session, user, chat_pk)
        flag = ''
    except BusinessError as exc:
        if exc.code != 'NO_Z2':
            raise
        session.rollback()
        flag = '&ai=z2'
    return RedirectResponse(f'{PATH}?chat={chat_pk}{_loc(form, user)}{flag}#tra-loi', status_code=303)


@router.post(PATH + '/{chat_pk}/bo-soan/{draft_id}')
def ai_drop(chat_pk: int, draft_id: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    nav.check_access(user, PATH)
    svc.drop_draft(session, user, chat_pk, draft_id)
    return RedirectResponse(f'{PATH}?chat={chat_pk}{_loc(form, user)}#tra-loi', status_code=303)
