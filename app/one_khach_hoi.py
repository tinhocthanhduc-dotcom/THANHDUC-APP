"""Người lạ nhắn Zalo Bot công ty → khách hỏi trong ONE (TUẤN 13/12/2026, việc 3 nối 4 app về ONE).

Mỗi vài phút (cùng vòng nền với app/one_outbox.py, cùng khóa ONE, cần thêm quyền "Gửi khách hỏi mới của kênh app nối"),
app gửi ONE danh sách chat riêng của người chưa gắn với khách hay nhân viên nào, nhắn lần đầu trong 48 giờ qua:
POST /ext/v1/inquiries. ONE mở khách hỏi + Việc trả lời trong 5 phút cho nhân viên bán hàng; nhân viên trả lời trên
hộp thư Zalo của app như cũ. Lần sau app gửi lại, kèm giờ người của công ty trả lời lần đầu → ONE đổi "đã trả lời".

- Không gửi tên Zalo, chat id hay SĐT: chỉ mã "zalo-chat-<số>", giờ nhắn đầu, nội dung tin đầu (ONE tự che số).
- Tin tự động của bot (lời báo, trả lời tự động) không tính là đã trả lời; chỉ tin người bấm gửi.
- ONE nhớ mã đã nhận nên gửi lại không nhân đôi. App nhớ chat đã gửi (zalo_chats.one_inquiry_at, migration 0128):
  chat đó được gửi lại tới khi báo được giờ trả lời (tối đa 7 ngày), kể cả khi nhân viên đã gắn nó với khách.
- Người lạ có thể là khách cũ nhắn bot lần đầu: ONE ghép theo SĐT/MST khi có đơn.
- Tắt: thiếu TD_ONE_URL / TD_ONE_OUTBOX_KEY, hoặc TD_ONE_ZALO_INQUIRIES=false.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update

from . import one_outbox
from .config import get_settings
from .models import ZaloChat, ZaloMessage

log = logging.getLogger(__name__)
LOOKBACK = timedelta(hours=48)
REPLY_DAYS = timedelta(days=7)  # ONE nhận "đã trả lời" trong 7 ngày (REPLY_DAYS của ONE)
MAX_ITEMS = 100  # ONE nhận tối đa 100 mục một lượt
NEED_CHARS = 1000
DETAIL = 'Zalo Bot công ty'
REFUSED_WAIT = timedelta(hours=1)  # ONE từ chối khóa (401/403): thử lại sau 1 giờ, đỡ ghi log mỗi 2 phút
_state = dict(next_at=None)


def items(session, now) -> list[dict]:
    """Chat riêng của người lạ có tin đầu (khách nhắn) trong LOOKBACK, cộng các chat đã gửi ONE trong REPLY_DAYS mà
    chưa báo giờ trả lời (dù sau đó đã gắn khách hay nhân viên: review #523 M1); kèm giờ người của công ty trả lời lần
    đầu sau tin đầu."""
    since = now - LOOKBACK
    first_in = (select(ZaloMessage.chat_pk, func.min(ZaloMessage.message_at).label('at'))
                .where(ZaloMessage.direction == 'IN').group_by(ZaloMessage.chat_pk).subquery())
    stranger = and_(ZaloChat.one_inquiry_at.is_(None), ZaloChat.chat_type == 'PRIVATE', ZaloChat.customer_code.is_(None),
                    ZaloChat.user_id.is_(None), first_in.c.at >= since)
    waiting = and_(ZaloChat.one_inquiry_at.is_not(None), ZaloChat.one_replied_at.is_(None),
                   first_in.c.at >= now - REPLY_DAYS)
    rows = session.execute(
        select(ZaloChat.id, first_in.c.at).join(first_in, first_in.c.chat_pk == ZaloChat.id)
        .where(or_(stranger, waiting), first_in.c.at <= now)
        # Người lạ mới trước (review #523 lần 2, Low 1): chat cũ chưa trả lời không chặn khách hỏi mới.
        .order_by(ZaloChat.one_inquiry_at.is_not(None), first_in.c.at, ZaloChat.id).limit(MAX_ITEMS)).all()
    out = []
    for chat_pk, at in rows:
        text = session.scalar(select(ZaloMessage.text).where(ZaloMessage.chat_pk == chat_pk, ZaloMessage.direction == 'IN',
                                                             ZaloMessage.message_at == at).order_by(ZaloMessage.id).limit(1))
        replied = session.scalar(select(func.min(ZaloMessage.message_at)).where(and_(
            ZaloMessage.chat_pk == chat_pk, ZaloMessage.direction == 'OUT', ZaloMessage.sent_by.is_not(None),
            ZaloMessage.status == 'DA_GUI', ZaloMessage.message_at >= at)))
        item = dict(id=f'zalo-chat-{chat_pk}', source='zalo', detail=DETAIL, received_at=at.isoformat(),
                    need=(text or '').strip()[:NEED_CHARS])
        if replied is not None:
            item['replied_at'] = replied.isoformat()
        out.append(item)
    return out


def _chat_pk(item) -> int:
    return int(item['id'].rsplit('-', 1)[1])


def run_once(session, now=None, sender=None) -> int:
    """Gọi mỗi phút từ vòng nền; chạy mỗi TD_ONE_OUTBOX_EVERY_MINUTES. Trả về số khách hỏi ONE mới mở."""
    cfg = get_settings()
    if not (one_outbox.configured() and cfg.one_zalo_inquiries):
        return 0
    now = now or datetime.now(timezone.utc)
    if _state['next_at'] and now < _state['next_at']:
        return 0
    _state['next_at'] = now + timedelta(minutes=cfg.one_outbox_every_minutes) - timedelta(seconds=5)
    batch = items(session, now)
    session.rollback()  # chỉ đọc: không giữ giao dịch trong lúc gọi ONE
    if not batch:
        return 0
    try:
        data = one_outbox._request('POST', '/ext/v1/inquiries', dict(items=batch))
    except one_outbox.OneError as exc:
        # 401/403: khóa chưa có quyền "Gửi khách hỏi mới của kênh app nối" (ONE › App kết nối › Đổi quyền).
        log.warning('one khach hoi: %s', exc)
        if exc.status in (401, 403):
            _state['next_at'] = now + REFUSED_WAIT
        return 0
    # ONE đã nhận cả lượt (mã đã biết thì chỉ cập nhật): nhớ chat đã gửi và chat đã báo giờ trả lời.
    sent = [_chat_pk(i) for i in batch]
    replied = [_chat_pk(i) for i in batch if 'replied_at' in i]
    session.execute(update(ZaloChat).where(ZaloChat.id.in_(sent), ZaloChat.one_inquiry_at.is_(None))
                    .values(one_inquiry_at=now))
    if replied:
        session.execute(update(ZaloChat).where(ZaloChat.id.in_(replied)).values(one_replied_at=now))
    session.commit()
    created = data.get('created') if isinstance(data, dict) else 0
    return created if isinstance(created, int) else 0
