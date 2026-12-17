"""Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026).

Thợ tích "Khách cần xuất hóa đơn" khi hoàn thành phiếu dịch vụ: app ghi một yêu cầu (cùng transaction hoàn thành),
rồi chạy nền gửi Zalo cho kế toán và nhóm Zalo công việc. Kế toán đánh dấu Đã xuất (số + ngày) hoặc Không xuất (lý do).
Chỉ ghi bảng invoice_requests: không đụng tiền, công nợ, kho.
"""
import re
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import Customer, InvoiceRequest, SalesOrder, ServiceTicket, User, ZaloChat
from .security import has_role

STATUSES = {'CHO_XUAT': 'Chờ xuất', 'DA_XUAT': 'Đã xuất', 'KHONG_XUAT': 'Không xuất'}
NOTE_MAX = 500
LATE_DAYS = 2
UNTICK = 'Người lập bỏ tích'  # chờ quá 2 ngày thì hiện nhãn vàng (TUẤN chọn không nhắc lại bằng Zalo)
KIND_LABEL = {'SUA_TAI_CHO': 'Sửa tại chỗ', 'MUC_DINH_KY': 'Mực định kỳ', 'BAO_HANH': 'Bảo hành', 'GIAO_HANG': 'Giao hàng'}


def check_finance(user: User) -> None:
    if not has_role(user, 'finance'):
        raise BusinessError('FORBIDDEN', 'Chỉ kế toán hoặc giám đốc xem và đánh dấu xuất hóa đơn.', status=403)


def _now():
    return datetime.now(timezone.utc)


def clean_note(value) -> str:
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:NOTE_MAX]


def request_ticket_in_tx(session: Session, user: User, ticket: ServiceTicket, note: str = '') -> InvoiceRequest:
    """Gọi trong transaction hoàn thành phiếu. Phiếu đã có yêu cầu thì giữ yêu cầu cũ (thêm ghi chú mới nếu có)."""
    note = clean_note(note)
    row = session.scalar(select(InvoiceRequest).where(InvoiceRequest.ticket_id == ticket.id))
    if row is not None:
        if note and note not in row.note:
            row.note = (row.note + ' · ' + note).strip(' ·')[:NOTE_MAX]
        return row
    customer = session.get(Customer, ticket.customer_code)
    row = InvoiceRequest(ticket_id=ticket.id, customer_code=ticket.customer_code, note=note, requested_by=user.id,
                         requested_at=_now(), is_test=bool(customer and customer.is_test))
    session.add(row)
    session.flush()
    audit.record(session, user, 'invoice_request.create', 'invoice_request', str(row.id), None,
                 dict(ticket=ticket.number, customer=ticket.customer_code, note=note))
    return row


def counts(session: Session) -> dict:
    return dict(session.execute(select(InvoiceRequest.status, func.count()).group_by(InvoiceRequest.status)).all())


def _rows(session: Session, stmt) -> list[dict]:
    out = []
    for r, customer, ticket, order, who in session.execute(stmt):
        source = ticket or order
        total = (ticket.total if ticket is not None else order.total) or 0
        out.append(dict(row=r, customer=customer, number=source.number if source else '',
                        href=f'/dich-vu/{ticket.id}' if ticket is not None else (f'/don-ban/{order.id}' if order is not None else ''),
                        kind=KIND_LABEL.get(ticket.kind, 'Phiếu dịch vụ') if ticket is not None else 'Đơn bán',
                        total=int(total), who=who.full_name if who else '', status_label=STATUSES[r.status],
                        undelivered=order is not None and order.status != 'DA_GIAO'))
    return out


def _base():
    return (select(InvoiceRequest, Customer, ServiceTicket, SalesOrder, User)
            .join(Customer, Customer.code == InvoiceRequest.customer_code)
            .outerjoin(ServiceTicket, ServiceTicket.id == InvoiceRequest.ticket_id)
            .outerjoin(SalesOrder, SalesOrder.id == InvoiceRequest.order_id)
            .outerjoin(User, User.id == InvoiceRequest.requested_by))


def listing(session: Session, status: str | None, offset: int = 0, size: int = 25) -> tuple[list[dict], int, int]:
    """Trả (dòng của trang, tổng số dòng, tổng tiền mọi dòng đã lọc)."""
    where = [] if status is None else [InvoiceRequest.status == status]
    total_rows = session.scalar(select(func.count()).select_from(InvoiceRequest).where(*where)) or 0
    money = session.scalar(select(func.coalesce(func.sum(func.coalesce(ServiceTicket.total, SalesOrder.total, 0)), 0))
                           .select_from(InvoiceRequest)
                           .outerjoin(ServiceTicket, ServiceTicket.id == InvoiceRequest.ticket_id)
                           .outerjoin(SalesOrder, SalesOrder.id == InvoiceRequest.order_id).where(*where)) or 0
    order = (InvoiceRequest.requested_at, InvoiceRequest.id) if status == 'CHO_XUAT' else (InvoiceRequest.requested_at.desc(), InvoiceRequest.id.desc())
    rows = _rows(session, _base().where(*where).order_by(*order).offset(offset).limit(size))
    return rows, total_rows, int(money)


def done_this_month(session: Session, today: date) -> int:
    start = today.replace(day=1)
    return session.scalar(select(func.count()).select_from(InvoiceRequest).where(
        InvoiceRequest.status == 'DA_XUAT', InvoiceRequest.invoice_date >= start)) or 0


def _load(session: Session, ident: int, version) -> InvoiceRequest:
    row = session.get(InvoiceRequest, ident, with_for_update=True)
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy yêu cầu xuất hóa đơn.', status=404)
    if str(version) != str(row.version):
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa cập nhật dòng này, hãy tải lại.', status=409)
    if row.status != 'CHO_XUAT':
        raise BusinessError('BAD_STATUS', 'Dòng này đã được xử lý.', status=409)
    return row


def mark_done(session: Session, user: User, ident: int, version, number: str, day: str) -> InvoiceRequest:
    from .stock_docs import _transaction
    check_finance(user)
    number = re.sub(r'\s+', '', str(number or ''))[:32]
    if not number:
        raise BusinessError('NUMBER_REQUIRED', 'Ghi số hóa đơn đã xuất.')
    try:
        when = date.fromisoformat(str(day or ''))
    except ValueError:
        raise BusinessError('BAD_DATE', 'Chọn ngày xuất hóa đơn.') from None
    with _transaction(session):
        row = _load(session, ident, version)
        before = dict(status=row.status)
        row.status, row.invoice_number, row.invoice_date = 'DA_XUAT', number, when
        row.decided_by, row.decided_at = user.id, _now()
        audit.record(session, user, 'invoice_request.done', 'invoice_request', str(row.id), before,
                     dict(status=row.status, invoice_number=number, invoice_date=when.isoformat()))
    return row


def mark_skip(session: Session, user: User, ident: int, version, reason: str) -> InvoiceRequest:
    from .stock_docs import _transaction
    check_finance(user)
    reason = clean_note(reason)
    if len(reason) < 3:
        raise BusinessError('REASON_REQUIRED', 'Ghi lý do không xuất hóa đơn.')
    with _transaction(session):
        row = _load(session, ident, version)
        before = dict(status=row.status)
        row.status, row.reason, row.decided_by, row.decided_at = 'KHONG_XUAT', reason, user.id, _now()
        audit.record(session, user, 'invoice_request.skip', 'invoice_request', str(row.id), before, dict(status=row.status, reason=reason))
    return row


def groups(session: Session) -> list[ZaloChat]:
    return list(session.scalars(select(ZaloChat).where(ZaloChat.chat_type == 'GROUP').order_by(ZaloChat.display_name, ZaloChat.id)))


def set_groups(session: Session, user: User, chat_ids: list) -> None:
    """Giám đốc chọn nhóm Zalo công việc nhận tin Cần xuất hóa đơn."""
    from .stock_docs import _transaction
    if not has_role(user, 'director'):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc chọn nhóm Zalo nhận tin.', status=403)
    wanted = {int(x) for x in chat_ids if str(x).isascii() and str(x).isdigit() and len(str(x)) < 10}
    with _transaction(session):
        for chat in groups(session):
            on = chat.id in wanted
            if chat.invoice_notice != on:
                audit.record(session, user, 'invoice_request.group', 'zalo_chat', str(chat.id), dict(on=chat.invoice_notice), dict(on=on))
                chat.invoice_notice = on


def recipients(session: Session) -> list[ZaloChat]:
    """Tin riêng cho kế toán (vai trò finance, không phải giám đốc) + các nhóm đã chọn."""
    chats = []
    for u in session.scalars(select(User).where(User.active.is_(True)).order_by(User.id)):
        if 'finance' not in (u.roles or []) or 'director' in (u.roles or []):
            continue
        chat = session.scalar(select(ZaloChat).where(ZaloChat.user_id == u.id, ZaloChat.chat_type == 'PRIVATE').order_by(ZaloChat.id).limit(1))
        if chat is not None and chat not in chats:
            chats.append(chat)
    chats += [c for c in session.scalars(select(ZaloChat).where(ZaloChat.chat_type == 'GROUP', ZaloChat.invoice_notice.is_(True)).order_by(ZaloChat.id))]
    return chats


def message(session: Session, row: InvoiceRequest) -> str:
    from .dispatch_alerts import base_url
    from .models import SalesReceipt
    customer = session.get(Customer, row.customer_code)
    t = session.get(ServiceTicket, row.ticket_id) if row.ticket_id else None
    o = session.get(SalesOrder, row.order_id) if row.order_id else None
    who = session.get(User, row.requested_by)
    lines = ['🧾 CẦN XUẤT HÓA ĐƠN']
    if t is not None:
        lines.append(f"{t.number} · {KIND_LABEL.get(t.kind, 'Phiếu dịch vụ')} · hoàn thành {row.requested_at.astimezone(_tz()).strftime('%H:%M')}")
    elif o is not None:
        lines.append(f'{o.number} · Đơn bán · đã giao xong')
    if customer is not None:
        lines.append(f'Khách: {customer.name} ({customer.code})')
        extra = ' · '.join(x for x in (f'MST {customer.tax_code}' if customer.tax_code else 'Chưa có MST', f'email {customer.email}' if customer.email else '') if x)
        lines.append(extra)
    total = (t.total if t is not None else o.total if o is not None else 0) or 0
    lines.append(f"Tổng phiếu: {total:,} đ (đã gồm VAT)".replace(',', '.'))
    if t is not None:
        receipt = session.scalar(select(SalesReceipt).where(SalesReceipt.ticket_id == t.id, SalesReceipt.status.in_(('CHO_XAC_NHAN', 'DA_XAC_NHAN')))
                                 .order_by(SalesReceipt.id.desc()).limit(1))
        if receipt is not None:
            method = 'Chuyển khoản' if receipt.method == 'CHUYEN_KHOAN' else 'Tiền mặt' if receipt.method == 'TIEN_MAT' else receipt.method
            lines.append(f"Thu: {method} {receipt.amount:,} đ".replace(',', '.') + (f', thợ {who.full_name} báo thu' if who else ''))
        else:
            lines.append('Thu: chưa thu (khách trả sau)')
    elif who is not None:
        lines.append(f'Người lập: {who.full_name}')
    if row.note:
        lines.append(f'Ghi chú: {row.note}')
    lines.append(f'Đánh dấu đã xuất: {base_url()}/hoa-don-can-xuat')
    return '\n'.join(lines)


def _tz():
    from .service_sla import TZ
    return TZ


def _claim(session: Session, request_id: int) -> bool:
    """Đánh dấu đã gửi trước khi gửi (một câu UPDATE): nền sau hoàn thành và vòng nhắc không gửi trùng."""
    from sqlalchemy import update
    done = session.execute(update(InvoiceRequest).where(InvoiceRequest.id == request_id, InvoiceRequest.notified_at.is_(None))
                           .values(notified_at=_now()).returning(InvoiceRequest.id)).scalar()
    session.commit()
    return done is not None


def _send(session: Session, request_id: int) -> int:
    from . import zalo_bot
    row = session.get(InvoiceRequest, request_id)
    if row is None or not _claim(session, request_id):
        return 0
    session.refresh(row)
    body = message(session, row)
    sent = 0
    for chat in recipients(session):
        zalo_bot.send_text(session, chat, body, None, 'thong_bao', hold=False)
        sent += 1
    return sent


def notify(request_id: int) -> int:
    """Chạy nền sau khi hoàn thành phiếu / giao xong đơn: gửi một lần. Zalo lỗi vẫn ghi ở Tin nhắn Zalo, không hỏng phiếu."""
    from .config import get_settings
    from .db import engine
    if not get_settings().zalo_bot_token.strip():
        return 0
    with Session(engine()) as session:
        return _send(session, request_id)


def run_once(session: Session) -> int:
    """Vòng nhắc mỗi phút (dispatch_alerts._loop): gửi yêu cầu chưa báo của đơn bán đã giao xong,
    và phiếu dịch vụ nếu lần gửi nền bị lỡ. Chỉ xét yêu cầu trong 7 ngày gần đây, còn Chờ xuất."""
    from datetime import timedelta
    from .config import get_settings
    if not get_settings().zalo_bot_token.strip():
        return 0
    since = _now() - timedelta(days=7)
    ids = list(session.scalars(select(InvoiceRequest.id).outerjoin(SalesOrder, SalesOrder.id == InvoiceRequest.order_id).where(
        InvoiceRequest.notified_at.is_(None), InvoiceRequest.status == 'CHO_XUAT', InvoiceRequest.requested_at >= since,
        (InvoiceRequest.ticket_id.is_not(None) & (InvoiceRequest.requested_at < _now() - timedelta(minutes=2))) | (SalesOrder.status == 'DA_GIAO'))
        .order_by(InvoiceRequest.id).limit(20)))
    return sum(_send(session, i) for i in ids)


# ---------- Đợt 2: đơn bán (TUẤN duyệt mẫu 17/12/2026, M4) ----------

def for_order(session: Session, order_id: int) -> InvoiceRequest | None:
    return session.scalar(select(InvoiceRequest).where(InvoiceRequest.order_id == order_id))


def can_order(user: User) -> bool:
    return has_role(user, 'sales', 'finance')


def set_order(session: Session, user: User, order_id: int, need: bool, note: str = '') -> InvoiceRequest | None:
    """Tích / bỏ tích "Khách cần xuất hóa đơn" trên đơn bán đã chốt. Tin Zalo gửi khi đơn giao xong (vòng nhắc).
    Bỏ tích chỉ khi kế toán chưa xử lý: ghi Không xuất (không xóa dữ liệu)."""
    from .stock_docs import _transaction
    if not can_order(user):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh, kế toán hoặc giám đốc đánh dấu xuất hóa đơn cho đơn bán.', status=403)
    note = clean_note(note)
    with _transaction(session):
        order = session.get(SalesOrder, order_id, with_for_update=True)
        if order is None:
            raise BusinessError('NOT_FOUND', 'Không tìm thấy đơn bán.', status=404)
        if order.status in ('NHAP', 'DA_HUY'):
            raise BusinessError('BAD_STATUS', 'Chỉ đánh dấu xuất hóa đơn cho đơn đã chốt.', status=409)
        row = session.scalar(select(InvoiceRequest).where(InvoiceRequest.order_id == order_id).with_for_update())
        if need:
            if row is None:
                customer = session.get(Customer, order.customer_code)
                row = InvoiceRequest(order_id=order.id, customer_code=order.customer_code, note=note, requested_by=user.id,
                                     requested_at=_now(), is_test=bool(customer and customer.is_test))
                session.add(row)
                session.flush()
                audit.record(session, user, 'invoice_request.create', 'invoice_request', str(row.id), None,
                             dict(order=order.number, customer=order.customer_code, note=note))
            elif row.status == 'KHONG_XUAT' and row.reason == UNTICK:
                before = dict(status=row.status, note=row.note)
                row.status, row.reason, row.note, row.decided_by, row.decided_at = 'CHO_XUAT', '', note or row.note, None, None
                audit.record(session, user, 'invoice_request.retick', 'invoice_request', str(row.id), before, dict(status=row.status, note=row.note))
            elif row.status == 'CHO_XUAT' and note != row.note:
                before = dict(note=row.note)
                row.note = note
                audit.record(session, user, 'invoice_request.note', 'invoice_request', str(row.id), before, dict(note=note))
        elif row is not None and row.status == 'CHO_XUAT':
            before = dict(status=row.status)
            row.status, row.reason, row.decided_by, row.decided_at = 'KHONG_XUAT', UNTICK, user.id, _now()
            audit.record(session, user, 'invoice_request.untick', 'invoice_request', str(row.id), before, dict(status=row.status, reason=UNTICK))
        elif row is not None:
            raise BusinessError('BAD_STATUS', 'Kế toán đã xử lý hóa đơn của đơn này.', status=409)
    return row

def service_sla_now():
    from .service_sla import TZ
    return datetime.now(TZ)
