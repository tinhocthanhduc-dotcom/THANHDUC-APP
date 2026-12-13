"""Người lạ nhắn Zalo Bot công ty → khách hỏi trong ONE (TUẤN 13/12/2026, việc 3 nối 4 app về ONE).

Mỗi vài phút (cùng vòng nền với app/one_outbox.py, cùng khóa ONE, cần thêm quyền "Gửi khách hỏi mới của kênh app nối"),
app gửi ONE danh sách chat riêng của người chưa gắn với khách hay nhân viên nào, nhắn lần đầu trong 48 giờ qua:
POST /ext/v1/inquiries. ONE mở khách hỏi + Việc trả lời trong 5 phút cho nhân viên bán hàng; nhân viên trả lời trên
hộp thư Zalo của app như cũ. Lần sau app gửi lại, kèm giờ người của công ty trả lời lần đầu → ONE đổi "đã trả lời".

- Không gửi tên Zalo, chat id hay SĐT: chỉ mã "zalo-chat-<số>", giờ nhắn đầu, nội dung tin đầu (ONE tự che số).
- Tin tự động của bot (lời báo, trả lời tự động) không tính là đã trả lời; chỉ tin người bấm gửi.
- ONE nhớ mã đã nhận nên gửi lại không nhân đôi. Không có bảng mới.
- Tắt: thiếu TD_ONE_URL / TD_ONE_OUTBOX_KEY, hoặc TD_ONE_ZALO_INQUIRIES=false.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, select

from . import one_outbox
from .config import get_settings
from .models import ZaloChat, ZaloMessage

log = logging.getLogger(__name__)
LOOKBACK = timedelta(hours=48)
MAX_ITEMS = 100  # ONE nhận tối đa 100 mục một lượt
NEED_CHARS = 1000
DETAIL = 'Zalo Bot công ty'
_state = dict(next_at=None)


def items(session, now) -> list[dict]:
    """Chat riêng của người lạ, tin đầu (khách nhắn) trong LOOKBACK; kèm giờ người của công ty trả lời lần đầu."""
    since = now - LOOKBACK
    first_in = (select(ZaloMessage.chat_pk, func.min(ZaloMessage.message_at).label('at'))
                .where(ZaloMessage.direction == 'IN').group_by(ZaloMessage.chat_pk).subquery())
    rows = session.execute(
        select(ZaloChat.id, first_in.c.at).join(first_in, first_in.c.chat_pk == ZaloChat.id)
        .where(ZaloChat.chat_type == 'PRIVATE', ZaloChat.customer_code.is_(None), ZaloChat.user_id.is_(None),
               first_in.c.at >= since, first_in.c.at <= now)
        .order_by(first_in.c.at, ZaloChat.id).limit(MAX_ITEMS)).all()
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
        # 401: khóa chưa có quyền "Gửi khách hỏi mới của kênh app nối" (ONE › App kết nối › Đổi quyền).
        log.warning('one khach hoi: %s', exc)
        return 0
    created = data.get('created') if isinstance(data, dict) else 0
    return created if isinstance(created, int) else 0
