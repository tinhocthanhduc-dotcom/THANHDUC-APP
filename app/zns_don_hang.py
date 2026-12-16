"""ZNS "Xác nhận tạo đơn hàng thành công" (TUẤN 16/12/2026, mẫu Zalo 684279 đã duyệt): app tự gửi khi đơn chốt.

Tin giao dịch, nội dung lấy đúng số liệu đơn (mã đơn, ngày, tổng tiền gồm VAT), không cần duyệt từng tin. Anh bật/tắt ở
Office AI ONE (Khách hàng › Tin gửi đi, loại "Xác nhận đơn hàng") khi đã nối ONE; để trống Template ID ở trang Zalo OA là tắt.

- Đơn được gửi: đã chốt (DA_CHOT / GIAO_MOT_PHAN / DA_GIAO) trong LOOK_BACK giờ qua, khách thật đang dùng, có số di động.
  Đơn bán tại quầy bỏ qua trừ khi TD_ZNS_DON_TAI_QUAY=true (khách đang đứng ở cửa hàng).
- Mỗi đơn tối đa 1 tin (bảng zns_order_confirms, order_id duy nhất). Ghi dòng CHO trước, giành CHO→DANG rồi mới gửi:
  hai luồng không gửi trùng; tin kẹt DANG (app tắt giữa chừng) không gửi lại (có thể khách đã nhận).
- Khách đã báo không nhận (zns_blocks) hoặc đã nhắn bot "ngừng nhận" → BO, không gửi. Không tính vào luật 7 ngày của tin
  chăm sóc (đây là tin giao dịch).
- Chỉ gửi SEND_HOURS (8:00–20:00); đơn chốt ngoài giờ gửi sáng hôm sau nếu còn trong LOOK_BACK.
- Lỗi token / hết tiền ví / mẫu chưa duyệt (STOP_ERRORS): trả tin về CHO, dừng lượt, lượt sau thử lại. Lỗi riêng một số → LOI.
- Đã nối ONE thì báo từng tin vào nhật ký Tin gửi đi (POST /ext/v1/sent-log), chỉ mã khách, không nội dung.
"""
import logging
import secrets
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import one_switches
from . import zalo_oa as zoa
from .config import get_settings
from .errors import BusinessError
from .models import Customer, SalesOrder, ZnsBlock, ZnsOrderConfirm
from .service_sla import TZ

log = logging.getLogger(__name__)
ONE_KIND = 'zns_order_confirm'
LOOK_BACK = timedelta(hours=24)
CONFIRMED = ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')
PER_PASS = 30
STATUS = {'CHO': 'Chờ gửi', 'DANG': 'Đang gửi', 'DA_GUI': 'Đã gửi', 'LOI': 'Lỗi', 'BO': 'Không gửi'}


def template(session: Session) -> str:
    return zoa.config(session).template_don_hang or ''


def _due_orders(session: Session, now: datetime) -> list[SalesOrder]:
    stmt = (select(SalesOrder).join(Customer, Customer.code == SalesOrder.customer_code)
            .where(SalesOrder.status.in_(CONFIRMED), SalesOrder.confirmed_at >= now - LOOK_BACK,
                   Customer.is_test.is_(False), Customer.status == 'DANG_DUNG',
                   ~select(ZnsOrderConfirm.id).where(ZnsOrderConfirm.order_id == SalesOrder.id).exists())
            .order_by(SalesOrder.confirmed_at, SalesOrder.id).limit(PER_PASS))
    if not get_settings().zns_don_tai_quay:
        stmt = stmt.where(SalesOrder.fulfillment != 'TAI_QUAY')
    return list(session.scalars(stmt))


def params(order: SalesOrder, customer: Customer) -> dict:
    day = (order.confirmed_at or order.created_at).astimezone(TZ).date()
    return dict(customer_name=zoa._name(customer), ma_don=order.number, ngay_dat=zoa._d(day), tong_tien=str(int(order.total or 0)))


def _log(logged: list, row: ZnsOrderConfirm, status: str, reason: str | None = None) -> None:
    logged.append(one_switches.item(f'zns-don-{row.id}', ONE_KIND, 'zns', status, customer_code=row.customer_code, reason=reason))


def queue(session: Session, now: datetime) -> list[int]:
    """Ghi dòng cho các đơn mới chốt. Trả id các dòng CHO (BO ngay khi không gửi được)."""
    orders = _due_orders(session, now)
    if not orders:
        return []
    codes = sorted({o.customer_code for o in orders})
    customers = {c.code: c for c in session.scalars(select(Customer).where(Customer.code.in_(codes)))}
    phones = zoa._phones(session, codes)
    blocked, opted = zoa._blocked(session, codes)
    ids, logged = [], []
    for o in orders:
        phone = phones.get(o.customer_code) or ''
        row = ZnsOrderConfirm(order_id=o.id, customer_code=o.customer_code, phone=phone, params=params(o, customers[o.customer_code]),
                              tracking_id=f'td-don-{o.id}-{secrets.token_hex(6)}')
        if not phone:
            row.status, row.error = 'BO', 'Khách không có số di động dùng Zalo.'
        elif zoa.zalo_phone(phone) in blocked or phone in blocked or o.customer_code in opted:
            row.status, row.error = 'BO', 'Khách đã báo không nhận tin.'
        session.add(row)
        session.flush()
        if row.status == 'CHO':
            ids.append(row.id)
        else:
            _log(logged, row, 'blocked', 'no_phone' if not phone else 'opt_out')
    session.commit()
    one_switches.report(logged)
    return ids


def run_once(session: Session, now: datetime | None = None, sender=None) -> int:
    """Vòng nền (dispatch_alerts): lập và gửi tin xác nhận đơn. Trả số tin đã gửi."""
    tid = template(session)
    if not tid:
        return 0
    now = now or zoa._now()
    if not zoa.in_hours(now):
        return 0
    if not one_switches.allowed(ONE_KIND, now):
        return 0
    if zoa.state(zoa.config(session)) != 'DA_KET_NOI':
        return 0  # chưa kết nối OA hoặc mất kết nối: giám đốc bấm Kết nối lại
    queue(session, now)
    ids = list(session.scalars(select(ZnsOrderConfirm.id).where(ZnsOrderConfirm.status == 'CHO').order_by(ZnsOrderConfirm.id).limit(PER_PASS)))
    if not ids:
        return 0
    sender = sender or zoa.send_one
    want = zoa.template_params(session, tid) or list(zoa.PARAMS['DON_HANG'])
    sent, logged = 0, []
    for rid in ids:
        claimed = session.execute(update(ZnsOrderConfirm).where(ZnsOrderConfirm.id == rid, ZnsOrderConfirm.status == 'CHO')
                                  .values(status='DANG')).rowcount
        session.commit()
        if not claimed:
            continue
        row = session.get(ZnsOrderConfirm, rid)
        session.refresh(row)
        if session.get(ZnsBlock, row.phone) is not None:
            row.status, row.error = 'BO', 'Khách đã báo không nhận tin.'
            session.commit()
            _log(logged, row, 'blocked', 'opt_out')
            continue
        data, missing = zoa.fit_params(want, row.params)
        if missing:
            row.status = 'CHO'
            session.commit()
            log.warning('zns xác nhận đơn: mẫu cần tham số %s app chưa có', ','.join(missing))
            break
        try:
            token = zoa.access_token(session)
        except BusinessError as exc:
            row.status = 'CHO'
            session.commit()
            log.warning('zns xác nhận đơn: %s', exc.message)
            break
        out = SimpleNamespace(id=row.id, phone=row.phone, params=data, tracking_id=row.tracking_id, customer_code=row.customer_code)
        ok, info, code = sender(token, out, tid)
        if ok:
            row.status, row.msg_id, row.sent_at, row.error = 'DA_GUI', info[:64], zoa._now(), ''
            sent += 1
            _log(logged, row, 'sent')
        elif code in zoa.STOP_ERRORS:
            row.status, row.error = 'CHO', info
            session.commit()
            log.warning('zns xác nhận đơn dừng: %s', info)
            break
        else:
            row.status, row.error = 'LOI', info
            _log(logged, row, 'failed', 'zalo_error')
        session.commit()
    one_switches.report(logged)
    return sent
