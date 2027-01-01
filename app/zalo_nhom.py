"""Trợ lý Zalo trả lời trong nhóm (TUẤN duyệt 27/12/2026, đợt 3).

Zalo chỉ đưa cho bot tin nhóm có @Trợ lý hoặc trả lời vào tin của bot. Bot chỉ trả lời ở nhóm giám đốc đã tích
"nhóm nội bộ", và chỉ cho người gửi là nhân viên đã gắn Zalo riêng (quyền như chat riêng).
Câu trả lời có dùng công cụ ra số tiền (công nợ, doanh thu, lãi, ONE) thì gửi riêng người hỏi, nhóm chỉ nhận một dòng báo.
"""
from sqlalchemy import select

from . import audit
from .errors import BusinessError
from .models import User, ZaloChat, ZaloMessage
from .security import has_role

MONEY_TOOLS = {'no_khach', 'doanh_thu', 'phan_tich_doanh_thu', 'hoi_one', 'tong_hop', 'truy_van_sql'}
RULE = ('- Đang trả lời trong NHÓM Zalo nhiều người đọc. Trả lời ngắn, gọi đúng tên người hỏi. Không nói công nợ, doanh thu, lãi, '
        'tiền thu trong câu trả lời nhóm trừ khi đã tra bằng công cụ (hệ thống tự gửi riêng câu đó cho người hỏi). '
        'Người hỏi không có quyền thì nói rõ không có quyền và nên hỏi ai.\n')
SENT_PRIVATE = 'Câu này có số tiền nên em đã gửi riêng cho {name} trong chat với em ạ.'
NO_PRIVATE = 'Câu này có số tiền nên em không trả lời trong nhóm. {name} nhắn riêng cho em (Trợ lý Thành Đức) nhé.'


def groups(session) -> list[ZaloChat]:
    return list(session.scalars(select(ZaloChat).where(ZaloChat.chat_type == 'GROUP').order_by(ZaloChat.display_name, ZaloChat.id)))


def set_groups(session, user: User, chat_ids) -> None:
    """Giám đốc tích nhóm nội bộ cho bot trả lời khi được @."""
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc chọn nhóm cho Trợ lý Zalo trả lời.', status=403)
    wanted = {int(x) for x in chat_ids if str(x).isascii() and str(x).isdigit() and len(str(x)) < 10}
    for chat in groups(session):
        on = chat.id in wanted
        if chat.bot_answer != on:
            audit.record(session, user, 'zalo_tro_ly.group', 'zalo_chat', str(chat.id), dict(on=chat.bot_answer), dict(on=on))
            chat.bot_answer = on
    session.commit()


def private_chat(session, user: User) -> ZaloChat | None:
    return session.scalar(select(ZaloChat).where(ZaloChat.user_id == user.id, ZaloChat.chat_type == 'PRIVATE')
                          .order_by(ZaloChat.id).limit(1))


def sender(session, msg: ZaloMessage) -> User | None:
    """Nhân viên gửi tin nhóm: nhận theo mã người gửi Zalo khớp hội thoại riêng đã gắn nhân viên."""
    sid = (msg.sender_id or '').strip()
    if not sid:
        return None
    chat = session.scalar(select(ZaloChat).where(ZaloChat.chat_type == 'PRIVATE', ZaloChat.user_id.is_not(None),
                                                 ZaloChat.chat_id == sid).limit(1))
    if chat is None:  # phòng khi mã hội thoại riêng khác mã người gửi: tìm tin riêng cũ cùng người gửi
        chat = session.scalar(select(ZaloChat).join(ZaloMessage, ZaloMessage.chat_pk == ZaloChat.id).where(
            ZaloChat.chat_type == 'PRIVATE', ZaloChat.user_id.is_not(None), ZaloMessage.sender_id == sid,
            ZaloMessage.direction == 'IN').limit(1))
    user = session.get(User, chat.user_id) if chat is not None else None
    return user if user is not None and user.active else None


def money_used(log) -> bool:
    return any(isinstance(t, dict) and t.get('ten') in MONEY_TOOLS for t in (log.tools or []))


def short_name(user: User) -> str:
    return (user.full_name or user.username).split()[-1]
