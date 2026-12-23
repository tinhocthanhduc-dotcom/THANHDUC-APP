"""Báo người lập khi có kết quả duyệt (TUẤN hỏi 23/12/2026).

Giám đốc (hoặc kế toán trong hạn mức) Duyệt / Từ chối ở bất kỳ trang nào (Chờ anh duyệt, trang gốc, API) thì người
lập đề nghị biết ngay: chuông trong app (kèm thông báo đẩy điện thoại có sẵn) và một tin Zalo.
Chỉ ĐỌC các bảng đề nghị có sẵn; mốc đã gửi Zalo ghi ở dispatch_zalo_sent (không bảng mới, không migration).
Người tự quyết đề nghị của chính mình thì không báo. Không đụng tiền/kho/quyền.
"""
from datetime import timedelta

from sqlalchemy import select

from .models import (AttendanceRequest, CashCorrection, CashDoc, DispatchZaloSent, FundCount, PendingDisposition, PendingItem,
                     Product, SalaryAdvance, SalesOrder, SalesRefund, ServiceExpense, ServiceTicket, StockDoc, User, ZaloChat)

MARK = 'kqd:'                       # mốc Zalo: kqd:<loại>:<id>
ZALO_WINDOW = timedelta(hours=2)    # chỉ báo Zalo quyết định trong 2 giờ gần nhất (mới bật không dồn tin cũ)
BELL_WINDOW = timedelta(days=3)     # chuông giữ 3 ngày như tạm ứng / chấm công
LIMIT = 50
# Tạm ứng và đơn chấm công đã có chuông riêng (notifications.ADVANCE/REQUEST): chỉ thêm Zalo.
BELL_SKIP = ('TAM_UNG', 'CHAM_CONG')
LABEL = {'HOAN_TIEN': 'Hoàn tiền khách', 'CHI_PHI': 'Chi phí phát sinh', 'TAM_UNG': 'Tạm ứng lương', 'CHAM_CONG': 'Đơn chấm công',
         'SUA_PHIEU': 'Sửa phiếu thu chi', 'KIEM_QUY': 'Kiểm quỹ', 'HUY_HANG': 'Hủy hàng', 'TRA_NCC': 'Trả hàng lỗi NCC',
         'KIEM_KE': 'Kiểm kê'}
ATTENDANCE = {'BO_SUNG': 'Sửa chấm công', 'NGHI': 'Xin nghỉ'}


def _money(n) -> str:
    return f'{int(n):,}'.replace(',', '.') + 'đ'


def _r(kind, ident, user_id, decider_id, ok, at, number, detail, amount, reason, link):
    return dict(kind=kind, id=ident, user_id=user_id, decider_id=decider_id, ok=ok, at=at, number=number or '',
                detail=(detail or '').strip(), amount=amount, reason=(reason or '').strip(), link=link, label=LABEL[kind])


def results(session, since, user_id: int | None = None) -> list[dict]:
    """Mọi đề nghị đã có kết quả từ `since`, người lập khác người quyết. user_id: chỉ của một người."""
    def mine(col):
        return col == user_id if user_id is not None else True
    out = []
    q = (select(SalesRefund, SalesOrder.number, SalesOrder.id).outerjoin(SalesOrder, SalesOrder.id == SalesRefund.order_id)
         .where(SalesRefund.status.in_(('DA_CHI', 'TU_CHOI')), SalesRefund.decided_at >= since, mine(SalesRefund.requested_by))
         .order_by(SalesRefund.id.desc()).limit(LIMIT))
    for x, ono, oid in session.execute(q):
        why = x.reason.split('\nTừ chối: ', 1)
        out.append(_r('HOAN_TIEN', x.id, x.requested_by, x.decided_by, x.status == 'DA_CHI', x.decided_at, x.number,
                      f'{ono} · {why[0]}' if ono else why[0], int(x.amount), why[1] if len(why) > 1 else '',
                      f'/don-ban/{oid}' if oid else '/viec-cua-toi'))
    q = (select(ServiceExpense, ServiceTicket.number, SalesOrder.number).outerjoin(ServiceTicket, ServiceTicket.id == ServiceExpense.ticket_id)
         .outerjoin(SalesOrder, SalesOrder.id == ServiceExpense.order_id)
         .where(ServiceExpense.status.in_(('DA_DUYET', 'TU_CHOI', 'DA_HOAN')), ServiceExpense.decided_at >= since,
                mine(ServiceExpense.technician_id))
         .order_by(ServiceExpense.id.desc()).limit(LIMIT))
    for x, tno, ono in session.execute(q):
        link = f'/dich-vu/{x.ticket_id}' if x.ticket_id else (f'/don-ban/{x.order_id}' if x.order_id else '/chi-phi-tho')
        out.append(_r('CHI_PHI', x.id, x.technician_id, x.decided_by, x.status != 'TU_CHOI', x.decided_at, tno or ono,
                      x.description, int(x.amount), x.decision_note if x.status == 'TU_CHOI' else '', link))
    for x in session.scalars(select(SalaryAdvance).where(SalaryAdvance.status.in_(('DA_DUYET', 'TU_CHOI', 'DA_CHI')),
                                                         SalaryAdvance.decided_at >= since, mine(SalaryAdvance.user_id))
                             .order_by(SalaryAdvance.id.desc()).limit(LIMIT)):
        out.append(_r('TAM_UNG', x.id, x.user_id, x.decided_by, x.status != 'TU_CHOI', x.decided_at, x.number, x.reason,
                      int(x.amount), x.decision_note if x.status == 'TU_CHOI' else '', '/tam-ung'))
    for x in session.scalars(select(AttendanceRequest).where(AttendanceRequest.status.in_(('DA_DUYET', 'TU_CHOI')),
                                                             AttendanceRequest.decided_at >= since, mine(AttendanceRequest.user_id))
                             .order_by(AttendanceRequest.id.desc()).limit(LIMIT)):
        out.append(_r('CHAM_CONG', x.id, x.user_id, x.decided_by, x.status == 'DA_DUYET', x.decided_at, x.number,
                      f'{ATTENDANCE.get(x.kind, x.kind)} · {x.reason}', None, x.decision_note if x.status == 'TU_CHOI' else '', '/cham-cong'))
    for x, doc in session.execute(select(CashCorrection, CashDoc).join(CashDoc, CashDoc.id == CashCorrection.doc_id)
                                  .where(CashCorrection.status.in_(('DA_DUYET', 'TU_CHOI')), CashCorrection.decided_at >= since,
                                         mine(CashCorrection.requested_by)).order_by(CashCorrection.id.desc()).limit(LIMIT)):
        ok = x.status == 'DA_DUYET'
        out.append(_r('SUA_PHIEU', x.id, x.requested_by, x.decided_by, ok, x.decided_at, doc.number, x.reason, int(x.new_amount),
                      '' if ok else x.decide_reason, f'/thu-chi/{x.new_doc_id if ok and x.new_doc_id else doc.id}'))
    for x in session.scalars(select(FundCount).where(FundCount.status.in_(('DA_GHI', 'TU_CHOI')), FundCount.decided_at >= since,
                                                     FundCount.decided_by.is_not(None), mine(FundCount.counted_by))
                             .order_by(FundCount.id.desc()).limit(LIMIT)):
        ok = x.status == 'DA_GHI'
        out.append(_r('KIEM_QUY', x.id, x.counted_by, x.decided_by, ok, x.decided_at, x.fund_code,
                      f"{'thiếu' if x.diff < 0 else 'thừa'} {_money(abs(x.diff))} · {x.note}", None, '' if ok else x.decide_reason,
                      f'/so-quy/{x.fund_code}'))
    for x, product in session.execute(select(PendingDisposition, Product.name).join(PendingItem, PendingItem.id == PendingDisposition.item_id)
                                      .join(Product, Product.code == PendingItem.product_code)
                                      .where(PendingDisposition.kind.in_(('HUY', 'TRA_NCC')), PendingDisposition.status.in_(('DA_GHI', 'TU_CHOI')),
                                             PendingDisposition.decided_at >= since, mine(PendingDisposition.requested_by))
                                      .order_by(PendingDisposition.id.desc()).limit(LIMIT)):
        ok = x.status == 'DA_GHI'
        out.append(_r('HUY_HANG' if x.kind == 'HUY' else 'TRA_NCC', x.id, x.requested_by, x.decided_by, ok, x.decided_at, x.number,
                      f'{product} · SL {x.qty}', None, '' if ok else x.decision_note, '/cho-xu-ly'))
    for x in session.scalars(select(StockDoc).where(StockDoc.kind == 'KK', StockDoc.status == 'DA_GHI', StockDoc.posted_at >= since,
                                                    mine(StockDoc.created_by)).order_by(StockDoc.id.desc()).limit(LIMIT)):
        out.append(_r('KIEM_KE', x.id, x.created_by, x.posted_by, True, x.posted_at, x.number, f'Kho {x.warehouse_code}', None, '',
                      f'/phieu-kho/{x.id}'))
    return [r for r in out if r['user_id'] and r['decider_id'] and r['user_id'] != r['decider_id']]


def title(r) -> str:
    return f"{r['label']} {'đã được duyệt' if r['ok'] else 'bị từ chối'}"


def bell_text(r) -> str:
    parts = [r['number'], _money(r['amount']) if r['amount'] else '', r['reason'] and f"Lý do: {r['reason']}"]
    return ' · '.join(p for p in parts if p)[:200]


def bell_items(session, user, now) -> list[dict]:
    """Chuông trong app cho người lập (notifications.items gọi)."""
    rows = results(session, now - BELL_WINDOW, user.id)
    return [dict(key=f"kqd_{r['kind'].lower()}", id=r['id'], title=title(r), text=bell_text(r), link=r['link'])
            for r in rows if r['kind'] not in BELL_SKIP]


def zalo_text(r, decider: str, base: str, tho: bool) -> str:
    link = r['link']
    if tho and link.startswith('/dich-vu/'):
        link = '/tho/phieu/' + link.split('/')[2]  # thợ mở thẳng màn thợ
    head = f"{'ĐÃ DUYỆT' if r['ok'] else 'BỊ TỪ CHỐI'}: {r['label']}" + (f" {r['number']}" if r['number'] else '')
    lines = [head]
    if r['detail']:
        lines.append(r['detail'][:200])
    if r['amount']:
        lines.append(f"Số tiền: {_money(r['amount'])}")
    if not r['ok'] and r['reason']:
        lines.append(f"Lý do: {r['reason'][:300]}")
    lines.append(f'Người quyết: {decider}')
    lines.append(f'Xem: {base}{link}')
    return '\n'.join(lines)


def run_once(session, now=None, sender=None) -> int:
    """Vòng nhắc mỗi phút (dispatch_alerts._loop): mỗi kết quả mới một tin Zalo cho người lập, gửi một lần."""
    from .config import get_settings
    from .dispatch_alerts import base_url
    from .my_work import _now
    s = get_settings()
    if not s.zalo_bot_token.strip() or not s.approval_result_zalo:
        return 0
    now = now or _now()
    rows = results(session, now - ZALO_WINDOW)
    if not rows:
        return 0
    if sender is None:
        from . import zalo_bot
        sender = zalo_bot.send_text
    users = {u.id: u for u in session.scalars(select(User).where(User.id.in_({r['user_id'] for r in rows} | {r['decider_id'] for r in rows})))}
    sent, base = 0, base_url()
    for r in sorted(rows, key=lambda r: r['at']):
        mark, who = f"{MARK}{r['kind']}:{r['id']}", users.get(r['user_id'])
        if who is None or not who.active or session.get(DispatchZaloSent, (mark, who.id)) is not None:
            continue
        chat = session.scalar(select(ZaloChat).where(ZaloChat.user_id == who.id, ZaloChat.chat_type == 'PRIVATE').order_by(ZaloChat.id).limit(1))
        if chat is None:
            continue
        decider = users.get(r['decider_id'])
        tho = 'technician' in who.roles and 'director' not in who.roles and 'dispatcher' not in who.roles
        body = zalo_text(r, decider.full_name if decider else '', base, tho)
        # Ghi mốc trước rồi mới gửi: gửi lỗi không gửi lại (tránh 2 tin), lỗi hiện ở Tin nhắn Zalo.
        mark_row = DispatchZaloSent(mark=mark, user_id=who.id)
        session.add(mark_row)
        session.commit()
        msg = sender(session, chat, body, None, 'thong_bao')
        mark_row.message_id = getattr(msg, 'id', None)
        session.commit()
        sent += 1
    return sent
