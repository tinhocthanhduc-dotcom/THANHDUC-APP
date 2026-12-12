"""D7: dashboard và báo cáo chỉ đọc; không thay đổi phiếu hay lịch sử."""
import csv
import io
from collections import defaultdict, deque
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from .. import service_self_claim, service_suggest, service_tickets as svc, work_watch, service_workshop
from ..db import get_session
from ..errors import BusinessError
from ..models import AuditLog, ServiceStep, ServiceTicket, ServiceVisit, User
from ..security import can_see_cost, has_role
from . import render, watch_response, web_user

router = APIRouter()
TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _now():
    return datetime.now(UTC)


def dispatch_user(user: User = Depends(web_user)):
    if not has_role(user, "dispatcher"):
        raise BusinessError("FORBIDDEN", "Chỉ điều phối hoặc giám đốc được xem điều phối và báo cáo.", status=403)
    return user


def _delay(due_at, now):
    minutes = max(0, int((now - due_at).total_seconds()) // 60)
    hours, minutes = divmod(minutes, 60)
    return f"trễ {hours} giờ {minutes} phút"


@router.get("/dieu-phoi")
def dashboard(request: Request, view: str = "open", trang: str = "", so: str = "", user: User = Depends(dispatch_user), session: Session = Depends(get_session)):
    if view == 'deferred':
        raise BusinessError('NOT_FOUND', 'Không tìm thấy nhóm này.', status=404)
    now = _now()
    opened = ServiceTicket.status.in_(svc.OPEN)
    counts = session.execute(select(
        func.count().filter(opened),
        func.count().filter(opened, ServiceTicket.due_at < now),
        func.count().filter(ServiceTicket.status == "CHO_LINH_KIEN"),
        func.count().filter(ServiceTicket.status == "TAM_DUNG"),
    )).one()
    count_open, count_overdue, count_parts, count_paused = counts
    risks = service_suggest.at_risk(session, now, level='tech')
    if view == "overdue":
        title = "Đơn quá hạn"
        # Truyền limit theo tổng thực tế: không cắt danh sách ở giới hạn tìm kiếm mặc định.
        rows = svc.search(session, user, overdue=True, limit=count_overdue or 1)
    elif view == 'new':
        # Phiếu đang chờ thợ tự nhận nằm ở ô riêng; hết giờ chưa ai nhận thì về đây.
        rows = list(session.scalars(select(ServiceTicket).where(ServiceTicket.status == 'MOI', ~service_self_claim.claimable(now))
                                   .order_by(ServiceTicket.due_at.asc().nulls_last(), ServiceTicket.id)))
        title = 'Cần giao thợ'
    elif view == 'late':
        # Sắp trễ hẹn (TUẤN 05/11/2026): thợ chưa bấm Đi / Đã đến khách, tới mốc nhắc thợ.
        rows = [item['ticket'] for item in risks]
        title = 'Sắp trễ hẹn'
    elif view == 'claim':
        rows = list(session.scalars(select(ServiceTicket).where(service_self_claim.claimable(now))
                                   .order_by(ServiceTicket.self_claim_until, ServiceTicket.id)))
        title = 'Chờ thợ tự nhận'
    elif view == 'tech':
        # Thợ tự tạo phiếu phát sinh (TUẤN 05/12/2026): chờ điều phối xác nhận, chưa xác nhận thì chưa tính hoa hồng.
        from .. import service_tech_create
        rows = list(session.scalars(select(ServiceTicket).where(service_tech_create.pending()).order_by(ServiceTicket.id)))
        title = 'Thợ tự tạo · chờ xác nhận'
    elif view == 'workshop':
        rows = list(session.scalars(select(ServiceTicket).where(ServiceTicket.status == 'TAM_DUNG', ServiceTicket.hold_reason == 'CHO_SUA_XUONG')
                                   .order_by(ServiceTicket.due_at.asc().nulls_last(), ServiceTicket.id)))
        title = 'Ở xưởng'
    elif view == 'return_ready':
        rows=list(session.scalars(select(ServiceTicket).where(ServiceTicket.status=='TAM_DUNG',ServiceTicket.hold_reason=='SUA_XONG_CHO_TRA').order_by(ServiceTicket.id)))
        title='Máy sửa xong chờ trả'
    elif view == "paused":
        rows = svc.search(session, user, status="TAM_DUNG", limit=count_paused or 1)
        title = "Tạm dừng"
    elif view == "parts":
        rows = svc.search(session, user, status="CHO_LINH_KIEN", limit=count_parts or 1)
        title = "Chờ linh kiện"
    else:
        # Mặc định (bấm menu Điều phối): mọi phiếu đang mở.
        view, title = "open", "Đơn đang mở"
        rows = list(session.scalars(select(ServiceTicket).where(opened)
                                   .order_by(ServiceTicket.due_at.asc().nulls_last(), ServiceTicket.id.desc())))
    from . import paging
    page, rows = paging.slice_rows(rows, trang, so, dict(view="" if view == "open" else view))
    from .. import technician_deliveries
    from ..models import SalesOrder
    delivery_orders=list(session.scalars(select(SalesOrder).where(SalesOrder.fulfillment=='THO_GIAO',SalesOrder.status.in_(('DA_CHOT','GIAO_MOT_PHAN'))).order_by(SalesOrder.id)))
    delivery_labels={o.id:technician_deliveries.state(session,user,o)['label'] for o in delivery_orders}
    # Đơn Thợ giao chưa có thợ (TUẤN 07/11/2026): thợ đang thấy ở Việc chờ nhận; điều phối có gợi ý thợ để giao ngay.
    from .. import delivery_claim
    waiting_orders=[o for o in delivery_orders if o.delivery_assignee_id is None]
    order_ranks=delivery_claim.rank_orders(session,waiting_orders,now) if waiting_orders else {}
    delivery_suggest={o.id:service_suggest.best(order_ranks.get(o.id,[])) for o in waiting_orders}
    follow_ids={o.id for o in session.scalars(select(SalesOrder).where(delivery_claim.unassigned(),~delivery_claim.claimable()))}
    delivery_tickets=dict(session.execute(select(ServiceTicket.id,ServiceTicket.number).where(ServiceTicket.id.in_({o.service_ticket_id for o in waiting_orders if o.id in follow_ids}))).all()) if follow_ids else {}
    delivery_wait={o.id:max(0,int((now-delivery_claim.waited_since(o)).total_seconds())//60) for o in waiting_orders if delivery_claim.waited_since(o)}
    visit_counts = dict(session.execute(select(ServiceVisit.ticket_id, func.count()).where(
        ServiceVisit.ticket_id.in_([t.id for t in rows])).group_by(ServiceVisit.ticket_id)).all())
    # Đợt 5: tên khách và "Bước tiếp · ai làm" trên từng dòng; chỉ để đọc.
    from ..models import Customer
    from . import nav
    from .customer_overview import _service_next
    users = dict(session.execute(select(User.id, User.full_name)).all())
    customer_names = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_({t.customer_code for t in rows} | {o.customer_code for o in delivery_orders}))).all())
    extra = session.execute(select(
        func.count().filter(ServiceTicket.status == 'MOI', ~service_self_claim.claimable(now)),
        func.count().filter(ServiceTicket.status == 'TAM_DUNG', ServiceTicket.hold_reason == 'CHO_SUA_XUONG'),
        func.count().filter(ServiceTicket.status == 'TAM_DUNG', ServiceTicket.hold_reason == 'SUA_XONG_CHO_TRA'),
        func.count().filter(service_self_claim.claimable(now)),
    )).one()
    # Bảng xưởng (TUẤN 17/11/2026): 2 ô máy ở xưởng mở thẳng Bảng xưởng, không còn danh sách riêng.
    board = {'workshop': '/kiem-tra-may?view=tat-ca', 'return_ready': '/kiem-tra-may?view=s6'}
    tiles = [dict(label=label, n=n, href=board.get(key, f'/dieu-phoi?view={key}'), on=view == key, tone='huy' if key in ('overdue', 'new', 'late') and n else '')
             for key, n, label in (('open', count_open, 'Đang mở'), ('overdue', count_overdue, 'Quá hạn'), ('new', extra[0], 'Cần giao thợ'),
                                   ('late', len(risks), 'Sắp trễ hẹn'),
                                   *((('claim', extra[3], 'Chờ thợ tự nhận'),) if service_self_claim.minutes() > 0 or extra[3] else ()),
                                   ('workshop', extra[1], 'Ở xưởng'), ('return_ready', extra[2], 'Sửa xong chờ trả'),
                                   ('parts', count_parts, 'Chờ linh kiện'), ('paused', count_paused, 'Tạm dừng'))]
    from .. import service_tech_create
    tech_n = service_tech_create.pending_count(session)
    if tech_n or view == 'tech':
        tiles.insert(3, dict(label='Thợ tự tạo · chờ xác nhận', n=tech_n, href='/dieu-phoi?view=tech', on=view == 'tech', tone='huy' if tech_n else ''))
    tech_flags = {t.id: service_tech_create.flags(session, t) for t in rows if t.tech_created and t.confirmed_at is None and t.status != 'DA_HUY'}
    # Trợ lý Zalo đợt 2: ô "Nháp từ Zalo" chỉ hiện khi có nháp chờ duyệt; bấm mở danh sách nháp.
    from .. import zalo_phieu_nhap
    zalo_waiting = zalo_phieu_nhap.waiting(session)
    if zalo_waiting:
        tiles.append(dict(label='Nháp từ Zalo', n=zalo_waiting, href='/phieu-nhap-zalo', on=False, tone='huy'))
    claim_stats = []
    if view == 'claim':
        local = now.astimezone(TZ).date()
        start = datetime.combine(local.replace(day=1), time.min, TZ)
        claim_stats = service_self_claim.month_stats(session, start, now + timedelta(minutes=1))
    # Gợi ý thợ: phiếu điều phối cần giao (không phiếu đang chờ thợ tự nhận) và phiếu sắp trễ (đổi sang thợ khác).
    risk_of = {item['ticket'].id: item for item in risks}
    pending = [t for t in rows if service_suggest.needs_dispatch(t, now) or t.id in risk_of]
    ranks = service_suggest.rank_many(session, pending, now) if pending else {}
    suggest, swap = {}, {}
    for t in pending:
        if t.id in risk_of and t.assignee_id:
            swap[t.id] = next((r for r in ranks.get(t.id, []) if r['id'] != t.assignee_id and not r['blocked']), None)
        else:
            suggest[t.id] = service_suggest.best(ranks.get(t.id, []))
    back = '/dieu-phoi' + ('' if view == 'open' else f'?view={view}')
    done = str(request.query_params.get('da_giao', ''))[:120]
    return render(request, "dieu_phoi.jinja", tech_flags=tech_flags, lead_sources=service_tech_create.SOURCES, visit_counts=visit_counts, suggest=suggest, swap=swap, risk_of=risk_of, back=back, done=done,
                  risk_label=service_suggest.risk_label, claim_stats=claim_stats, claim_left=lambda t: service_self_claim.minutes_left(t, now),
                  claim_expired=lambda t: t.status == 'MOI' and t.assignee_id is None and t.self_claim_until is not None and t.self_claim_until <= now,tiles=tiles,customer_names=customer_names,
                  next_of={t.id: _service_next(t, users, session) for t in rows}, can_create=nav.allowed(user, '/dich-vu/moi'),delivery_orders=delivery_orders,delivery_labels=delivery_labels,delivery_suggest=delivery_suggest,delivery_wait=delivery_wait,delivery_follow=follow_ids,delivery_tickets=delivery_tickets,claim_orders_on=delivery_claim.enabled(), rows=rows, page=page, view=view, title=title,
                  users=users, open_counts=svc.open_counts(session),
                  now=now, delay=_delay, watch=dict(url='/dieu-phoi/moi', stamp=work_watch.dispatch(session)))


@router.get("/dieu-phoi/moi")
def dashboard_stamp(user: User = Depends(dispatch_user), session: Session = Depends(get_session)):
    return watch_response(work_watch.dispatch(session))


def _date_range(request):
    today = _now().astimezone(TZ).date()
    start_raw = request.query_params.get("from", (today - timedelta(days=6)).isoformat())
    end_raw = request.query_params.get("to", today.isoformat())
    try:
        start, end = date.fromisoformat(start_raw), date.fromisoformat(end_raw)
        if start > end:
            raise ValueError
        since = datetime.combine(start, time.min, TZ)
        until = datetime.combine(end + timedelta(days=1), time.min, TZ)
    except (ValueError, OverflowError):
        raise BusinessError("BAD_DATE_RANGE", "Khoảng ngày chưa hợp lệ; ngày bắt đầu phải trước hoặc bằng ngày kết thúc.")
    return start, end, since, until


def _history_lateness(session, ticket_ids, history):
    """Ghép bước với snapshot cùng transaction, không đoán lại hạn theo SLA hiện tại."""
    snapshots = defaultdict(deque)
    for log in session.scalars(select(AuditLog).where(
        AuditLog.entity == "service_ticket", AuditLog.entity_id.in_([str(i) for i in ticket_ids]),
        AuditLog.action.startswith("service_ticket."),
    ).order_by(AuditLog.id)):
        before, after = log.before or {}, log.after or {}
        key = (log.entity_id, log.at, log.user_id, log.action.removeprefix("service_ticket."),
               before.get("status"), after.get("status"), after.get("assignee_id"))
        snapshots[key].append(before)
    result = {}
    for ticket_id, steps in history.items():
        for step in steps:
            key = (str(ticket_id), step.at, step.actor_id, step.action, step.from_status, step.to_status, step.assignee_id)
            queue = snapshots.get(key)
            before = queue.popleft() if queue else None
            if step.from_status is None:
                result[step.id] = False  # Tạo mới chưa có hạn của bước trước.
            elif before is None or "due_at" not in before:
                result[step.id] = None
            elif before["due_at"] is None:
                result[step.id] = False
            else:
                try:
                    due = datetime.fromisoformat(before["due_at"])
                    result[step.id] = step.at > due if due.tzinfo is not None else None
                except (TypeError, ValueError):
                    result[step.id] = None
    return result


def _report(session, start, end, since, until):
    # D6 cho mở lại nghiệm thu: chỉ tính lần hoàn thành cuối của phiếu hiện vẫn hoàn thành/đóng.
    # Không nhân đôi một phiếu khi hoàn thành lại, không tính phiếu đã hủy hoặc đang mở lại.
    final_steps = select(func.max(ServiceStep.id)).where(
        ServiceStep.to_status.in_(("HOAN_THANH", "KHONG_LAM_DUOC")),
        ServiceStep.action == "transition",
    ).group_by(ServiceStep.ticket_id)
    endings = list(session.scalars(select(ServiceStep).join(ServiceTicket, ServiceTicket.id == ServiceStep.ticket_id).where(
        ServiceStep.id.in_(final_steps), ServiceStep.at >= since, ServiceStep.at < until,
        or_(and_(ServiceStep.to_status == "HOAN_THANH", ServiceTicket.status.in_(("HOAN_THANH", "DA_DONG"))),
            and_(ServiceStep.to_status == "KHONG_LAM_DUOC", ServiceTicket.status == "KHONG_LAM_DUOC")),
    ).order_by(ServiceStep.id)))
    ticket_ids = {step.ticket_id for step in endings}
    history = defaultdict(list)
    for step in session.scalars(select(ServiceStep).where(ServiceStep.ticket_id.in_(ticket_ids)).order_by(ServiceStep.id)):
        history[step.ticket_id].append(step)
    lateness = _history_lateness(session, ticket_ids, history)
    names = dict(session.execute(select(User.id, User.full_name)).all())
    from .. import service_charges
    costs=service_charges.material_costs(session,ticket_ids)
    tickets={t.id:t for t in session.scalars(select(ServiceTicket).where(ServiceTicket.id.in_(ticket_ids)))}
    technicians = {}
    completed_by_day = defaultdict(int)
    for ending in endings:
        row = technicians.setdefault(ending.assignee_id, dict(user_id=ending.assignee_id,
            name=names.get(ending.assignee_id, "Chưa giao"), completed=0, failed=0, durations=[],
            late=0, classified=0, unknown=0))
        if ending.to_status == "HOAN_THANH":
            row['revenue']=row.get('revenue',0)+(tickets[ending.ticket_id].subtotal or 0 if tickets[ending.ticket_id].billing=='THU_TIEN' else 0)
            row['material_cost']=row.get('material_cost',0)+costs.get(ending.ticket_id,0)
            row['completed'] += 1
            completed_by_day[ending.at.astimezone(TZ).date()] += 1
            assignments = [s for s in history[ending.ticket_id] if s.id < ending.id
                           and s.action in ("assign", "reassign") and s.assignee_id == ending.assignee_id]
            if assignments:
                elapsed = (ending.at - assignments[-1].at).total_seconds() / 60
                if elapsed >= 0:
                    row['durations'].append(elapsed)
        else:
            row['failed'] += 1
        flags = [lateness[s.id] for s in history[ending.ticket_id] if s.id <= ending.id]
        if any(flag is True for flag in flags):
            row['late'] += 1
            row['classified'] += 1
        elif flags and all(flag is False for flag in flags):
            row['classified'] += 1
        else:
            row['unknown'] += 1
    now = _now()
    # Đếm lượt theo giờ đến trong kỳ; giờ ở khách là phần thời gian giao với kỳ báo cáo.
    visits = session.scalars(select(ServiceVisit).where(ServiceVisit.started_at < until,
        or_(ServiceVisit.started_at >= since, ServiceVisit.ended_at > since,
            and_(ServiceVisit.ended_at.is_(None), ServiceVisit.started_at < now, since < now))))
    for visit in visits:
        row = technicians.setdefault(visit.technician_id, dict(user_id=visit.technician_id,
            name=names.get(visit.technician_id, 'Nhân viên'), completed=0, failed=0, durations=[],
            late=0, classified=0, unknown=0))
        for key in ('visits', 'visits_done', 'visits_return', 'visits_no_show', 'visit_hours'):
            row.setdefault(key, 0)
        if since <= visit.started_at < until:
            row['visits'] += 1
            row['visits_done'] += visit.outcome == 'XONG'
            row['visits_return'] += visit.outcome == 'HEN_LAI'
            row['visits_no_show'] += visit.outcome == 'KHONG_GAP_KHACH'
        row['visit_hours'] += max(0, (min(visit.ended_at or now, until) - max(visit.started_at, since)).total_seconds()) / 3600
    warranty, previous = aliased(ServiceTicket), aliased(ServiceTicket)
    finishing_tech = select(ServiceStep.assignee_id).where(ServiceStep.ticket_id == previous.id,
        ServiceStep.to_status == 'HOAN_THANH', ServiceStep.from_status.is_distinct_from('HOAN_THANH'),
        ServiceStep.at <= warranty.created_at).order_by(ServiceStep.at.desc(), ServiceStep.id.desc()).limit(1).correlate(previous, warranty).scalar_subquery()
    technician = func.coalesce(finishing_tech, previous.assignee_id)
    for uid, count in session.execute(select(technician, func.count()).select_from(warranty).join(
            previous, previous.id == warranty.warranty_of_id).where(warranty.warranty_basis == 'PHIEU_TRUOC',
            warranty.created_at >= since, warranty.created_at < until).group_by(technician)):
        row = technicians.setdefault(uid, dict(user_id=uid, name=names.get(uid, 'Chưa giao'),
            completed=0, failed=0, durations=[], late=0, classified=0, unknown=0))
        row['warranty_calls'] = count
    for row in technicians.values():
        row.setdefault('revenue',0);row.setdefault('material_cost',0)
        row['margin']=row['revenue']-row['material_cost']
        row.setdefault('warranty_calls', 0)
        for key in ('visits', 'visits_done', 'visits_return', 'visits_no_show', 'visit_hours'):
            row.setdefault(key, 0)
        row['avg_minutes'] = sum(row['durations']) / len(row['durations']) if row['durations'] else None
        row['late_rate'] = 100 * row['late'] / row['classified'] if row['classified'] else None
    local_day = func.date(func.timezone("Asia/Ho_Chi_Minh", ServiceTicket.created_at))
    received = dict(session.execute(select(
        local_day, func.count()
    ).where(ServiceTicket.created_at >= since, ServiceTicket.created_at < until)
      .group_by(local_day)).all())
    daily = []
    day = start
    while day <= end:
        daily.append(dict(day=day.isoformat(), received=received.get(day, 0), completed=completed_by_day[day]))
        day += timedelta(days=1)
    return sorted(technicians.values(), key=lambda row: (row['name'].casefold(), row['user_id'] or 0)), daily


def _paused(session, since, until):
    latest = select(ServiceStep.ticket_id, func.max(ServiceStep.at).label('at')).where(
        ServiceStep.to_status == 'TAM_DUNG').group_by(ServiceStep.ticket_id).subquery()
    return list(session.scalars(select(ServiceTicket).join(latest, latest.c.ticket_id == ServiceTicket.id).where(
        ServiceTicket.status == 'TAM_DUNG', latest.c.at >= since, latest.c.at < until).order_by(latest.c.at, ServiceTicket.id)))


def _report_context(request, session):
    try:
        start, end, since, until = _date_range(request)
    except BusinessError as exc:
        return dict(start=request.query_params.get("from", ""), end=request.query_params.get("to", ""),
                    technicians=[], daily=[], error=exc.message, status=exc.status)
    technicians, daily = _report(session, start, end, since, until)
    selected = request.query_params.get('status', '')
    if selected not in ('', 'TAM_DUNG'):
        raise BusinessError('BAD_STATUS', 'Bộ lọc trạng thái chưa hợp lệ.')
    workshop=service_workshop.queue_query(_now())
    return dict(start=start.isoformat(), end=end.isoformat(), technicians=technicians, daily=daily, error=None,
        suggest_stats=service_suggest.month_stats(session, since, until),
        workshop_overdue=list(session.execute(workshop.where(workshop.selected_columns.overdue.is_(True))).mappings()),selected_status=selected, paused=_paused(session,since,until) if selected else [],
        users=dict(session.execute(select(User.id,User.full_name)).all()))


@router.get("/dieu-phoi/bao-cao")
def report_page(request: Request, user: User = Depends(dispatch_user), session: Session = Depends(get_session)):
    return render(request, "dieu_phoi_bao_cao.jinja", can_cost=can_see_cost(user), **_report_context(request, session))


def _csv_text(value):
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


@router.get("/dieu-phoi/bao-cao.csv")
def report_csv(request: Request, user: User = Depends(dispatch_user), session: Session = Depends(get_session)):
    start, end, since, until = _date_range(request)
    technicians, daily = _report(session, start, end, since, until)
    output = io.StringIO()
    writer = csv.writer(output)
    if request.query_params.get('status') == 'TAM_DUNG':
        names = dict(session.execute(select(User.id, User.full_name)).all())
        writer.writerow(['Số phiếu', 'Thợ', 'Trạng thái', 'Lý do tạm dừng'])
        for row in _paused(session,since,until):
            writer.writerow([row.number, _csv_text(names.get(row.assignee_id,'')), 'Tạm dừng', svc.HOLD_REASONS.get(row.hold_reason,'')])
        return Response("\ufeff" + output.getvalue(), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="tam-dung.csv"', 'Cache-Control':'private, no-store'})
    writer.writerow(["Thợ", "Đơn hoàn thành", "Không làm được", "Thời gian trung bình (phút)", "Tỷ lệ trễ (%)", "Chưa xác định trễ", "Số lượt", "Lượt xong việc", "Lượt hẹn lại", "Lượt không gặp khách", "Tổng giờ ở khách", "Bị gọi bảo hành", "Doanh thu chưa VAT"] + (["Chi phí vật tư", "Chênh lệch"] if can_see_cost(user) else []))
    for row in technicians:
        writer.writerow([_csv_text(row['name']), row['completed'], row['failed'],
                         f"{row['avg_minutes']:.1f}" if row['avg_minutes'] is not None else "",
                         f"{row['late_rate']:.1f}" if row['late_rate'] is not None else "", row['unknown'], row['visits'], row['visits_done'],
                         row['visits_return'], row['visits_no_show'], f"{row['visit_hours']:.2f}", row['warranty_calls'],row['revenue']] + ([row['material_cost'],row['margin']] if can_see_cost(user) else []))
    writer.writerow([])
    writer.writerow(["Ngày", "Đơn nhận", "Đơn hoàn thành"])
    writer.writerows([row['day'], row['received'], row['completed']] for row in daily)
    return Response("\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="bao-cao-dich-vu-{start}-{end}.csv"',
                             "Cache-Control": "private, no-store"})
