"""ZNS tự gửi theo sự kiện (TUẤN duyệt mẫu 16/12/2026): 3 mẫu Zalo đã duyệt, mỗi mẫu một công tắc, mặc định tắt.

- DON_HANG  (mẫu 684279, 300đ): đơn bán vừa chốt → tên khách, số đơn, tên hàng, tổng tiền gồm VAT.
- SUA_XONG  (mẫu 684280, 300đ): phiếu máy ở xưởng chuyển "Sửa xong, chờ trả máy" → tên khách, mã phiếu, tên máy, ngày xong.
- HOI_THAM  (mẫu 684281, 800đ): từ 9:00, phiếu sửa (trừ Mực định kỳ) hoàn thành 2–3 ngày trước → như đợt Hỏi thăm sẵn có.

Không móc vào luồng chốt đơn/đóng phiếu: vòng nền mỗi phút ĐỌC dữ liệu đã lưu, xếp tin vào zns_messages (batch_id trống), rồi
gửi trong giờ SEND_HOURS. Nhờ vậy Zalo lỗi không bao giờ chặn chốt đơn hay phiếu. Chỉ xét việc xảy ra sau lúc bật công tắc.
Mỗi đơn/phiếu tối đa một tin mỗi loại (chỉ mục duy nhất). Khách thử/ngừng dùng/không có di động/đã chặn/"ngừng nhận" → ghi
Bỏ qua kèm lý do. Lỗi token/ví/mẫu → dừng tự gửi (auto_paused), nhắn giám đốc qua Zalo Bot một lần, tin giữ nguyên chờ Gửi tiếp.
"""
import logging
import secrets
import threading
import time as clock
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit, one_switches
from . import zalo_oa as oa
from .errors import BusinessError
from .models import (Customer, SalesOrder, SalesOrderLine, ServiceStep, ServiceTicket, User, ZaloOaConfig, ZnsBatch, ZnsBlock,
                     ZnsMessage)
from .service_sla import TZ

log = logging.getLogger(__name__)

KINDS = {'DON_HANG': 'Xác nhận đơn hàng', 'SUA_XONG': 'Báo sửa xong máy in', 'HOI_THAM': 'Hỏi thăm sau sửa'}
TEMPLATE_FIELD = {'DON_HANG': 'template_don_hang', 'SUA_XONG': 'template_sua_xong', 'HOI_THAM': 'template_hoi_tham'}
SINCE_FIELD = {k: f'auto_{k.lower()}_since' for k in KINDS}
PARAMS = {'DON_HANG': ('customer_name', 'ma_don', 'san_pham', 'tong_tien'),
          'SUA_XONG': ('customer_name', 'ma_phieu', 'ten_may', 'ngay_xong'),
          'HOI_THAM': oa.PARAMS['HOI_THAM']}
PRICE = {'DON_HANG': 300, 'SUA_XONG': 300, 'HOI_THAM': 800}  # đơn giá Zalo ghi ở danh sách mẫu 16/12/2026
WHEN = {'DON_HANG': 'Chốt đơn bán', 'SUA_XONG': 'Sửa xong, chờ trả máy', 'HOI_THAM': '9:00, 2 ngày sau khi hoàn thành'}
# 0130: app đã nối Office AI ONE thì ONE chọn khách hỏi thăm (luật xin đánh giá Google ở ONE).
WHEN_ONE = 'Office AI ONE chọn khách: phiếu xong 2–7 ngày, mỗi khách 1 lần/90 ngày, không trùng khách nhân viên vừa xin đánh giá'


def when_labels() -> dict:
    return {**WHEN, 'HOI_THAM': WHEN_ONE} if oa.one_picks_followups() else WHEN


SAMPLE = {'DON_HANG': dict(customer_name='Anh Tuấn', ma_don='DB-26-00001', san_pham='Mực in thử và 1 mặt hàng khác', tong_tien=100000),
          'SUA_XONG': dict(customer_name='Anh Tuấn', ma_phieu='DV-26-00001', ten_may='Máy in thử', ngay_xong='16/12/2026'),
          'HOI_THAM': oa.SAMPLE['HOI_THAM']}
ORDER_DONE = ('DA_CHOT', 'GIAO_MOT_PHAN', 'DA_GIAO')
READY = 'SUA_XONG_CHO_TRA'
HOI_THAM_HOUR = 9
HOI_THAM_DAYS = (2, 3)      # 2 ngày sau hoàn thành; ngày 3 để bù khi máy chủ tắt
LOOKBACK = timedelta(days=2)  # chỉ xếp tin cho việc mới, không quét lại lịch sử cũ
STUCK = timedelta(minutes=30)  # tin chờ quá 30 phút trong giờ gửi thì báo giám đốc một lần (TUẤN 24/12/2026)
EXPIRE = timedelta(days=3)    # tin chờ quá 3 ngày (vd dừng lâu) thì bỏ, khỏi gửi tin cũ
PRODUCT_MAX = 90
EVERY = 60
LOCK_ID = 7_301_032


def _now() -> datetime:
    return oa._now()


def is_on(cfg: ZaloOaConfig, kind: str) -> bool:
    return getattr(cfg, SINCE_FIELD[kind]) is not None


def any_on(cfg: ZaloOaConfig) -> bool:
    return any(is_on(cfg, k) for k in KINDS)


# ---------- cài đặt (giám đốc) ----------

def set_switch(session: Session, user: User, kind: str, on: bool, version=None) -> ZaloOaConfig:
    oa.check_director(user)
    if kind not in KINDS:
        raise BusinessError('BAD_KIND', 'Chọn mẫu tin.')
    cfg = oa.config(session)
    oa._version(cfg, version)
    if on == is_on(cfg, kind):
        return cfg
    if on:
        if not getattr(cfg, TEMPLATE_FIELD[kind]):
            raise BusinessError('NO_TEMPLATE', f'Chưa có Template ID mẫu "{KINDS[kind]}". Dán ở tab Kết nối trước.')
        if oa.state(cfg) != 'DA_KET_NOI':
            raise BusinessError('NOT_CONNECTED', 'Zalo OA chưa kết nối. Bấm Kết nối Zalo OA ở tab Kết nối trước.')
        setattr(cfg, SINCE_FIELD[kind], _now())
        cfg.auto_paused = ''
    else:
        setattr(cfg, SINCE_FIELD[kind], None)
        # Tắt thì tin đang chờ của loại này cũng không gửi nữa.
        session.execute(update(ZnsMessage).where(ZnsMessage.batch_id.is_(None), ZnsMessage.kind == kind, ZnsMessage.status == 'CHO')
                        .values(status='BO', error='Đã tắt tự gửi mẫu này.'))
    cfg.version += 1
    audit.record(session, user, 'zns.auto_on' if on else 'zns.auto_off', 'zalo_oa_config', '1', None, dict(kind=kind))
    session.commit()
    return cfg


def save_limits(session: Session, user: User, daily_max, wallet_amount, version=None) -> ZaloOaConfig:
    oa.check_director(user)
    cfg = oa.config(session)
    oa._version(cfg, version)
    try:
        daily = int(str(daily_max).strip())
    except ValueError:
        raise BusinessError('BAD_LIMIT', 'Giới hạn tin mỗi ngày là số từ 1 tới 500.') from None
    if not 1 <= daily <= 500:
        raise BusinessError('BAD_LIMIT', 'Giới hạn tin mỗi ngày là số từ 1 tới 500.')
    before = dict(daily=cfg.auto_daily_max, wallet=cfg.wallet_amount)
    cfg.auto_daily_max = daily
    raw = ''.join(ch for ch in str(wallet_amount or '') if ch.isdigit())
    if raw and int(raw) != cfg.wallet_amount:
        if int(raw) > 100_000_000:
            raise BusinessError('BAD_WALLET', 'Số dư ví không hợp lệ.')
        cfg.wallet_amount, cfg.wallet_since = int(raw), _now()
    cfg.version += 1
    audit.record(session, user, 'zns.auto_limits', 'zalo_oa_config', '1', before, dict(daily=cfg.auto_daily_max, wallet=cfg.wallet_amount))
    session.commit()
    return cfg


def resume(session: Session, user: User) -> ZaloOaConfig:
    oa.check_director(user)
    cfg = oa.config(session)
    if cfg.auto_paused:
        audit.record(session, user, 'zns.auto_resume', 'zalo_oa_config', '1', dict(paused=cfg.auto_paused), None)
        cfg.auto_paused = ''
        cfg.version += 1
    session.commit()
    return cfg


# ---------- số liệu cho trang ----------

def month_start(now: datetime) -> datetime:
    local = now.astimezone(TZ)
    return datetime.combine(local.date().replace(day=1), time.min, TZ)


def day_start(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(TZ).date(), time.min, TZ)


def month_stats(session: Session, now: datetime | None = None) -> dict:
    now = now or _now()
    start = month_start(now)
    kind = func.coalesce(ZnsMessage.kind, ZnsBatch.kind)
    rows = session.execute(select(kind, func.count(), func.coalesce(func.sum(ZnsMessage.price), 0))
                           .select_from(ZnsMessage).outerjoin(ZnsBatch, ZnsBatch.id == ZnsMessage.batch_id)
                           .where(ZnsMessage.status == 'DA_GUI', ZnsMessage.sent_at >= start).group_by(kind)).all()
    by = {k: dict(n=int(n), fee=int(fee)) for k, n, fee in rows}
    return dict(by=by, n=sum(v['n'] for v in by.values()), fee=sum(v['fee'] for v in by.values()))


def wallet_left(session: Session, cfg: ZaloOaConfig) -> int | None:
    if not cfg.wallet_since:
        return None
    spent = session.scalar(select(func.coalesce(func.sum(ZnsMessage.price), 0)).where(
        ZnsMessage.status == 'DA_GUI', ZnsMessage.sent_at >= cfg.wallet_since)) or 0
    return cfg.wallet_amount - int(spent)


def sent_today(session: Session, now: datetime) -> int:
    return session.scalar(select(func.count()).select_from(ZnsMessage).where(
        ZnsMessage.batch_id.is_(None), ZnsMessage.status.in_(('DANG', 'DA_GUI')),
        func.coalesce(ZnsMessage.sent_at, ZnsMessage.created_at) >= day_start(now))) or 0


# ---------- xếp tin ----------

def _skip_reason(session: Session, customer: Customer | None, phone: str | None, kind: str, now: datetime) -> str:
    if customer is None or customer.is_test:
        return 'Khách thử.'
    if customer.status != 'DANG_DUNG':
        return 'Khách ngừng dùng.'
    if not phone:
        return 'Không có số di động.'
    blocked, opted = oa._blocked(session, [customer.code])
    if oa.zalo_phone(phone) in blocked or phone in blocked:
        return 'Khách đã báo không nhận tin.'
    if customer.code in opted:
        return 'Khách đã nhắn ngừng nhận.'
    if kind == 'HOI_THAM' and customer.code in oa._recent(session, [customer.code], now):
        return 'Khách đã có tin chăm sóc trong 7 ngày.'
    return ''


def _add(session: Session, kind: str, customer_code: str, phone: str | None, params: dict, now: datetime, *, order_id=None,
         ticket_id=None, one_ref=None) -> ZnsMessage | None:
    customer = session.get(Customer, customer_code)
    reason = _skip_reason(session, customer, phone, kind, now)
    msg = ZnsMessage(kind=kind, customer_code=customer_code, order_id=order_id, ticket_id=ticket_id,
                     phone=(phone or '')[:11], params=params, status='BO' if reason else 'CHO', error=reason,
                     tracking_id=f'td-{kind.lower()}-{secrets.token_hex(8)}', one_ref=one_ref)
    try:
        with session.begin_nested():
            session.add(msg)
            session.flush()
    except IntegrityError:  # luồng khác vừa xếp đúng việc này (hoặc phiếu đã có tin hỏi thăm)
        if one_ref:
            oa._one_report(one_ref, 'dropped')  # ONE khỏi chờ lượt này
        return None
    return msg


def _products(session: Session, order: SalesOrder) -> str:
    lines = list(session.scalars(select(SalesOrderLine).where(SalesOrderLine.order_id == order.id).order_by(SalesOrderLine.line_no)))
    goods = [ln for ln in lines if ln.kind == 'HANG'] or lines
    if not goods:
        return 'Đơn hàng'
    first = ' '.join((goods[0].description or '').split()) or 'Hàng hóa'
    tail = f' và {len(goods) - 1} mặt hàng khác' if len(goods) > 1 else ''
    room = PRODUCT_MAX - len(tail)
    if len(first) > room:
        first = first[:room - 1].rstrip() + '…'
    return first + tail


def queue_orders(session: Session, cfg: ZaloOaConfig, now: datetime) -> int:
    since = max(cfg.auto_don_hang_since, now - LOOKBACK)
    done = select(ZnsMessage.order_id).where(ZnsMessage.batch_id.is_(None), ZnsMessage.kind == 'DON_HANG', ZnsMessage.order_id.is_not(None))
    orders = list(session.scalars(select(SalesOrder).where(SalesOrder.status.in_(ORDER_DONE), SalesOrder.confirmed_at >= since,
                                                            SalesOrder.id.not_in(done)).order_by(SalesOrder.id).limit(200)))
    n = 0
    for o in orders:
        customer = session.get(Customer, o.customer_code)
        phone = oa._phones(session, [o.customer_code]).get(o.customer_code)
        params = dict(customer_name=oa._name(customer) if customer else '', ma_don=o.number, san_pham=_products(session, o),
                      tong_tien=int(o.total or 0))  # mẫu 684279: tong_tien kiểu số
        n += _add(session, 'DON_HANG', o.customer_code, phone, params, now, order_id=o.id) is not None
    return n


def queue_ready(session: Session, cfg: ZaloOaConfig, now: datetime) -> int:
    from .tin_gui_khach import _machine
    since = max(cfg.auto_sua_xong_since, now - LOOKBACK)
    done = select(ZnsMessage.ticket_id).where(ZnsMessage.batch_id.is_(None), ZnsMessage.kind == 'SUA_XONG', ZnsMessage.ticket_id.is_not(None))
    step_at = (select(func.max(ServiceStep.at)).where(ServiceStep.ticket_id == ServiceTicket.id, ServiceStep.to_status == 'TAM_DUNG')
               .correlate(ServiceTicket).scalar_subquery())
    rows = session.execute(select(ServiceTicket, step_at).where(ServiceTicket.status == 'TAM_DUNG', ServiceTicket.hold_reason == READY,
                                                                ServiceTicket.id.not_in(done), step_at >= since)
                           .order_by(ServiceTicket.id).limit(200)).all()
    n = 0
    for t, at in rows:
        customer = session.get(Customer, t.customer_code)
        phone = oa._phones(session, [t.customer_code]).get(t.customer_code)
        machine = _machine(session, t) or 'Máy in'
        params = dict(customer_name=oa._name(customer) if customer else '', ma_phieu=t.number, ten_may=machine[:80],
                      ngay_xong=oa._d(at.astimezone(TZ).date()))
        n += _add(session, 'SUA_XONG', t.customer_code, phone, params, now, ticket_id=t.id) is not None
    return n


def queue_followups(session: Session, cfg: ZaloOaConfig, now: datetime) -> int:
    local = now.astimezone(TZ)
    if local.hour < HOI_THAM_HOUR:
        return 0
    if oa.one_picks_followups():
        if not oa.in_hours(now):
            return 0  # chỉ nhận khách từ ONE khi gửi được ngay, khỏi giữ lượt của ONE qua đêm
        # 0130: Office AI ONE chọn khách (đã tính ngày hoàn thành, 90 ngày/khách, không trùng nhân viên xin đánh giá).
        n = 0
        for r in oa.candidates_hoi_tham_one(session, local.date(), now, raise_paused=False):
            n += _add(session, 'HOI_THAM', r['customer_code'], r['phone'], r['params'], now, ticket_id=r['ticket_id'],
                      one_ref=r['one_ref']) is not None
        return n
    since_day = cfg.auto_hoi_tham_since.astimezone(TZ).date()
    n = 0
    for r in oa.candidates_hoi_tham(session, local.date(), now):
        age = (local.date() - r['done']).days
        if r['done'] < since_day or not HOI_THAM_DAYS[0] <= age <= HOI_THAM_DAYS[1]:
            continue
        n += _add(session, 'HOI_THAM', r['customer_code'], r['phone'], r['params'], now, ticket_id=r['ticket_id']) is not None
    return n


QUEUERS = {'DON_HANG': queue_orders, 'SUA_XONG': queue_ready, 'HOI_THAM': queue_followups}


# ---------- gửi ----------

def _pause(session: Session, cfg: ZaloOaConfig, reason: str, now: datetime, notify) -> None:
    if cfg.auto_paused:
        return
    cfg.auto_paused = reason[:500]
    cfg.version += 1
    session.commit()
    notify(session, f'Tin ZNS tự gửi đã DỪNG: {reason}\nSửa xong anh vào Zalo OA › Tin tự gửi bấm Gửi tiếp.',
           f'zns:dung:{now.astimezone(TZ):%Y-%m-%d}')


def notify_director(session: Session, body: str, mark: str, sender=None) -> int:
    from . import nhan_vien_ao as nva
    if sender is None and not nva._zalo_ready():
        return 0
    chats = nva.chats(session)
    directors = [u for u in session.scalars(select(User).where(User.active.is_(True)).order_by(User.id))
                 if 'director' in (u.roles or []) and u.id in chats]
    return sum(1 for u in directors if nva._send(session, chats[u.id], u.id, mark, body, nva._sender(sender)))


def send_queue(session: Session, cfg: ZaloOaConfig, now_fn, sender, notify) -> int:
    now = now_fn()
    # Tin chờ quá lâu (dừng nhiều ngày) hoặc loại đã tắt: bỏ, không gửi tin cũ.
    session.execute(update(ZnsMessage).where(ZnsMessage.batch_id.is_(None), ZnsMessage.status == 'CHO', ZnsMessage.created_at < now - EXPIRE)
                    .values(status='BO', error='Quá 3 ngày chưa gửi được.'))
    session.commit()
    if cfg.auto_paused or not oa.in_hours(now):
        return 0
    room = cfg.auto_daily_max - sent_today(session, now)
    ids = list(session.scalars(select(ZnsMessage.id).where(ZnsMessage.batch_id.is_(None), ZnsMessage.status == 'CHO')
                               .order_by(ZnsMessage.id).limit(100)))
    if ids and room <= 0:
        notify(session, f'Tin ZNS tự gửi hôm nay đã đủ {cfg.auto_daily_max} tin, còn {len(ids)} tin chờ mai gửi. '
                        'Muốn gửi thêm anh nâng Giới hạn mỗi ngày ở Zalo OA › Tin tự gửi.', f'zns:han:{now.astimezone(TZ):%Y-%m-%d}')
        return 0
    sent = 0
    logged = []
    for mid in ids[:max(room, 0)]:
        now = now_fn()
        if not oa.in_hours(now):
            break
        msg = session.get(ZnsMessage, mid)
        session.refresh(msg)
        if msg.status != 'CHO':
            continue
        if not is_on(cfg, msg.kind):
            msg.status, msg.error = 'BO', 'Đã tắt tự gửi mẫu này.'
            session.commit()
            continue
        if not one_switches.allowed(oa.ONE_KIND[msg.kind], now):
            # công tắc Tin gửi đi của ONE đang tắt loại này: giữ CHO (quá 3 ngày tự bỏ), ghi lý do cho nhật ký
            why = one_switches.reason_off(oa.ONE_KIND[msg.kind])
            if msg.error != why:
                msg.error = why
                session.commit()
            continue
        claimed = session.execute(update(ZnsMessage).where(ZnsMessage.id == mid, ZnsMessage.status == 'CHO').values(status='DANG')).rowcount
        session.commit()
        if not claimed:
            continue
        session.refresh(msg)
        if msg.kind == 'DON_HANG' and msg.order_id is not None:
            order = session.get(SalesOrder, msg.order_id)
            if order is None or order.status not in ORDER_DONE:  # review #531: đơn hủy/về nháp trong lúc tin chờ thì thôi
                msg.status, msg.error = 'BO', 'Đơn không còn ở trạng thái đã chốt.'
                session.commit()
                continue
        if session.get(ZnsBlock, oa.zalo_phone(msg.phone) or msg.phone) is not None or session.get(ZnsBlock, msg.phone) is not None:
            msg.status, msg.error = 'BO', 'Khách đã báo không nhận tin.'
            session.commit()
            continue
        try:
            token = oa.access_token(session)
        except BusinessError as exc:
            msg.status = 'CHO'
            session.commit()
            _pause(session, cfg, exc.message, now, notify)
            break
        template = getattr(cfg, TEMPLATE_FIELD[msg.kind])
        ok, info, code = sender(token, msg, template)
        if ok:
            msg.status, msg.msg_id, msg.sent_at, msg.error, msg.price = 'DA_GUI', info[:64], oa._now(), '', PRICE[msg.kind]
            sent += 1
            oa._log(logged, oa.ONE_KIND[msg.kind], msg, 'sent')
        elif code in oa.STOP_ERRORS:
            msg.status, msg.error = 'CHO', info
            session.commit()
            _pause(session, cfg, f'Zalo báo lỗi {info}', now, notify)
            break
        else:
            msg.status, msg.error = 'LOI', info
            oa._log(logged, oa.ONE_KIND[msg.kind], msg, 'failed', 'zalo_error')
        session.commit()
    one_switches.report(logged)
    _warn_stuck(session, now_fn(), notify)
    return sent


def _warn_stuck(session: Session, now: datetime, notify) -> None:
    """Tin tự gửi nằm Chờ quá STUCK trong giờ gửi (vd không hỏi được ONE, công tắc ONE tắt): nhắn giám đốc một lần cho mỗi
    lần kẹt (mốc theo tin kẹt lâu nhất), kèm lý do. Đang dừng tự gửi / đủ giới hạn ngày đã có tin báo riêng."""
    if not oa.in_hours(now):
        return
    rows = list(session.scalars(select(ZnsMessage).where(ZnsMessage.batch_id.is_(None), ZnsMessage.status == 'CHO',
                                                         ZnsMessage.created_at < now - STUCK).order_by(ZnsMessage.id)))
    if not rows:
        return
    oldest = rows[0]
    why = oldest.error or 'chưa rõ lý do, anh xem Nhật ký tin.'
    since = oldest.created_at.astimezone(TZ)
    notify(session, f'Có {len(rows)} tin ZNS tự gửi đang chờ quá 30 phút (lâu nhất từ {since:%H:%M}): {why}\n'
                    'Xem ở Zalo OA › Nhật ký tin.', f'zns:ket:{since:%Y-%m-%d}:{oldest.id}')


def run_once(session: Session, now_fn=None, sender=None, notify=None) -> dict:
    now_fn = now_fn or _now
    sender = sender or oa.send_one
    if notify is None:
        notify = lambda s, body, mark: notify_director(s, body, mark)  # noqa: E731
    cfg = oa.config(session)
    session.commit()
    out = dict(queued=0, sent=0)
    if not any_on(cfg) and not session.scalar(select(ZnsMessage.id).where(ZnsMessage.batch_id.is_(None), ZnsMessage.status == 'CHO').limit(1)):
        _report_one(session, out)
        return out
    now = now_fn()
    for kind, fn in QUEUERS.items():
        if is_on(cfg, kind):
            try:
                out['queued'] += fn(session, cfg, now)
                session.commit()
            except Exception:  # noqa: BLE001 - một loại lỗi không làm hỏng loại khác
                session.rollback()
                log.exception('zns auto queue %s', kind)
    out['sent'] = send_queue(session, cfg, now_fn, sender, notify)
    _report_one(session, out)
    return out


def _report_one(session: Session, out: dict) -> None:
    """0130: báo Office AI ONE kết quả các lượt hỏi thăm ONE chọn (tin tự gửi và tin trong đợt)."""
    try:
        n = oa.report_one(session)
        if n:
            out['reported'] = n
    except Exception:  # noqa: BLE001 - báo ONE là việc phụ, lượt sau báo lại
        session.rollback()
        log.exception('zns báo ONE')


def _loop():
    from .db import engine
    eng = engine()
    while True:
        try:
            with eng.connect() as conn:
                locked = conn.execute(text('select pg_try_advisory_lock(:k)'), dict(k=LOCK_ID)).scalar()
                conn.commit()
                if locked:
                    while True:
                        with Session(bind=eng, expire_on_commit=False) as session:
                            run_once(session)
                        clock.sleep(EVERY)
        except Exception:  # noqa: BLE001 - vòng nền không được làm sập app; thử lại sau.
            log.exception('zns auto loop')
        clock.sleep(EVERY)


def start():
    threading.Thread(target=_loop, name='zns-tu-gui', daemon=True).start()


# ---------- gửi thử + xem trước ----------

def send_test(session: Session, user: User, kind: str, phone: str) -> str:
    oa.check_director(user)
    if kind not in KINDS:
        raise BusinessError('BAD_KIND', 'Chọn mẫu gửi thử.')
    if not oa.zalo_phone(phone):
        raise BusinessError('BAD_PHONE', 'Số di động Việt Nam 10 số, ví dụ 0912345678.')
    template = getattr(oa.config(session), TEMPLATE_FIELD[kind])
    if not template:
        raise BusinessError('NO_TEMPLATE', 'Chưa có Template ID cho mẫu này.')
    import re
    fake = ZnsMessage(phone=re.sub(r'\D', '', phone), params=SAMPLE[kind], tracking_id=f'td-thu-{secrets.token_hex(8)}')
    ok, info, _ = oa.send_one(oa.access_token(session), fake, template)
    audit.record(session, user, 'zns.test', 'zalo_oa_config', '1', None, dict(kind=kind, ok=ok, info=info))
    session.commit()
    if not ok:
        raise BusinessError('SEND_FAILED', f'Zalo không gửi được: {info}')
    return info


def preview(kind: str, params: dict) -> str:
    """Bản xem trước gần đúng; tin thật do Zalo dựng theo mẫu đã duyệt."""
    p = {k: params.get(k, '') for k in PARAMS[kind]}
    if kind == 'DON_HANG':
        try:
            money = f"{int(p['tong_tien']):,}".replace(',', '.') + 'đ'
        except ValueError:
            money = p['tong_tien']
        return f"Chào {p['customer_name']}, đơn {p['ma_don']} ({p['san_pham']}) đã tạo thành công. Tổng tiền {money}."
    if kind == 'SUA_XONG':
        return f"Chào {p['customer_name']}, máy {p['ten_may']} phiếu {p['ma_phieu']} đã sửa xong ngày {p['ngay_xong']}."
    return (f"Chào {p['customer_name']}, máy {p['ten_may']} phiếu {p['ma_phieu']} xong ngày {p['ngay_xong']} chạy ổn không? "
            'Mời Quý khách đánh giá dịch vụ…')


def label(msg: ZnsMessage) -> str:
    kind = msg.kind or (msg.batch.kind if msg.batch is not None else '')
    if msg.batch_id is not None:
        return oa.KINDS.get(kind, kind) + ' (đợt)'
    return KINDS.get(kind, kind)


def today_local(now: datetime | None = None) -> date:
    return (now or _now()).astimezone(TZ).date()
