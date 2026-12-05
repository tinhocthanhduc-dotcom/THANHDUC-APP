"""Cổng tự trả lời Zalo, Hộp thư khách đợt 1 (TUẤN duyệt 05/12/2026, chỉ Zalo Bot đang có).

Mọi tin máy tự nhắn vào hội thoại riêng của khách hoặc người chưa gắn đều đi qua `send`:
- Công tắc theo việc, mặc định TẮT. Công tắc chung "Bot tự trả lời" (zalo_tro_ly.auto_on) tắt thì không gửi gì.
- Mỗi tin khách tối đa một tin tự động (khóa 'tin:<id tin khách>' trong zalo_auto_actions), dù Trợ lý Zalo
  và Trả lời tự động cùng xét một tin. Phần chạy trước giữ lượt, phần sau bỏ qua.
- Người đang xử lý thì máy dừng: nhân viên vừa trả lời (dừng `pause_hours` giờ), bấm "Nhận xử lý" (dừng tới khi trả lại),
  hoặc khách nhắn việc phải người duyệt (khiếu nại, xin giảm giá, công nợ, máy lỗi lại, xin gặp người).
- Khách nhắn ngừng nhận tin thì máy không tự nhắn nữa và tin Hỏi thăm bị chặn; người vẫn trả lời được.
Mọi quyết định ghi nhật ký (không chép nội dung tin khách). Không đụng tiền, kho, công nợ.
"""
import logging
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit
from .db import engine
from .errors import BusinessError
from .models import User, ZaloAutoAction, ZaloChat, ZaloMessage
from .text import fold

log = logging.getLogger(__name__)

TASKS = {
    'tro_ly_khach': 'Trợ lý Zalo trả lời khách', 'ngoai_gio': 'Ngoài giờ làm', 'tinh_trang': 'Tình trạng máy / đơn',
    'bao_hong': 'Báo hỏng, cần mực', 'nguoi_la': 'Người lạ chưa gắn', 'ngung_nhan': 'Khách ngừng nhận tin',
    'chuyen_nguoi': 'Chuyển người xử lý', 'nguoi': 'Nhân viên',
    'dot_tu_chot': 'Dot tự chốt đơn', 'dot_tu_giao': 'Dot tự giao việc',
}
DECISIONS = {'GUI': 'Đã gửi', 'CHO_DUYET': 'Chờ duyệt', 'BO_QUA': 'Bỏ qua', 'CHUYEN_NGUOI': 'Chuyển người',
             'NGUNG_NHAN': 'Ngừng nhận', 'NHAN_LAI': 'Nhận lại', 'LOI': 'Lỗi gửi', 'TU_CHOT': 'Dot chốt đơn',
             'TU_GIAO': 'Dot giao việc'}
KIND = 'tu_dong'
ONCE = timedelta(hours=12)

# Cụm không dấu, so theo từ. Tránh cụm ngắn dễ nhầm: "dung nhan" vừa là "đừng nhắn" vừa là "đúng nhận";
# "nhan tin lai" thường là "nhắn tin lại cho em" chứ không phải xin nhận lại.
OPT_OUT_WORDS = ('ngung nhan tin', 'dung nhan tin nua', 'dung nhan tin cho', 'khong nhan tin nua', 'khong muon nhan tin',
                 'huy nhan tin', 'dung gui tin', 'ngung gui tin', 'khong gui tin nua', 'dung lam phien', 'tu choi nhan tin')
OPT_OUT_EXACT = ('stop', 'ngung', 'huy')
OPT_IN_WORDS = ('nhan lai tin', 'dang ky nhan tin', 'muon nhan tin lai', 'cho nhan tin lai', 'bat lai tin')
OPT_IN_EXACT = ('start', 'nhan lai')
HANDOFF = (
    ('Khiếu nại', ('khieu nai', 'phan nan', 'buc minh', 'buc qua', 'te qua', 'lam an kieu', 'qua te', 'that vong', 'lua dao')),
    ('Xin giảm giá', ('giam gia', 'bot gia', 'chiet khau', 'giam them', 'bot chut', 'bot it', 'gia tot hon', 'rẻ hon', 're hon')),
    ('Công nợ', ('cong no', 'ghi no', 'tra cham', 'thanh toan sau', 'cuoi thang tra', 'no tien', 'hoa don no')),
    ('Máy lỗi lại / bảo hành', ('loi lai', 'hu lai', 'hong lai', 'van loi', 'van bi loi', 'van hu', 'van hong', 'bi lai loi',
                                'tranh chap', 'doi tra', 'tra hang', 'hoan tien')),
    ('Xin gặp người', ('gap nguoi', 'gap nhan vien', 'gap quan ly', 'gap giam doc', 'gap sep', 'noi chuyen voi nguoi',
                       'nguoi that', 'goi lai cho', 'goi dien cho toi', 'goi dien cho em', 'goi cho toi', 'goi cho em')),
)

OPT_OUT_TEXT = ('Dạ Thành Đức đã ghi nhận, sẽ không tự động nhắn tin cho anh/chị nữa. Khi cần anh/chị cứ nhắn, '
                'nhân viên vẫn hỗ trợ ạ. Muốn nhận lại tin, anh/chị nhắn: NHẬN LẠI TIN.')
OPT_IN_TEXT = 'Dạ Thành Đức đã bật lại tin nhắn cho anh/chị ạ.'
HANDOFF_TEXT = 'Dạ Thành Đức đã chuyển tin của anh/chị cho nhân viên phụ trách, nhân viên sẽ liên hệ lại với anh/chị ạ.'


def _now():
    from . import service_tickets
    return service_tickets._now()


def config(session: Session):
    from . import zalo_agent
    return zalo_agent.config(session)


def _norm(text: str) -> str:
    return ' ' + re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]+', ' ', fold(text or '').lower())).strip() + ' '


def _has(t: str, words) -> bool:
    return any(f' {w} ' in t for w in words)


def opt_out_said(text: str) -> bool:
    t = _norm(text)
    return t.strip() in OPT_OUT_EXACT or _has(t, OPT_OUT_WORDS)


def opt_in_said(text: str) -> bool:
    t = _norm(text)
    return t.strip() in OPT_IN_EXACT or _has(t, OPT_IN_WORDS)


def handoff_reason(text: str) -> str:
    """Tin khách cần người duyệt thì trả lý do ('' nếu không)."""
    t = _norm(text)
    for label, words in HANDOFF:
        if _has(t, words):
            return label
    return ''


def customer_chat(chat: ZaloChat | None) -> bool:
    """Hội thoại riêng của khách hoặc người chưa gắn (không nhóm, không nhân viên)."""
    return chat is not None and chat.chat_type == 'PRIVATE' and not chat.user_id


def paused(chat: ZaloChat) -> bool:
    return bool(chat.ai_hold) or (chat.ai_paused_until is not None and chat.ai_paused_until > _now())


def block_reason(session: Session, chat: ZaloChat | None, task: str) -> str:
    """Vì sao máy không được tự nhắn hội thoại này ('' = được)."""
    if not customer_chat(chat):
        return 'Không phải hội thoại riêng của khách.'
    if chat.opt_out_at is not None and task not in ('ngung_nhan',):
        return 'Khách đã ngừng nhận tin.'
    if chat.ai_hold and task != 'chuyen_nguoi':  # câu báo "đã chuyển người" đi ngay sau khi máy dừng
        return 'Đang có người xử lý: ' + (chat.ai_pause_reason or 'đã nhận xử lý')
    if chat.ai_paused_until is not None and chat.ai_paused_until > _now():
        return 'Nhân viên vừa trả lời, máy dừng tới ' + chat.ai_paused_until.strftime('%H:%M %d/%m')
    return ''


def note(session: Session, chat: ZaloChat, message_id: int | None, task: str, decision: str, reason: str = '',
         key: str | None = None) -> ZaloAutoAction | None:
    """Ghi một quyết định. Có `key` thì chỉ ghi được một lần (trả None nếu đã có)."""
    stmt = insert(ZaloAutoAction).values(chat_pk=chat.id, message_id=message_id, task=task[:32], decision=decision,
                                         reason=(reason or '')[:300], key=key)
    if key:
        stmt = stmt.on_conflict_do_nothing(index_elements=['key'])
    pk = session.execute(stmt.returning(ZaloAutoAction.id)).scalar_one_or_none()
    session.commit()
    return session.get(ZaloAutoAction, pk) if pk else None


def allowed(session: Session, switch: str) -> bool:
    cfg = config(session)
    return bool(cfg.auto_on) and getattr(cfg, switch, 'TAT') == 'TU_GUI'


def send(session: Session, chat: ZaloChat, message_id: int | None, task: str, text: str, switch: str | None = None,
         mode: str | None = None) -> ZaloMessage | None:
    """Máy tự nhắn khách. Trả tin đã ghi (kể cả gửi lỗi) hoặc None nếu không gửi. Không ném lỗi Zalo."""
    from . import zalo_bot
    if mode is None:
        mode = 'TU_GUI' if switch and allowed(session, switch) else 'TAT'
    elif not config(session).auto_on:
        mode = 'TAT'
    if mode != 'TU_GUI':
        note(session, chat, message_id, task, 'BO_QUA', 'Công tắc đang tắt.')
        return None
    why = block_reason(session, chat, task)
    if not why and task == 'nguoi_la' and session.scalar(select(ZaloAutoAction.id).where(
            ZaloAutoAction.chat_pk == chat.id, ZaloAutoAction.task == 'nguoi_la', ZaloAutoAction.decision == 'GUI',
            ZaloAutoAction.created_at >= _now() - ONCE).limit(1)) is not None:
        why = 'Đã báo người lạ trong 12 giờ qua.'  # Trợ lý Zalo và Trả lời tự động không báo 2 câu "đã nhận" khác nhau
    if why:
        note(session, chat, message_id, task, 'BO_QUA', why)
        return None
    action = note(session, chat, message_id, task, 'GUI', key=f'tin:{message_id}' if message_id else None)
    if action is None:
        note(session, chat, message_id, task, 'BO_QUA', 'Tin này đã có tin tự động khác.')
        return None
    row = zalo_bot.send_text(session, chat, text.strip()[:zalo_bot.MAX_TEXT], None, KIND, hold=False)
    action.sent_message_id = row.id
    if row.status == 'LOI':
        action.decision, action.reason = 'LOI', (row.error or '')[:300]
    session.commit()
    log.info('Cổng tự trả lời: %s %s ở hội thoại %s', task, action.decision, chat.id)
    return row


# ---------- tin khách vào ----------

def on_inbound(session: Session, message_id: int) -> str:
    """Chạy nền ngay sau khi lưu tin, TRƯỚC Trợ lý Zalo và Trả lời tự động. Trả việc đã làm ('' nếu không)."""
    msg = session.get(ZaloMessage, message_id)
    if msg is None or msg.direction != 'IN' or msg.kind != 'text' or not msg.text.strip():
        return ''
    if isinstance(msg.raw, dict) and ((msg.raw.get('message') or {}).get('from') or {}).get('is_bot'):
        return ''
    chat = session.get(ZaloChat, msg.chat_pk, with_for_update=True)
    if not customer_chat(chat):
        session.rollback()
        return ''
    if chat.opt_out_at is None and opt_out_said(msg.text):
        chat.opt_out_at = _now()
        session.commit()
        note(session, chat, msg.id, 'ngung_nhan', 'NGUNG_NHAN', 'Khách nhắn ngừng nhận tin.')
        send(session, chat, msg.id, 'ngung_nhan', OPT_OUT_TEXT, 'auto_ngung_nhan')
        return 'ngung_nhan'
    if chat.opt_out_at is not None and opt_in_said(msg.text):
        chat.opt_out_at = None
        session.commit()
        note(session, chat, msg.id, 'ngung_nhan', 'NHAN_LAI', 'Khách nhắn nhận lại tin.')
        send(session, chat, msg.id, 'ngung_nhan', OPT_IN_TEXT, 'auto_ngung_nhan')
        return 'nhan_lai'
    if chat.ai_hold:
        session.rollback()
        return ''
    reason = handoff_reason(msg.text)
    if not reason:
        session.rollback()
        return ''
    chat.ai_hold, chat.ai_pause_reason, chat.ai_paused_by = True, f'Khách nhắn: {reason.lower()}', None
    session.commit()
    note(session, chat, msg.id, 'chuyen_nguoi', 'CHUYEN_NGUOI', reason)
    send(session, chat, msg.id, 'chuyen_nguoi', HANDOFF_TEXT, 'auto_chuyen_nguoi')
    return 'chuyen_nguoi'


def handle_message(message_id: int) -> None:
    """Chạy nền sau webhook. Không ném lỗi: webhook không được hỏng."""
    try:
        with Session(engine()) as session:
            on_inbound(session, message_id)
    except Exception:  # noqa: BLE001
        log.exception('Cổng tự trả lời lỗi ở tin %s', message_id)


def human_replied(session: Session, chat: ZaloChat, user: User) -> None:
    """Nhân viên vừa nhắn khách: máy dừng `pause_hours` giờ. Chưa commit (người gọi commit)."""
    if not customer_chat(chat) or chat.ai_hold:
        return
    hours = int(config(session).pause_hours or 24)
    chat.ai_paused_until, chat.ai_paused_by = _now() + timedelta(hours=hours), user.id
    chat.ai_pause_reason = f'{user.full_name} vừa trả lời'[:200]


# ---------- người bấm trên Tất cả tin ----------

def _chat(session: Session, user: User, chat_pk: int) -> ZaloChat:
    from . import zalo_hop_thu
    chat = zalo_hop_thu.get_chat(session, user, chat_pk)
    if not customer_chat(chat):
        raise BusinessError('VALIDATION', 'Chỉ áp dụng cho hội thoại riêng của khách.', status=422)
    session.refresh(chat, with_for_update=True)
    return chat


def _state(chat: ZaloChat) -> dict:
    return dict(ai_hold=chat.ai_hold, ai_paused_until=chat.ai_paused_until.isoformat() if chat.ai_paused_until else None,
                opt_out=chat.opt_out_at is not None)


def take_over(session: Session, user: User, chat_pk: int) -> ZaloChat:
    chat = _chat(session, user, chat_pk)
    before = _state(chat)
    chat.ai_hold, chat.ai_paused_by = True, user.id
    chat.ai_pause_reason = f'{user.full_name} nhận xử lý'[:200]
    audit.record(session, user, 'zalo.take_over', 'zalo_chat', str(chat.id), before, _state(chat))
    session.commit()
    return chat


def release(session: Session, user: User, chat_pk: int) -> ZaloChat:
    chat = _chat(session, user, chat_pk)
    before = _state(chat)
    chat.ai_hold, chat.ai_paused_until, chat.ai_paused_by, chat.ai_pause_reason = False, None, None, ''
    audit.record(session, user, 'zalo.release', 'zalo_chat', str(chat.id), before, _state(chat))
    session.commit()
    return chat


def clear_opt_out(session: Session, user: User, chat_pk: int) -> ZaloChat:
    """Khách nói nhận lại qua điện thoại/trực tiếp: người bấm bỏ ngừng nhận (có nhật ký)."""
    chat = _chat(session, user, chat_pk)
    before = _state(chat)
    chat.opt_out_at = None
    audit.record(session, user, 'zalo.opt_in', 'zalo_chat', str(chat.id), before, _state(chat))
    session.commit()
    note(session, chat, None, 'nguoi', 'NHAN_LAI', f'{user.full_name} bỏ ngừng nhận.')
    return chat


def actions(session: Session, offset: int = 0, size: int = 50, chat_pk: int | None = None) -> list[ZaloAutoAction]:
    stmt = select(ZaloAutoAction)
    if chat_pk is not None:
        stmt = stmt.where(ZaloAutoAction.chat_pk == chat_pk)
    return list(session.scalars(stmt.order_by(ZaloAutoAction.id.desc()).offset(offset).limit(size)))


def chat_names(session: Session, rows) -> dict:
    ids = {r.chat_pk for r in rows}
    return {c.id: c for c in session.scalars(select(ZaloChat).where(ZaloChat.id.in_(ids)))} if ids else {}
