"""Chứng từ còn dở mang thuế suất khác Thuế VAT mặc định (TUẤN duyệt 23/12/2026, đổi VAT 8% → 10% từ 01/01/2027).

Thuế suất tính theo ngày xuất hóa đơn (giao hàng / làm xong dịch vụ), nên việc nhận tháng 12 mà làm xong tháng 1 phải
tính thuế mới. TUẤN chọn: giữ giá chưa VAT, tính lại tiền thuế.

- Phiếu dịch vụ chưa hoàn thành (chưa khóa giá): nút "Cập nhật VAT" đổi thuế suất mọi dòng có thuế (≠ 0) sang thuế mới,
  giữ tiền chưa VAT (amount), VAT = làm tròn(amount × thuế mới). Không đổi kho, không bỏ duyệt báo giá xưởng
  (khách đã được báo "thuế GTGT theo thời điểm xuất hóa đơn"). Ghi lịch sử phiếu + nhật ký.
- Báo giá bán, đơn bán, đơn mua còn dở: chỉ liệt kê để người phụ trách mở chứng từ sửa (tiền đơn bán/đơn mua có giảm giá,
  giá gồm VAT, giao/nhận từng phần nên không tự đổi hàng loạt).
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import audit
from .errors import BusinessError
from .models import PurchaseOrder, Quote, SalesOrder, ServiceStep, ServiceTicket, User
from .vat import current

TICKET_OPEN = ('MOI', 'DA_GIAO', 'DA_NHAN', 'DA_HEN', 'DANG_LAM', 'CHO_LINH_KIEN', 'TAM_DUNG')
ROLES = ('director', 'finance')


def require(user: User):
    if not set(user.roles or []) & set(ROLES):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc hoặc kế toán xem và cập nhật thuế chứng từ.', status=403)


def _old(lines, rate: int) -> list[int]:
    return sorted({int(x.vat_rate) for x in lines if x.vat_rate and int(x.vat_rate) != rate})


def pending(session: Session, user: User) -> dict:
    require(user)
    rate = current(session)
    out = dict(rate=rate, tickets=[], quotes=[], orders=[], purchases=[])
    for t in session.scalars(select(ServiceTicket).options(selectinload(ServiceTicket.lines))
                             .where(ServiceTicket.status.in_(TICKET_OPEN), ServiceTicket.priced_at.is_(None))
                             .order_by(ServiceTicket.id)):
        old = _old(t.lines, rate)
        if old:
            out['tickets'].append(dict(row=t, old=old, money=sum(x.amount + x.vat_amount for x in t.lines)))
    for q in session.scalars(select(Quote).options(selectinload(Quote.lines)).where(Quote.status.in_(('NHAP', 'DA_GUI', 'CHAP_NHAN')))
                             .order_by(Quote.id)):
        old = _old(q.lines, rate)
        if old:
            out['quotes'].append(dict(row=q, old=old, href=f'/bao-gia/{q.id}'))
    for o in session.scalars(select(SalesOrder).options(selectinload(SalesOrder.lines))
                             .where(SalesOrder.status.in_(('NHAP', 'DA_CHOT', 'GIAO_MOT_PHAN'))).order_by(SalesOrder.id)):
        old = _old(o.lines, rate)
        if old:
            out['orders'].append(dict(row=o, old=old, href=f'/don-ban/{o.id}'))
    for p in session.scalars(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines))
                             .where(PurchaseOrder.status.in_(('NHAP', 'DA_DAT', 'NHAN_MOT_PHAN'))).order_by(PurchaseOrder.id)):
        old = _old(p.lines, rate)
        if old:
            out['purchases'].append(dict(row=p, old=old, href=f'/don-mua/{p.id}'))
    out['count'] = sum(len(out[k]) for k in ('tickets', 'quotes', 'orders', 'purchases'))
    return out


def count(session: Session) -> int:
    """Số chứng từ còn dở mang thuế cũ (cho ô nhắc trên Thiết lập tài chính), không kiểm quyền."""
    rate = current(session)
    n = 0
    for model, statuses, extra in ((ServiceTicket, TICKET_OPEN, ServiceTicket.priced_at.is_(None)),
                                   (Quote, ('NHAP', 'DA_GUI', 'CHAP_NHAN'), None),
                                   (SalesOrder, ('NHAP', 'DA_CHOT', 'GIAO_MOT_PHAN'), None),
                                   (PurchaseOrder, ('NHAP', 'DA_DAT', 'NHAN_MOT_PHAN'), None)):
        stmt = select(model).options(selectinload(model.lines)).where(model.status.in_(statuses))
        if extra is not None:
            stmt = stmt.where(extra)
        n += sum(1 for r in session.scalars(stmt) if _old(r.lines, rate))
    return n


def update_ticket(session: Session, user: User, ticket_id: int, version) -> ServiceTicket:
    """Đổi thuế dòng phiếu dịch vụ chưa hoàn thành sang Thuế VAT mặc định, giữ tiền chưa VAT."""
    from .service_charges import _round
    from .service_tickets import snapshot
    from .stock_docs import _transaction
    require(user)
    with _transaction(session):
        t = session.scalars(select(ServiceTicket).where(ServiceTicket.id == ticket_id).with_for_update()
                            .execution_options(populate_existing=True)).first()
        if t is None:
            raise BusinessError('NOT_FOUND', 'Không tìm thấy phiếu dịch vụ.', status=404)
        if not isinstance(version, int) or t.version != version:
            raise BusinessError('VERSION_CONFLICT', 'Người khác vừa cập nhật phiếu, hãy tải lại.', {'current': t.version}, status=409)
        if t.status not in TICKET_OPEN or t.priced_at is not None:
            raise BusinessError('BAD_STATUS', f'{t.number} đã hoàn thành hoặc đã đóng: thuế giữ theo ngày hoàn thành.', status=409)
        rate = current(session)
        old = _old(t.lines, rate)
        if not old:
            raise BusinessError('NOTHING', f'{t.number} đã đúng thuế VAT {rate}%.', status=409)
        before = snapshot(t)
        before['lines'] = [dict(line_no=x.line_no, vat_rate=x.vat_rate, amount=x.amount, vat_amount=x.vat_amount) for x in t.lines]
        changed = []
        for x in t.lines:
            if x.vat_rate and int(x.vat_rate) != rate:
                new_vat = _round(Decimal(x.amount) * rate / 100)
                changed.append(dict(line_no=x.line_no, vat_rate=[x.vat_rate, rate], vat_amount=[x.vat_amount, new_vat]))
                x.vat_rate, x.vat_amount = rate, new_vat
        t.version += 1
        note = f"Cập nhật thuế VAT {', '.join(f'{r}%' for r in old)} → {rate}% (giữ giá chưa VAT)"
        session.add(ServiceStep(ticket_id=t.id, action='vat_update', from_status=t.status, to_status=t.status,
                                actor_id=user.id, assignee_id=t.assignee_id, note=note))
        session.flush()
        audit.record(session, user, 'service_ticket.vat_update', 'service_ticket', str(t.id), before, dict(lines=changed, rate=rate))
    return t
