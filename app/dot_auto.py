"""Dot tự chốt đơn bán + tự giao việc sau khi chốt (TUẤN 05/12/2026, đợt triển khai Zalo).

Hai công tắc riêng, mặc định tắt, giám đốc bật từng cái (không nằm trong "Bật tất cả vận hành"):
- ban_hang.tu_chot: Dot chốt đơn bán NHÁP khi khách đồng ý rõ trong một tin Zalo đã lưu ở app.
- phan_cong.tu_giao: sau khi đơn / phiếu đã lưu, Dot giao người theo gợi ý điều phối sẵn có. Cần thêm quyền giao/đổi thợ
  (phan_cong.giao), để tắt tự giao không ảnh hưởng thao tác giao tay.

Tự chốt chỉ chạy khi: tin là tin KHÁCH gửi (chiều vào), hội thoại đã gắn đúng mã khách của đơn, tin đến sau khi đơn lập
(đã gửi báo giá không phải là đồng ý), lời khách đồng ý rõ, không xin giảm giá / công nợ / khiếu nại, đúng mặt hàng và số
lượng, đúng cách nhận hàng, tổng tiền gồm VAT tính lại ngay lúc chốt khớp số khách đồng ý, đủ tồn khả dụng, không vượt hạn
mức công nợ. Thiếu một điều kiện: KHÔNG chốt, chuyển người xử lý (dừng máy ở hội thoại đó, ghi lý do).
Mỗi tin khách chỉ được xét một lần (khóa 'dot-chot:<id tin>' trong nhật ký cổng Zalo): tin lặp không chốt thêm, không
giao thêm. Mọi quyết định ghi nhật ký (audit + nhật ký cổng Zalo). Không nhắn khách, không hứa giờ.
"""
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from . import audit, delivery_claim, dot, sales_orders, service_self_claim, service_suggest, service_tickets, zalo_cong
from .errors import BusinessError
from .models import AiKey, SalesOrder, ServiceTicket, ZaloAutoAction, ZaloChat, ZaloMessage
from .stock_reservations import available
from .text import fold

AGREE = ('dong y', 'chot', 'ok', 'oke', 'okay', 'lay', 'dat hang', 'xac nhan', 'giao di', 'gui di', 'giao hang', 'mua',
         'duoc', 'nhat tri')
HEDGE = ('de xem', 'de em xem', 'de anh xem', 'de chi xem', 'suy nghi', 'can nhac', 'tinh sau', 'de sau', 'bao sau',
         'hoi lai', 'xem lai', 'co le', 'chac la', 'chua chac', 'chua', 'khong', 'ko', 'k lay', 'thoi', 'khoan', 'doi',
         'neu', 'hay la', 'hoac')
HANDOFF = 'CHUYEN_NGUOI'


def _words(text: str) -> str:
    return zalo_cong._norm(text)


def unclear_reason(text: str) -> str:
    """'' nếu lời khách là đồng ý rõ; không thì lý do phải chuyển người."""
    reason = zalo_cong.handoff_reason(text)
    if reason:
        return reason
    t = _words(text)
    if '?' in (text or '') or zalo_cong._has(t, HEDGE):
        return 'Khách trả lời chưa rõ'
    if not zalo_cong._has(t, AGREE):
        return 'Chưa thấy lời đồng ý rõ'
    return ''


# ---------- Tự chốt đơn ----------

class AgreedLine(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ma_hang: str | None = Field(default=None, max_length=16)
    mo_ta: str | None = Field(default=None, max_length=500)
    so_luong: Decimal = Field(gt=0, le=100000)


class AutoConfirmIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    phien_ban: int = Field(strict=True, ge=1)
    ma_tin_zalo: int = Field(strict=True, ge=1)  # id tin khách trong app (Hộp thư Zalo), không phải id phía Zalo
    mat_hang: list[AgreedLine] = Field(min_length=1, max_length=50)
    tong_cong_gom_vat: int = Field(strict=True, ge=0)
    cach_nhan: Literal['TAI_QUAY', 'KHACH_LAY_SAU', 'THO_GIAO', 'VAN_CHUYEN']


def _line_key(product_code, description) -> str:
    return ('ma:' + product_code.strip().upper()) if product_code else ('mo_ta:' + fold(description or '').strip().lower())


def _same_items(order, agreed) -> bool:
    want, have = defaultdict(Decimal), defaultdict(Decimal)
    for x in agreed:
        want[_line_key(x.ma_hang, x.mo_ta)] += Decimal(x.so_luong)
    for line in order.lines:
        have[_line_key(line.product_code, line.description)] += Decimal(line.qty)
    return dict(want) == dict(have)


def _short_stock(session, order) -> list[str]:
    need = defaultdict(Decimal)
    for line in order.lines:
        if line.kind == 'HANG' and line.product_code and line.warehouse_code:
            need[(line.warehouse_code, line.product_code)] += Decimal(line.qty)
    return sorted(f'{code} (kho {wh})' for (wh, code), qty in need.items() if available(session, wh, code) < qty)


def _zalo_mark(session, chat, msg_id, task, decision, reason, key) -> bool:
    """Ghi nhật ký cổng Zalo trong transaction đang chạy. key trùng (tin đã xét) thì trả False."""
    stmt = insert(ZaloAutoAction).values(chat_pk=chat.id, message_id=msg_id, task=task, decision=decision,
                                         reason=(reason or '')[:300], key=key)
    if key:
        stmt = stmt.on_conflict_do_nothing(index_elements=['key'])
    return session.execute(stmt.returning(ZaloAutoAction.id)).scalar_one_or_none() is not None


def _handoff(session, chat, reason):
    """Chuyển người: máy dừng ở hội thoại này tới khi nhân viên trả lại (như cổng Zalo chuyển người)."""
    if chat is not None and zalo_cong.customer_chat(chat) and not chat.ai_hold:
        chat.ai_hold, chat.ai_pause_reason, chat.ai_paused_by = True, ('Dot chuyển: ' + reason)[:200], None


def _decide(session, actor, order, body, msg, chat):
    """Trả (ket_qua, ly_do). Chỉ chốt khi mọi điều kiện đều đúng; lỗi nghiệp vụ lúc chốt cũng là chuyển người."""
    if order.status != 'NHAP':
        return 'DA_XU_LY', f'Đơn {order.number} không còn ở Nháp ({order.status}), không chốt lại.'
    if order.version != body.phien_ban:
        return HANDOFF, 'Đơn đã thay đổi sau khi gửi khách'
    if not chat.customer_code or chat.customer_code != order.customer_code:
        return HANDOFF, 'Không xác minh được khách (hội thoại chưa gắn đúng mã khách của đơn)'
    if chat.ai_hold:
        return HANDOFF, 'Đang có người xử lý hội thoại này'
    if msg.message_at < order.created_at:
        return HANDOFF, 'Tin đồng ý có trước khi lập đơn'
    reason = unclear_reason(msg.text)
    if reason:
        return HANDOFF, reason
    if body.cach_nhan != order.fulfillment:
        return HANDOFF, 'Điều kiện giao khác đơn'
    if not _same_items(order, body.mat_hang):
        return HANDOFF, 'Mặt hàng hoặc số lượng khác đơn'
    short = _short_stock(session, order)
    if short:
        return HANDOFF, 'Hết tồn khả dụng: ' + ', '.join(short)
    nested = session.begin_nested()
    try:
        sales_orders.confirm_in_tx(session, actor, order.id, order.version)
        session.flush()
    except BusinessError as exc:
        nested.rollback()
        return HANDOFF, 'Không chốt được: ' + exc.message
    if int(order.total) != body.tong_cong_gom_vat:
        nested.rollback()
        return HANDOFF, 'Giá đã thay đổi: tổng gồm VAT lúc chốt khác số khách đồng ý'
    if order.credit_override_by is not None:
        nested.rollback()
        return HANDOFF, 'Vượt hạn mức công nợ'
    nested.commit()
    return 'DA_CHOT', f'Khách đồng ý rõ, đã chốt {order.number}'


def auto_confirm(session, key: AiKey, rid: str, order_id: int, body: AutoConfirmIn) -> dict:
    def work(actor):
        msg = session.get(ZaloMessage, body.ma_tin_zalo)
        if msg is None or msg.direction != 'IN' or msg.kind != 'text':
            raise BusinessError('BAD_MESSAGE', 'ma_tin_zalo phải là tin chữ khách gửi đã lưu trong Hộp thư Zalo.', status=409)
        chat = session.get(ZaloChat, msg.chat_pk, with_for_update=True)
        if not zalo_cong.customer_chat(chat):
            raise BusinessError('BAD_MESSAGE', 'Tin không thuộc hội thoại riêng của khách.', status=409)
        order = sales_orders._load(session, order_id, lock=True)
        if not _zalo_mark(session, chat, msg.id, 'dot_tu_chot', 'BO_QUA', 'Đang xét', f'dot-chot:{msg.id}'):
            ket_qua, ly_do = 'TIN_LAP', 'Tin này đã được xét trước đó, không chốt thêm'
        else:
            ket_qua, ly_do = _decide(session, actor, order, body, msg, chat)
            decision = {'DA_CHOT': 'TU_CHOT', HANDOFF: 'CHUYEN_NGUOI'}.get(ket_qua, 'BO_QUA')
            session.execute(ZaloAutoAction.__table__.update().where(ZaloAutoAction.key == f'dot-chot:{msg.id}')
                            .values(decision=decision, reason=f'{order.number}: {ly_do}'[:300]))
            if ket_qua == HANDOFF:
                _handoff(session, chat, ly_do)
        audit.record(session, actor, 'dot.tu_chot.quyet_dinh', 'sales_order', str(order.id), None,
                     dict(ket_qua=ket_qua, ly_do=ly_do, ma_tin_zalo=msg.id, request_id=rid, key=key.prefix))
        return 'sales_order', order.id, dict(ket_qua=ket_qua, ly_do=ly_do, ma_phieu=order.number, trang_thai=order.status,
                                             phien_ban=order.version, tong_cong=int(order.total))
    return dot.run_once(session, key, rid, 'ban_hang.tu_chot', dict(body.model_dump(mode='json'), don_id=order_id), work)


# ---------- Tự giao việc ----------

QUEUE = 'HANG_CHO'
QUEUE_NOTE = 'Chưa có người phù hợp: việc nằm ở hàng chờ điều phối / thợ tự nhận. Không hứa giờ với khách.'


def tu_giao_on(session) -> bool:
    return dot.is_enabled(session, 'phan_cong.tu_giao') and dot.is_enabled(session, 'phan_cong.giao')


def _room(session, user_id) -> bool:
    return service_self_claim.open_jobs(session, user_id) < service_self_claim.max_open()


def _on_shift(tech, now) -> bool:
    """Trong giờ làm thì phải đã chấm công vào ca; nghỉ phép hôm nay thì không giao."""
    from .config import get_settings
    if tech.on_leave:
        return False
    s = get_settings()
    in_hours = s.work_start <= now.astimezone(service_suggest.TZ).time() <= s.work_end
    return tech.clocked_in or not in_hours


def _pick(session, rows, techs, now, ticket=None):
    for row in rows:
        tech = techs.get(row['id'])
        if row.get('blocked') or tech is None or not _on_shift(tech, now) or not _room(session, row['id']):
            continue
        if ticket is not None and service_suggest._clash(tech, ticket):
            continue
        return row
    return None


def _pick_for_order(session, order):
    now = service_suggest._now()
    techs = {x.user.id: x for x in service_suggest.load_techs(session, now)}
    rows = delivery_claim.rank_orders(session, [order], now, techs=list(techs.values())).get(order.id, [])
    return _pick(session, rows, techs, now)


def _pick_for_ticket(session, ticket):
    now = service_suggest._now()
    techs = {x.user.id: x for x in service_suggest.load_techs(session, now)}
    rows = service_suggest.rank_many(session, [ticket], now, techs=list(techs.values())).get(ticket.id, [])
    return _pick(session, rows, techs, now, ticket)


def _assign_order(session, actor, order):
    if order.status not in delivery_claim.OPEN_ORDER:
        return 'BO_QUA', f'Đơn {order.number} chưa chốt hoặc đã giao xong', None
    if order.fulfillment != 'THO_GIAO':
        return 'BO_QUA', 'Đơn không cần người giao (khách lấy / gửi vận chuyển)', None
    if order.delivery_assignee_id is not None:
        return 'BO_QUA', 'Đơn đã có người giao', None
    if order.service_ticket_id is not None:
        t = session.get(ServiceTicket, order.service_ticket_id)
        if t is not None and t.status in service_tickets.OPEN:
            return 'BO_QUA', f'Đơn đi theo phiếu {t.number}', None
    row = _pick_for_order(session, order)
    if row is None:
        return QUEUE, QUEUE_NOTE, None
    delivery_claim._give(session, actor, order, row['id'], 'Dot tự giao theo gợi ý')
    return 'DA_GIAO', f"Giao {order.number} cho {row['name']}", row


def _assign_ticket(session, actor, t):
    if t.status != 'MOI' or t.assignee_id is not None:
        return 'BO_QUA', f'Phiếu {t.number} đã có thợ hoặc không còn mới', None
    row = _pick_for_ticket(session, t)
    if row is None:
        return QUEUE, QUEUE_NOTE, None
    service_tickets.assign_in_tx(session, actor, t.id, row['id'], t.version, 'Dot tự giao theo gợi ý')
    return 'DA_GIAO', f"Giao {t.number} cho {row['name']}", row


def auto_assign(session, key: AiKey, rid: str, kind: str, ident, ma_tin_zalo: int | None = None) -> dict:
    """kind 'DON_BAN' (ident = id đơn) hoặc 'PHIEU_DV' (ident = số phiếu). Chạy trong transaction riêng, sau khi đơn /
    phiếu đã lưu xong."""
    dot.require(session, 'phan_cong.giao')

    def work(actor):
        if kind == 'DON_BAN':
            row = session.scalar(select(SalesOrder).where(SalesOrder.id == int(ident)).with_for_update()
                                 .execution_options(populate_existing=True))
            if row is None:
                raise BusinessError('NOT_FOUND', 'Không tìm thấy đơn bán.', status=404)
            ket_qua, ly_do, pick = _assign_order(session, actor, row)
            entity = 'sales_order'
        else:
            row = session.scalar(select(ServiceTicket).where(ServiceTicket.number == str(ident)).with_for_update()
                                 .execution_options(populate_existing=True))
            if row is None:
                raise BusinessError('NOT_FOUND', 'Không tìm thấy phiếu dịch vụ.', status=404)
            ket_qua, ly_do, pick = _assign_ticket(session, actor, row)
            entity = 'service_ticket'
        msg = session.get(ZaloMessage, ma_tin_zalo) if ma_tin_zalo else None
        chat = session.get(ZaloChat, msg.chat_pk) if msg is not None else None
        if chat is not None and zalo_cong.customer_chat(chat):
            _zalo_mark(session, chat, msg.id, 'dot_tu_giao', 'TU_GIAO' if ket_qua == 'DA_GIAO' else 'BO_QUA',
                       f'{row.number}: {ly_do}', f'dot-giao:{entity}:{row.id}')
        audit.record(session, actor, 'dot.tu_giao.quyet_dinh', entity, str(row.id), None,
                     dict(ket_qua=ket_qua, ly_do=ly_do, nguoi=pick['id'] if pick else None, request_id=rid, key=key.prefix))
        return entity, row.id, dict(ket_qua=ket_qua, ly_do=ly_do, ma_phieu=row.number, nguoi=pick['name'] if pick else None,
                                    hen_gio=None)
    return dot.run_once(session, key, rid, 'phan_cong.tu_giao', dict(loai=kind, id=str(ident), ma_tin_zalo=ma_tin_zalo), work)


def follow_rid(rid: str) -> str:
    """Mã chống trùng cho bước tự giao nối sau một yêu cầu (gửi lại yêu cầu gốc thì bước sau cũng lặp lại đúng)."""
    return rid[:56] + ':tu-giao'
