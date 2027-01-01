"""Làn "Việc ONE giao" trong app (TUẤN 29/12/2026: "2 app chạy độc lập… app phân rõ việc do ONE giao").

Việc ONE giao = việc giám đốc đã duyệt bên ONE rồi mới sang app: tin Zalo cho khách (one_outbox) và chỉ tiêu doanh thu từng nhân
viên (one_chi_tieu). Ở đây app giữ quyền của mình:
- Công tắc nhận theo từng loại. Tắt thì app không làm loại đó và báo ONE; phần app tự làm không đổi.
- Trần tin ONE giao mỗi ngày, tách khỏi trần tin tự gửi của app. Đủ trần thì tin nằm chờ bên ONE tới hôm sau.
- So hai nguồn: tin app tự gửi và tin ONE giao, khách có nhắn lại, đặt hàng, gọi dịch vụ sau đó không.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import Customer, CustomerMessage, OneLane, OneOutbox, SalesOrder, ServiceTicket, User, ZaloMessage, ZnsMessage
from .service_sla import TZ

# Công tắc → (tên, giải thích). Loại tin lấy từ phần đầu mã mẫu ONE gửi kèm (collect.remind1, repurchase.offer…).
TAKES = {'debt': ('Tin nhắc nợ', 'Tin nhắc nợ ONE soạn, anh đã bấm gửi bên ONE.'),
         'repurchase': ('Tin mời mua lại, nhắc mực', 'ONE chọn khách cũ lâu chưa mua, anh đã bấm gửi bên ONE.'),
         'other': ('Tin chăm sóc khác', 'Hỏi thăm, trả lời khách và các tin khác ONE soạn.'),
         'targets': ('Chỉ tiêu doanh thu nhân viên', 'Số ONE chia ghi vào ô Mục tiêu KPI còn trống. Ô anh đã nhập thì giữ nguyên.')}
APP_SENT, APP_OFF, OVER_CAP = 'app_sent', 'app_off', 'over_cap'
WHY = {APP_SENT: 'App đã nhắn khách này trong 7 ngày', APP_OFF: 'App đang tắt nhận loại tin này',
       OVER_CAP: 'Đã đủ số tin ONE giao trong ngày'}
RESULTS = {'': ('Đang gửi', 'cho'), 'sent': ('Đã gửi', 'xong'), 'no_chat': ('Chưa gửi được', 'nhap'), 'failed': ('Lỗi gửi', 'huy'),
           'bo': ('App bỏ', 'nhap')}
CAP_MAX = 500
COMPARE_DAYS = 30   # so tin gửi trong chừng này ngày gần nhất
REPLY_DAYS = 7
ORDER_DAYS = 14
ORDER_DONE = ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')


def group(kind: str) -> str:
    return {'collect': 'debt', 'repurchase': 'repurchase'}.get((kind or '').split('.', 1)[0], 'other')


# ---------- cài đặt ----------

def config(session: Session) -> OneLane:
    row = session.get(OneLane, 1)
    if row is None:
        session.execute(insert(OneLane).values(id=1).on_conflict_do_nothing())
        row = session.get(OneLane, 1)
    return row


def takes(cfg: OneLane, key: str) -> bool:
    return bool(getattr(cfg, 'take_' + key))


def _edit(session: Session, user: User, version) -> OneLane:
    if not (user.active and 'director' in user.roles):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc chỉnh việc ONE giao.', status=403)
    config(session)
    cfg = session.scalar(select(OneLane).where(OneLane.id == 1).with_for_update().execution_options(populate_existing=True))
    if str(cfg.version) != str(version):
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa, hãy tải lại trang.', {'current': cfg.version}, status=409)
    return cfg


def set_take(session: Session, user: User, key: str, on: bool, version) -> OneLane:
    if key not in TAKES:
        raise BusinessError('BAD_KIND', 'Chọn loại việc.')
    cfg = _edit(session, user, version)
    before = takes(cfg, key)
    if before != on:
        setattr(cfg, 'take_' + key, on)
        cfg.version += 1
        audit.record(session, user, 'one_lane.take', 'one_lane', '1', {key: before}, {key: on})
    session.commit()
    return cfg


def set_cap(session: Session, user: User, raw, version) -> OneLane:
    text = str(raw or '').strip()
    if not text.isascii() or not text.isdigit() or int(text) > CAP_MAX:
        raise BusinessError('BAD_LIMIT', f'Số tin mỗi ngày là số từ 0 tới {CAP_MAX}.')
    cfg = _edit(session, user, version)
    if cfg.daily_max != int(text):
        before, cfg.daily_max = cfg.daily_max, int(text)
        cfg.version += 1
        audit.record(session, user, 'one_lane.cap', 'one_lane', '1', dict(daily_max=before), dict(daily_max=cfg.daily_max))
    session.commit()
    return cfg


def sent_today(session: Session, now: datetime | None = None) -> int:
    """Tin ONE giao đã tới Zalo hôm nay. Tin lỗi vẫn tính: khách có thể đã nhận."""
    now = now or datetime.now(timezone.utc)
    start = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return session.scalar(select(func.count()).select_from(OneOutbox).where(
        OneOutbox.created_at >= start, OneOutbox.result.in_(('sent', 'failed')))) or 0


def room(session: Session, now: datetime | None = None) -> int:
    return max(config(session).daily_max - sent_today(session, now), 0)


# ---------- danh sách việc ----------

FILTERS = {'': None, 'gui': OneOutbox.result == 'sent', 'bo': (OneOutbox.result == 'no_chat') & (OneOutbox.reason != ''),
           'chua': (OneOutbox.result == 'no_chat') & (OneOutbox.reason == ''), 'loi': OneOutbox.result == 'failed'}
FILTER_LABELS = {'': 'Tất cả', 'gui': 'Đã gửi', 'bo': 'App bỏ', 'chua': 'Chưa gắn Zalo', 'loi': 'Lỗi'}


def shown(row: OneOutbox) -> tuple[str, str]:
    return RESULTS['bo' if row.reason else row.result]


def listing(session: Session, key: str = ''):
    stmt = select(OneOutbox)
    return stmt if FILTERS[key] is None else stmt.where(FILTERS[key])


def counts(session: Session) -> dict[str, int]:
    return {k: session.scalar(select(func.count()).select_from(listing(session, k).subquery())) or 0 for k in FILTERS}


# ---------- so hai nguồn ----------

def _app_messages(session: Session, since: datetime) -> list[tuple[str, datetime]]:
    """Tin chăm sóc app tự gửi: đợt ZNS, ZNS hỏi thăm, tin nhắc nợ / hỏi thăm nhân viên gửi. Tin giao dịch không tính."""
    at = func.coalesce(ZnsMessage.sent_at, ZnsMessage.created_at)
    zns = session.execute(select(ZnsMessage.customer_code, at).where(
        ZnsMessage.status == 'DA_GUI', at >= since, or_(ZnsMessage.batch_id.is_not(None), ZnsMessage.kind == 'HOI_THAM')))
    hand = session.execute(select(CustomerMessage.customer_code, CustomerMessage.decided_at).where(
        CustomerMessage.status == 'DA_GUI', CustomerMessage.kind.in_(('NHAC_NO', 'HOI_THAM')), CustomerMessage.decided_at >= since))
    return [tuple(r) for r in zns] + [tuple(r) for r in hand]


def _one_messages(session: Session, since: datetime) -> list[tuple[str, datetime]]:
    return [tuple(r) for r in session.execute(select(OneOutbox.customer_code, OneOutbox.created_at).where(
        OneOutbox.result == 'sent', OneOutbox.created_at >= since))]


def _within(events: list, sent: list[datetime], days: int) -> list:
    """Sự kiện (giờ, …) xảy ra trong `days` ngày sau một tin nào đó."""
    gap = timedelta(days=days)
    return [e for e in events if any(at < e[0] <= at + gap for at in sent)]


def _by_code(rows) -> dict[str, list]:
    out: dict[str, list] = {}
    for code, *rest in rows:
        out.setdefault(code, []).append(tuple(rest))
    return out


def compare(session: Session, now: datetime | None = None) -> list[dict]:
    """Hai dòng: App tự gửi, ONE giao. Khách nhận tin cả hai nguồn thì tính ở cả hai dòng. Đây là số "sau khi nhận tin",
    không chứng minh khách mua VÌ tin đó."""
    from .models import ZaloChat
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=COMPARE_DAYS)
    sources = [('App tự gửi', _app_messages(session, since)), ('ONE giao', _one_messages(session, since))]
    codes = {c for _, rows in sources for c, _ in rows}
    real = set(session.scalars(select(Customer.code).where(Customer.code.in_(codes), Customer.is_test.is_(False)))) if codes else set()
    replies, orders, tickets = {}, {}, {}
    if real:
        replies = _by_code(session.execute(select(ZaloChat.customer_code, ZaloMessage.message_at).join(
            ZaloMessage, ZaloMessage.chat_pk == ZaloChat.id).where(
            ZaloChat.customer_code.in_(real), ZaloChat.chat_type == 'PRIVATE', ZaloMessage.direction == 'IN', ZaloMessage.message_at >= since)))
        orders = _by_code(session.execute(select(SalesOrder.customer_code, SalesOrder.confirmed_at, SalesOrder.id, SalesOrder.total).where(
            SalesOrder.customer_code.in_(real), SalesOrder.status.in_(ORDER_DONE), SalesOrder.confirmed_at >= since)))
        tickets = _by_code(session.execute(select(ServiceTicket.customer_code, ServiceTicket.created_at).where(
            ServiceTicket.customer_code.in_(real), ServiceTicket.status != 'DA_HUY', ServiceTicket.created_at >= since)))
    out = []
    for label, rows in sources:
        sent: dict[str, list[datetime]] = {}
        for code, at in rows:
            if code in real:
                sent.setdefault(code, []).append(at)
        bought = {c: _within(orders.get(c, []), ats, ORDER_DAYS) for c, ats in sent.items()}
        called = {c for c, ats in sent.items() if _within(tickets.get(c, []), ats, ORDER_DAYS)}
        back = {c for c, got in bought.items() if got} | called
        out.append(dict(label=label, messages=sum(map(len, sent.values())), customers=len(sent),
                        replied=sum(1 for c, ats in sent.items() if _within(replies.get(c, []), ats, REPLY_DAYS)),
                        back=len(back), percent=round(len(back) * 100 / len(sent)) if sent else None,
                        revenue=sum(int(o[2]) for got in bought.values() for o in got)))
    return out
