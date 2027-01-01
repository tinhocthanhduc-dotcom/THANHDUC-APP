"""Báo điều phối qua Zalo (TUẤN duyệt 05/11/2026): phiếu cần giao thợ (kèm gợi ý), phiếu sắp trễ hẹn, thợ báo trễ.

Chỉ gửi cho người có vai Điều phối đã được giám đốc gắn Zalo (Tin nhắn Zalo > Gắn nhân viên). Tin chỉ báo và kèm link,
giao thợ hay dời hẹn vẫn bấm trong app. Mỗi mốc một tin cho mỗi người (bảng dispatch_zalo_sent).
Chỉ gửi trong giờ làm việc, ngày làm việc (không giờ nghỉ trưa, không Chủ nhật, không ngày lễ); việc tới mốc lúc nghỉ trưa báo đầu ca chiều. Bot Zalo chưa cấu hình thì không làm gì.
Chạy nền cùng cờ TD_PUSH_LOOP; 2 worker uvicorn chỉ một worker chạy nhờ khóa advisory.
"""
import logging
import threading
import time as clock
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select, text

from . import service_appointments, service_suggest, service_tickets
from .config import get_settings
from .models import AttendanceHoliday, Customer, CustomerSite, DispatchZaloSent, ServiceStep, ServiceTicket, User, ZaloChat
from .service_sla import TZ

log = logging.getLogger(__name__)
LOCK_ID = 7_301_028
EVERY = 60
FRESH = timedelta(minutes=30)   # chỉ báo việc vừa tới mốc trong 30 phút, không dồn việc cũ khi mới bật
MAX_PER_ROUND = 10


def base_url() -> str:
    parts = urlsplit(get_settings().zalo_webhook_url or '')
    return f'{parts.scheme}://{parts.netloc}' if parts.scheme and parts.netloc else 'https://quanlythanhduc.com'


def in_break(clock) -> bool:
    """Giờ nghỉ trưa (TUẤN 29/12/2026: không nhắc việc trong giờ nghỉ)."""
    s = get_settings()
    return s.lunch_start <= clock < s.lunch_end


def working_now(session, now) -> bool:
    """Trong giờ làm: ngày làm việc, trong ca, không phải giờ nghỉ trưa. Mọi tin nhắc việc tự động dùng hàm này."""
    s = get_settings()
    local = now.astimezone(TZ)
    if local.weekday() not in s.work_days or not (s.work_start <= local.time() <= s.work_end) or in_break(local.time()):
        return False
    return session.get(AttendanceHoliday, local.date()) is None


def fresh_since(now, span=FRESH):
    """Mốc "vừa tới" tính theo giờ làm: đầu ca chiều nhìn lùi qua cả giờ nghỉ trưa,
    để việc tới mốc lúc nghỉ trưa được báo lúc vào ca chiều thay vì bị bỏ (TUẤN 29/12/2026)."""
    s = get_settings()
    local = now.astimezone(TZ)
    resume = datetime.combine(local.date(), s.lunch_end, TZ)
    since = now - span
    if since < resume <= now:
        since -= resume - datetime.combine(local.date(), s.lunch_start, TZ)
    return since


def all_dispatchers(session) -> list[tuple[User, ZaloChat]]:
    out = []
    for user, chat in session.execute(select(User, ZaloChat).join(ZaloChat, ZaloChat.user_id == User.id)
                                      .where(User.active.is_(True), ZaloChat.chat_type == 'PRIVATE').order_by(User.id, ZaloChat.id)):
        if 'dispatcher' in user.roles and all(u.id != user.id for u, _ in out):
            out.append((user, chat))
    return out


def on_shift(session, user_id: int, now=None) -> bool:
    """Đã chấm công vào ca hôm nay và chưa chấm ra (giờ Việt Nam)."""
    from datetime import datetime, time
    from .models import AttendancePunch
    now = now or service_tickets._now()
    start = datetime.combine(now.astimezone(TZ).date(), time(0), TZ)
    last = session.scalar(select(AttendancePunch.kind).where(AttendancePunch.user_id == user_id, AttendancePunch.at >= start,
                                                             AttendancePunch.at <= now).order_by(AttendancePunch.at.desc(), AttendancePunch.id.desc()).limit(1))
    return last == 'IN'


def route(session) -> tuple[int | None, int | None]:
    """(người điều phối chính, người nhận thay) cài ở Trưởng nhóm AI (TUẤN duyệt 26/12/2026). Trống = mọi người điều phối."""
    from . import nhan_vien_ao as nva
    c = nva.cfg(nva.rows(session)['TRUONG_NHOM'])
    main, backup = c.get('dp_main'), c.get('dp_backup')
    return (int(main) if main else None), (int(backup) if backup else None)


def recipients(session, now=None) -> list[tuple[User, ZaloChat]]:
    """Người nhận tin điều phối. Có người chính: chỉ người chính; người chính chưa vào ca thì người nhận thay (nếu có)."""
    out = all_dispatchers(session)
    main, backup = route(session)
    by_id = {u.id: (u, c) for u, c in out}
    if main not in by_id:
        return out
    if backup in by_id and backup != main and not on_shift(session, main, now):
        return [by_id[backup]]
    return [by_id[main]]


def _place(session, t):
    site = session.get(CustomerSite, t.site_id) if t.site_id else None
    customer = session.get(Customer, t.customer_code)
    name = customer.name if customer else t.customer_code
    where = service_suggest.area((site.address if site else '') or (customer.address if customer else ''))
    if where:
        where = ('Quận ' + where) if where.isdigit() else where.title()
    return name, where


def _code(number: str) -> str:
    return number.rsplit('-', 1)[-1]


def events(session, now) -> list[tuple[str, str]]:
    """[(mốc, nội dung)] cần báo lúc này, chưa lọc theo người đã nhận."""
    out = []
    t = ServiceTicket
    from_at = fresh_since(now)
    fresh = list(session.scalars(select(t).where(t.status == 'MOI', t.assignee_id.is_(None), t.counter_intake.is_(False),
        ((t.self_claim_until.is_not(None) & (t.self_claim_until <= now) & (t.self_claim_until > from_at))
         | (t.self_claim_until.is_(None) & (t.created_at > from_at)))).order_by(t.id)))
    ranks = service_suggest.rank_many(session, fresh, now) if fresh else {}
    for row in fresh:
        name, where = _place(session, row)
        why = 'hết giờ tự nhận, chưa thợ nào nhận' if row.self_claim_until else ('phiếu Khẩn' if row.priority == 'KHAN' else 'cần giao thợ')
        top = service_suggest.best(ranks.get(row.id, []))
        tip = f"\nGợi ý: {top['name']}" + (' · ' + ' · '.join(top['why']) if top['why'] else '') if top else ''
        place = f' ({where})' if where else ''
        out.append((f'can-giao:{row.id}', f"{row.number} {name}{place}: {why}.{tip}\nMở app để giao: {base_url()}/dich-vu/{row.id}"))
    # Đơn Thợ giao chờ thợ tự nhận quá 30 phút (TUẤN 07/11/2026): nhắc một lần, đơn vẫn hiện cho thợ nhận.
    from . import delivery_claim
    from .models import SalesOrder
    if delivery_claim.enabled():
        o = SalesOrder
        since = func.coalesce(o.confirmed_at, o.created_at)
        orders = list(session.scalars(select(o).where(delivery_claim.remind_due(now), since > from_at - delivery_claim.REMIND_AFTER).order_by(o.id)))
        ranks = delivery_claim.rank_orders(session, orders, now) if orders else {}
        for order in orders:
            name = session.scalar(select(Customer.name).where(Customer.code == order.customer_code)) or order.customer_code
            where = service_suggest.area(order.delivery_address)
            place = f" ({('Quận ' + where) if where.isdigit() else where.title()})" if where else ''
            top = service_suggest.best(ranks.get(order.id, []))
            tip = f"\nGợi ý: {top['name']}" + (' · ' + ' · '.join(top['why']) if top['why'] else '') if top else ''
            out.append((f'don-giao:{order.id}', f"{order.number} {name}{place}: đơn thợ giao chờ 30 phút chưa thợ nào nhận.{tip}"
                        f"\nMở app để giao: {base_url()}/giao-don/{order.id}"))
    for item in service_suggest.at_risk(session, now, level='dispatch'):
        row = item['ticket']
        name, where = _place(session, row)
        tech = session.get(User, row.assignee_id)
        when = service_appointments.label(row.appointment_at, row.appointment_slot) if row.appointment_slot in service_appointments.LABELS \
            else row.appointment_at.astimezone(TZ).strftime('%H:%M')
        late = f" Thợ đã báo: {item['late']['note'].lower()}." if item['late'] else ''
        out.append((f"tre:{item['mark']}", f"{row.number} {name} hẹn {when}: {tech.full_name if tech else 'thợ'} chưa đi ({service_suggest.risk_label(item).lower()}).{late}"
                    f"\nMở app: {base_url()}/dich-vu/{row.id}"))
    for step, number, ticket_id in session.execute(select(ServiceStep, t.number, t.id).join(t, t.id == ServiceStep.ticket_id).where(
            ServiceStep.action == service_suggest.LATE, ServiceStep.at > from_at).order_by(ServiceStep.id)):
        tech = session.get(User, step.actor_id)
        out.append((f'bao-tre:{step.id}', f"{tech.full_name if tech else 'Thợ'} báo {step.note.lower()} cho {number}. Nhờ anh gọi khách báo hoặc dời hẹn."
                    f"\nMở app: {base_url()}/dich-vu/{ticket_id}"))
    return out


def run_once(session, now=None, sender=None) -> int:
    from . import zalo_bot
    s = get_settings()
    if not s.dispatch_zalo or not s.zalo_bot_token.strip():
        return 0
    now = now or service_tickets._now()
    if not working_now(session, now):
        return 0
    people = recipients(session, now)
    if not people:
        return 0
    todo = events(session, now)
    if not todo:
        return 0
    sent_marks = set(session.execute(select(DispatchZaloSent.mark, DispatchZaloSent.user_id).where(
        DispatchZaloSent.mark.in_([m for m, _ in todo]))).all())
    send = sender or zalo_bot.send_text
    count = 0
    for mark, body in todo:
        for user, chat in people:
            if (mark, user.id) in sent_marks or count >= MAX_PER_ROUND:
                continue
            # Ghi mốc trước rồi mới gửi: gửi lỗi vẫn không gửi lại (tránh 2 tin), lỗi hiện ở Tin nhắn Zalo.
            row = DispatchZaloSent(mark=mark, user_id=user.id)
            session.add(row)
            session.commit()
            msg = send(session, chat, body, None, 'dieu_phoi')
            row.message_id = getattr(msg, 'id', None)
            session.commit()
            count += 1
    return count


def _staff(session):
    from . import nhan_vien_ao
    return nhan_vien_ao.run_once(session)


def _main_jobs():
    from . import invoice_requests, nhom_don_hang, production_stale, weekly_zalo
    # Nhân viên ảo chạy trước: phiếu đã tự giao thì không báo "cần giao" nữa.
    return (_staff, run_once, nhom_don_hang.run_once, production_stale.run_once, weekly_zalo.run_once, invoice_requests.run_once)


def _one_jobs():
    from . import khach_web, one_bao_hong, one_chi_tieu, one_ke_hoach_cho, one_khach_hoi, one_outbox
    return (one_outbox.run_once, one_khach_hoi.run_once, lambda session: khach_web.report_one(session, service_tickets._now()),
            one_chi_tieu.run_once, one_bao_hong.run_once, one_ke_hoach_cho.run_once)


def _web_jobs():
    from . import khach_web
    return (khach_web.run_once,)


# Mỗi nhóm một luồng và một khóa riêng (TUẤN 30/12/2026): ONE hoặc website treo thì chỉ nhóm đó chờ, tin nhắc việc vẫn đúng giờ.
LOOPS = (('dispatch-zalo', LOCK_ID, _main_jobs), ('one-zalo', LOCK_ID + 13, _one_jobs), ('khach-web', LOCK_ID + 14, _web_jobs))


def _round(eng, jobs) -> None:
    from sqlalchemy.orm import Session
    for job in jobs:
        try:
            with Session(bind=eng, expire_on_commit=False) as session:
                job(session)
        except Exception:  # noqa: BLE001 - lỗi một việc không chặn việc khác
            log.exception('zalo job %s.%s', job.__module__, job.__name__)


def _loop(lock_id, jobs):
    from .db import engine
    eng = engine()
    while True:
        try:
            with eng.connect() as conn:
                locked = conn.execute(text('select pg_try_advisory_lock(:k)'), dict(k=lock_id)).scalar()
                conn.commit()
                if locked:
                    while True:
                        _round(eng, jobs())
                        clock.sleep(EVERY)
        except Exception:  # noqa: BLE001 - vòng nền không được làm sập app; thử lại sau.
            log.exception('vong nen %s', lock_id)
        clock.sleep(EVERY)


def start():
    for name, lock_id, jobs in LOOPS:
        threading.Thread(target=_loop, args=(lock_id, jobs), name=name, daemon=True).start()
