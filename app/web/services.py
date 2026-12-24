"""Màn hình D3: đọc danh mục để chọn, mọi thay đổi phiếu đi qua lõi D2."""
import re
from urllib.parse import quote, urlencode
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import attachments, equipment, service_appointments, service_unassign, service_charges, service_dates, service_repeat, service_self_claim, service_suggest, service_visits, service_warranty, technician_returns, zalo_phieu_nhap
from ..config import get_settings
from .. import customers as customer_svc
from .. import service_tickets as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, Product, TechnicianReturn, User, ServiceTicket
from ..schemas import ServiceAssign, ServiceKindSet, ServiceReason, ServiceTicketIn, ServiceTransition
from ..security import has_role
from . import checked_form, render, templates, web_user, nav

from . import next_steps, picked, steps
from . import service_machines

router = APIRouter()
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
STATUSES = {
    "MOI": "Mới", "DA_GIAO": "Đã giao", "DA_NHAN": "Đã nhận", "DA_HEN": "Đã hẹn",
    "DANG_LAM": "Đang làm", "CHO_LINH_KIEN": "Chờ linh kiện", "TAM_DUNG": "Tạm dừng", "HOAN_THANH": "Hoàn thành",
    "DA_DONG": "Đã đóng", "KHONG_LAM_DUOC": "Không làm được", "DA_HUY": "Đã hủy",
}
KINDS = {"SUA_TAI_CHO": "Sửa tại chỗ", "MANG_VE": "Mang về", "BAO_HANH": "Bảo hành", "MUC_DINH_KY": "Mực định kỳ"}
PRIORITIES = {"KHAN": "Khẩn", "GAP": "Gấp", "THUONG": "Thường"}
TRANSITIONS = {
    "DA_NHAN": "Nhận đơn", "DA_HEN": "Hẹn khách", "DANG_LAM": "Đã đến khách", "CHO_LINH_KIEN": "Chờ linh kiện",
    "TAM_DUNG": "Tạm dừng", "HOAN_THANH": "Hoàn thành", "DA_DONG": "Đóng hồ sơ", "KHONG_LAM_DUOC": "Không làm được", "DA_HUY": "Hủy",
}
STEPS = {"create": "Nhận đơn", "depart": "Thợ đi tới khách", "late": "Thợ báo trễ", "assign": "Giao thợ", "reassign": "Giao lại", "set_kind": "Chọn loại dịch vụ", "set_machine": "Chọn máy", "split":"Tách phiếu",
         "transition": "Chuyển trạng thái", "reschedule": "Dời hẹn", "fix_dates": "Sửa ngày phiếu", "cancel": "Hủy", "workshop_handover":"Bàn giao máy về xưởng","quote_approve":"Khách đồng ý","quote_reopen":"Sửa báo giá","quote_custom_price":"Giá riêng phiếu","quote_custom_warranty":"Bảo hành riêng phiếu","quote_price_type":"Đổi loại giá","quote_decline":"Khách không sửa","repair_reported":"Thợ báo sửa xong","repair_failed":"Thợ báo không sửa được","repair_extra":"Thợ báo phát sinh, báo lại khách","quote_reschedule":"Đổi ngày hẹn trả","workshop":"Mang máy về xưởng", "repair_done":"Sửa xong, chờ trả máy", "counter_intake":"Nhận máy tại quầy", "counter_return":"Khách lấy máy tại quầy",
         "transfer_request": "Xin chuyển việc", "transfer_reject": "Từ chối chuyển",
         "no_show": "Không gặp khách", "reopen": "Mở lại", "close": "Đóng hồ sơ", "update_info": "Sửa thông tin phiếu",
         "goods_ok": "Đã nhận đủ hàng", "unassign": "Hủy giao thợ", "goods_short": "Báo thiếu hàng", "expense": "Chi phí phát sinh"}


def local_time(value):
    return value.astimezone(TZ).strftime("%d/%m/%Y %H:%M") if value else "—"


templates.env.filters["service_time"] = local_time
templates.env.filters["service_short"] = lambda value: value.astimezone(TZ).strftime("%d/%m %H:%M") if value else "—"
templates.env.filters["appointment_label"] = service_appointments.label
WORKSHOP_HOLDS = ("CHO_SUA_XUONG", "SUA_XONG_CHO_TRA")
STEP_HOLDS = {"workshop_handover": "CHO_SUA_XUONG", "workshop": "CHO_SUA_XUONG", "counter_intake": "CHO_SUA_XUONG", "quote_approve": "CHO_SUA_XUONG", "quote_reschedule": "CHO_SUA_XUONG",
              "repair_done": "SUA_XONG_CHO_TRA", "quote_decline": "SUA_XONG_CHO_TRA"}


def _field(row, name):
    return row.get(name) if isinstance(row, dict) else getattr(row, name, None)


def status_label(row):
    """Máy ở xưởng hiện đúng bước (Chờ sửa ở xưởng / Sửa xong, chờ trả máy) thay cho chữ Tạm dừng chung chung (TUẤN 27/10/2026)."""
    status, hold = _field(row, "status"), _field(row, "hold_reason")
    if status == "TAM_DUNG" and hold in WORKSHOP_HOLDS:
        return svc.HOLD_REASONS[hold]
    return STATUSES.get(status, status)


def step_status_label(step):
    hold = STEP_HOLDS.get(step.action)
    if step.to_status == "TAM_DUNG" and hold:
        return svc.HOLD_REASONS[hold]
    return STATUSES.get(step.to_status, step.to_status)


templates.env.globals.update(service_status=status_label, step_status=step_status_label, workshop_holds=WORKSHOP_HOLDS, service_statuses=STATUSES, service_kinds={None: 'Chưa phân loại', **KINDS}, service_kind_choices=KINDS,
                             service_priorities=PRIORITIES, step_labels=STEPS, hold_reasons=svc.HOLD_REASONS)


def _own_only(user):
    return "technician" in user.roles and not has_role(user, *svc.CREATORS)


def _technicians(session):
    return list(session.scalars(select(User).where(User.active.is_(True), User.roles.any("technician"))
                               .order_by(User.full_name, User.id)))


def _users(session):
    return dict(session.execute(select(User.id, User.full_name)).all())


def _return_days(now):
    # Nút chọn nhanh ngày hẹn trả máy sửa ở xưởng; ô ngày vẫn chọn được ngày khác.
    from datetime import timedelta
    today=now.astimezone(svc.service_sla.TZ).date();names=['T2','T3','T4','T5','T6','T7','CN']
    return [dict(value=(day:=today+timedelta(days=n)).isoformat(),label='Mai' if n==1 else ('1 tuần' if n==7 else f'{n} ngày'),sub=f"{names[day.weekday()]} {day.strftime('%d/%m')}") for n in (1,2,3,7)]


def _is_overdue(ticket):
    return ticket.status in svc.OPEN and ticket.due_at is not None and ticket.due_at < datetime.now(UTC)


def _version(form):
    try:
        value = int(form.get("version", ""))
        if value < 1:
            raise ValueError
        return value
    except (TypeError, ValueError):
        raise BusinessError("VERSION_REQUIRED", "Thiếu phiên bản phiếu, hãy tải lại trang.")


def _validation_message(exc):
    fields = {"customer_code": "Khách hàng", "kind": "Loại dịch vụ", "priority": "Mức ưu tiên",
              "symptom": "Mô tả lỗi", "assignee_id": "Thợ được giao", "site_id": "Địa điểm",
              "serial": "Serial", "note": "Ghi chú / lý do", "reason": "Lý do", "appointment_at": "Ngày giờ hẹn"}
    error = exc.errors()[0]
    if not error['loc']:
        return str(error.get('ctx', {}).get('error', 'Dữ liệu chưa hợp lệ, hãy kiểm tra lại.'))
    label = fields.get(error["loc"][0], "Dữ liệu")
    return f"{label} chưa hợp lệ, hãy kiểm tra lại."


def _message(exc):
    if isinstance(exc, ValidationError):
        return _validation_message(exc), "BAD_FORM", 400
    # Chỉ đổi chữ cho lỗi thiếu ảnh nghiệm thu; ảnh nhận/trả máy, giao hàng giữ đúng câu báo của mình (lỗi DV-26-00027).
    message = "Cần chụp ảnh sau sửa trước khi hoàn thành" if exc.code == "PHOTO_REQUIRED" and "sau khi sửa" in exc.message else exc.message
    if exc.code == "NEGATIVE_STOCK":
        d = exc.details
        message = f"Không đủ tồn cho {d.get('product', '')} tại kho {d.get('warehouse', '')}: tồn hiện có {d.get('available', '')}, số cần {d.get('requested', '')}."
    return message, exc.code, exc.status


LIST_GROUPS = {
    "moi": ("Chưa giao thợ", ("MOI",)),
    "lam": ("Đang xử lý", ("DA_GIAO", "DA_NHAN", "DA_HEN", "DANG_LAM")),
    "cho": ("Chờ linh kiện · tạm dừng", ("CHO_LINH_KIEN", "TAM_DUNG")),
    "xong": ("Hoàn thành", ("HOAN_THANH", "DA_DONG")),
    "huy": ("Không làm được · hủy", ("KHONG_LAM_DUOC", "DA_HUY")),
}
STATUS_GROUP = {st: key for key, (_, sts) in LIST_GROUPS.items() for st in sts}


def _list_rows(session, rows):
    """Tên khách, số điện thoại, địa điểm, máy cho từng dòng danh sách, mỗi loại một truy vấn."""
    from ..models import CustomerPhone, CustomerSite, Equipment
    codes = {t.customer_code for t in rows}
    customers = dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_(codes))).all()) if codes else {}
    phones = {}
    if codes:
        for code, phone in session.execute(select(CustomerPhone.customer_code, CustomerPhone.phone)
                                           .where(CustomerPhone.customer_code.in_(codes))
                                           .order_by(CustomerPhone.is_contact, CustomerPhone.phone)):
            phones.setdefault(code, phone)
    site_ids = {t.site_id for t in rows if t.site_id}
    sites = dict(session.execute(select(CustomerSite.id, CustomerSite.name).where(CustomerSite.id.in_(site_ids))).all()) if site_ids else {}
    serials = {t.serial for t in rows if t.serial}
    machines = dict(session.execute(select(Equipment.serial, equipment.name_column()).outerjoin(Product, Product.code == Equipment.product_code)
                                    .where(Equipment.serial.in_(serials))).all()) if serials else {}
    return customers, phones, sites, machines


def _service_today() -> date:
    return svc._now().astimezone(TZ).date()


def _received_range(tu: str, den: str):
    """Ngày nhận từ–đến (giờ VN). Ô sai định dạng thì bỏ qua; đảo ngược thì đổi chỗ.
    Trả (ngày từ, ngày đến, mốc giờ bắt đầu, mốc giờ kết thúc không tính)."""
    def parse(value):
        try:
            return date.fromisoformat(value[:10]) if value else None
        except ValueError:
            return None
    start, end = parse(tu), parse(den)
    if start and end and start > end:
        start, end = end, start
    begin = datetime.combine(start, datetime.min.time(), tzinfo=TZ) if start else None
    stop = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=TZ) if end else None
    return start, end, begin, stop


def _date_presets():
    today = _service_today()
    return [("Hôm nay", today, today), ("Hôm qua", today - timedelta(days=1), today - timedelta(days=1)),
            ("7 ngày", today - timedelta(days=6), today), ("Tháng này", today.replace(day=1), today)]


def _vn_range(start, end):
    fmt = lambda d: d.strftime("%d/%m/%Y")
    if start and end:
        return fmt(start) if start == end else f"{fmt(start)} – {fmt(end)}"
    return f"từ {fmt(start)}" if start else f"đến {fmt(end)}"


@router.get("/dich-vu")
def listing(request: Request, q: str = "", status: str = "", assignee_id: str = "", overdue: bool = False,
            phan: int = 0, nhom: str = "", loai: str = "", trang: str = "", so: str = "", tu: str = "", den: str = "",
            user: User = Depends(web_user), session: Session = Depends(get_session)):
    from . import paging
    q = q[:200]
    day_from, day_to, received_from, received_to = _received_range(tu, den)
    tu, den = (day_from.isoformat() if day_from else ""), (day_to.isoformat() if day_to else "")
    own_only = _own_only(user)
    unassigned = assignee_id == "chua" and not own_only
    selected = int(assignee_id) if assignee_id.isdigit() and len(assignee_id) <= 18 else None
    kind = svc._ANY if not loai else (None if loai == "chua" else loai)
    if loai and loai != "chua" and loai not in KINDS:
        kind, loai = svc._ANY, ""
    group = nhom if nhom in LIST_GROUPS else ""
    status = status if status in STATUSES else ""
    filters = dict(assignee_id=selected, overdue=overdue, q=q, kind=kind, unassigned=unassigned,
                   received_from=received_from, received_to=received_to)
    counts = svc.count_by_status(session, user, **filters)
    if status:
        statuses, total = (status,), counts.get(status, 0)
    elif group:
        statuses = LIST_GROUPS[group][1]
        total = sum(counts.get(st, 0) for st in statuses)
    else:
        statuses, total = None, sum(counts.values())
    query = dict(q=q, status=status, nhom=group, assignee_id=assignee_id if (selected or unassigned) else "",
                 loai=loai, overdue="1" if overdue else "", tu=tu, den=den)
    page = paging.build(trang, so, total, query)
    rows = svc.search(session, user, None, selected, overdue, q, page["size"], statuses=statuses, kind=kind,
                      unassigned=unassigned, offset=page["offset"], by_priority=group in ("moi", "lam"),
                      received_from=received_from, received_to=received_to) if total else []
    customers, phones, sites, machines = _list_rows(session, rows)
    ctx = dict(rows=rows, q=q, selected_status=status, selected_group=group, selected_assignee=selected,
               unassigned=unassigned, selected_kind=loai, overdue=overdue, page=page,
               customers=customers, phones=phones, sites=sites, machines=machines, users=_users(session),
               is_overdue=_is_overdue, status_group=STATUS_GROUP, own_only=own_only)
    if phan:
        return render(request, "dich_vu_dong.jinja", **ctx)
    # Ô số và tab: ô số đếm toàn bộ phiếu (chỉ giới hạn theo quyền), tab đếm theo bộ lọc đang chọn.
    everything = svc.count_by_status(session, user)
    overdue_all = sum(svc.count_by_status(session, user, overdue=True).values())
    urgent_new = session.scalar(select(func.count()).select_from(svc._search_stmt(user, "MOI").where(ServiceTicket.priority == "KHAN").subquery()))
    def group_count(source, key):
        return sum(source.get(st, 0) for st in LIST_GROUPS[key][1])
    base = {k: v for k, v in query.items() if k not in ("nhom", "status")}
    from urllib.parse import urlencode
    def link(**changes):
        merged = {k: v for k, v in {**base, **changes}.items() if v}
        return "/dich-vu" + ("?" + urlencode(merged) if merged else "")
    # Đợt 6: ô đếm, tab, chip lọc theo khuôn danh sách chung (ui.tiles, ui.list_tabs, ui.filter_chips).
    tiles = [
        dict(label="Chưa giao thợ", n=group_count(everything, "moi"), href="/dich-vu?nhom=moi", on=group == "moi" and not overdue,
             sub=f"{urgent_new} phiếu Khẩn" if urgent_new else "Không có phiếu Khẩn"),
        dict(label="Đang xử lý", n=group_count(everything, "lam"), href="/dich-vu?nhom=lam", on=group == "lam" and not overdue,
             sub=f"{everything.get('DANG_LAM', 0)} phiếu đang làm"),
        dict(label="Quá hạn", n=overdue_all, href="/dich-vu?overdue=1", on=overdue and not group, tone="huy" if overdue_all else "",
             sub="Cần xử lý trước" if overdue_all else "Không có phiếu trễ"),
        dict(label="Chờ linh kiện · tạm dừng", n=group_count(everything, "cho"), href="/dich-vu?nhom=cho", on=group == "cho" and not overdue,
             sub=f"{everything.get('CHO_LINH_KIEN', 0)} chờ linh kiện"),
    ]
    tabs = [dict(label="Tất cả", n=sum(counts.values()), href=link(), on=not group and not status)] + [
        dict(label=label, n=group_count(counts, key), href=link(nhom=key), on=key == group and not status) for key, (label, _) in LIST_GROUPS.items()]
    technicians = [] if own_only else _technicians(session)
    chips = []
    if unassigned:chips.append(dict(label="Chưa giao thợ", href=link(assignee_id="")))
    elif selected:chips.append(dict(label=f"Thợ: {ctx["users"].get(selected, "")}", href=link(assignee_id="")))
    if loai:chips.append(dict(label="Chưa phân loại" if loai == "chua" else f"Loại: {KINDS[loai]}", href=link(loai="")))
    if overdue:chips.append(dict(label="Quá hạn", href=link(overdue="")))
    if tu or den:chips.append(dict(label=f"Ngày nhận: {_vn_range(day_from, day_to)}", href=link(tu="", den="")))
    keep = {k: v for k, v in query.items() if k in ("nhom", "status")}
    def date_link(start, end):
        return link(**keep, tu=start.isoformat(), den=end.isoformat())
    presets = [dict(label=label, href=date_link(a, b), on=(day_from, day_to) == (a, b)) for label, a, b in _date_presets()]
    return render(request, "dich_vu_ds.jinja", **ctx, tiles=tiles, tabs=tabs, link=link, chips=chips, clear_href=link(assignee_id="", loai="", overdue="", tu="", den=""),
                  technicians=technicians, tu=tu, den=den, date_presets=presets,
                  heading="Việc của tôi" if own_only else "Dịch vụ",
                  can_create=has_role(user, *svc.CREATORS), can_receivables=nav.allowed(user, "/dich-vu/can-thu"))


def _detail(request, session, user, ticket_id, form=None, failed_action="", error=None, error_code="", status=200, photo_form=None, charge_shown=None, recovered_form=None, warranty_form=None, receipt_form=None, receipt_decision=None, failed_receipt_id=None, failed_receipt_action="", part_form=None, custody_shown=None, technician_view=False, completion_form=None, return_form=None, workshop_form=None, machine_form=None, xg_form=None):
    from .recovered_parts import detail_context as recovered_context
    from .custody import context as custody_context
    from .parts import detail_context as part_context
    from .charges import detail_context
    from .receipts import ticket_context
    t = svc.load(session, user, ticket_id)
    technician_view = technician_view or getattr(request.state,'technician_return',False)
    if technician_view:
        from .technician import owned
        owned(session,user,ticket_id)
    dispatcher = has_role(user, *svc.DISPATCHERS) and not technician_view
    own = "technician" in user.roles and t.assignee_id == user.id and t.status not in ('HOAN_THANH','DA_DONG')
    targets = sorted(svc.FLOW.get(t.status, ()), key=lambda s: list(STATUSES).index(s)) if dispatcher or own else []
    at_workshop=t.status=='TAM_DUNG' and t.hold_reason=='CHO_SUA_XUONG'
    if at_workshop:targets=['DA_HUY'] if dispatcher else []
    targets=[target for target in targets if target!='DA_DONG']
    if t.status=='TAM_DUNG':
        targets=[s for s in targets if not (s=='DA_HEN' and (not dispatcher or t.hold_reason!='SUA_XONG_CHO_TRA')) and not (s=='DANG_LAM' and t.hold_reason=='SUA_XONG_CHO_TRA')]
    if dispatcher and t.status in svc.CANCELLABLE:
        if "DA_HUY" not in targets: targets.append("DA_HUY")
    if t.status == 'DA_NHAN' and t.appointment_at and (dispatcher or own):
        targets = [x for x in targets if x != 'DA_HEN'] + ['DANG_LAM']
    labels = dict(TRANSITIONS)
    labels["DA_HUY"] = "Hủy đơn"
    labels["CHO_LINH_KIEN"] = "Chờ linh kiện ngoài"  # Đợt 5: khác "Xin linh kiện từ kho" (yêu cầu kho cấp)
    if t.status in ("CHO_LINH_KIEN", "TAM_DUNG"):
        labels["DANG_LAM"] = "Tiếp tục làm"
    if t.status in ('HOAN_THANH','DA_DONG'):
        labels["DANG_LAM"] = "Mở lại"
    if t.status == "DANG_LAM":
        labels["DA_HEN"] = "Khách hẹn lại"
    if t.status == "DA_HEN":
        labels["DA_HEN"] = "Dời hẹn"
    can_no_show = (dispatcher or own) and (t.status == "DA_HEN" or (t.status == "DA_NHAN" and t.appointment_at is not None))
    visible_actions = {"transition:" + target for target in targets}
    visible_actions.update(("workshop","repair-done","schedule-return","kind","machine"))
    if at_workshop or (technician_view and t.status=='DANG_LAM'):visible_actions.add('xg1')
    if can_no_show:
        visible_actions.add("no-show")
    if dispatcher and t.status in ('MOI','DA_GIAO','DA_NHAN','DA_HEN'): visible_actions.add('reschedule')
    if dispatcher and t.status in svc.ASSIGNABLE:
        visible_actions.add("assign")
    if own and t.status in svc.OPEN and not t.transfer_request:
        visible_actions.add("transfer-request")
    if dispatcher and t.transfer_request:
        visible_actions.add("transfer-reject")
    retained_fields = [(key, str(value)) for key, value in (form or {}).items()
                       if key in {"version", "assignee_id", "to_status", "note", "reason", "appointment_at", "hold_reason"}]
    # D1 là danh mục chỉ đọc; phiếu và lịch sử luôn được tải qua lõi D2.
    from ..models import CustomerSite
    site = session.get(CustomerSite, t.site_id) if t.site_id else None
    from ..models import SalesOrder
    linked_orders=list(session.scalars(select(SalesOrder).where(SalesOrder.service_ticket_id==t.id)))
    if not has_role(user,'dispatcher','sales','warehouse','finance'):
        linked_orders=[o for o in linked_orders if o.delivery_assignee_id==user.id]
    returning = technician_returns.proposal(session,t) if t.status in svc.OPEN else dict(rows=[],warehouses=[],warehouse=None)
    return_rows = return_form if return_form is not None else returning['rows']
    from ..service_workshop import warranty_free
    from . import technician as technician_web
    from .. import service_tech_create
    tech_pending = t.tech_created and t.confirmed_at is None and t.status != 'DA_HUY'
    ctx = dict(tech_pending=tech_pending,tech_flags=service_tech_create.flags(session,t) if tech_pending else [],lead_sources=service_tech_create.SOURCES,dispatcher=dispatcher,at_workshop=at_workshop,xg_panel=dispatcher and t.status=='TAM_DUNG' and t.hold_reason in ('CHO_SUA_XUONG','SUA_XONG_CHO_TRA'),workshop_free=warranty_free(t),xg_chips=technician_web.REPORT_CHIPS['MANG_VE'],xg_results=technician_web.REPAIR_RESULTS,workshop_return_days=_return_days(svc._now()),workshop_today=svc._now().astimezone(svc.service_sla.TZ).date().isoformat(),xg_form=xg_form or {},warranty_terms=service_warranty.terms(session,t),can_set_kind=t.status in svc.OPEN and (dispatcher or own) and not (at_workshop and not dispatcher),workshop_form=workshop_form or {},can_schedule_return=dispatcher and t.status=='TAM_DUNG' and t.hold_reason=='SUA_XONG_CHO_TRA',technician_cancel_allowed=own and not dispatcher and t.status in ('DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'),needs_appointment=svc.needs_appointment(t),appointment_choices=service_appointments.choices(svc._now()), appointment_return_choices=service_appointments.choices(svc._now(),True),
                  can_reschedule=dispatcher and t.status in ('MOI','DA_GIAO','DA_NHAN','DA_HEN'),
                  can_edit_info=dispatcher and t.status in svc.OPEN,
                  can_fix_dates=service_dates.can_fix(user,t),ticket_dates=service_dates.current(session,t),today_iso=svc._now().astimezone(svc.service_sla.TZ).date().isoformat(),
                  info_sites=list(session.scalars(select(CustomerSite).where(CustomerSite.customer_code==t.customer_code,CustomerSite.active.is_(True)).order_by(CustomerSite.name))) if dispatcher and t.status in svc.OPEN else [],
                  return_rows=return_rows, return_warehouses=returning['warehouses'],
                  return_names=dict(session.execute(select(Product.code,Product.name).where(Product.code.in_([r['product_code'] for r in return_rows]))).all()),
                  ticket_returns=list(session.scalars(select(TechnicianReturn).where(TechnicianReturn.ticket_id==t.id))),
                  receipt_error=receipt_form is not None, completion_form=completion_form or {}, warranty=service_warranty.info(session,t),
                  warranty_children=list(session.scalars(select(ServiceTicket).where(ServiceTicket.warranty_of_id==t.id).order_by(ServiceTicket.id))),
                  warranty_form=warranty_form or {}, can_relink=dispatcher and t.kind=='BAO_HANH' and t.status in svc.OPEN,
                  **recovered_context(session,user,t,recovered_form), visits=service_visits.list_for(session,t.id), visit_outcomes=service_visits.OUTCOMES, can_no_show=can_no_show, linked_orders=linked_orders, can_add_sale=has_role(user,'sales') and t.status in svc.OPEN, t=t, customer=session.get(Customer, t.customer_code), site=site,
                  files=attachments.list_for(session, user, "service_ticket", str(t.id)),
                  next_step=next_steps.service(session,user,t),can_upload=has_role(user, *svc.CREATORS) or own,
                  can_hide=dispatcher, photo_form=photo_form or {},
                  users=_users(session), technicians=_technicians(session) if dispatcher else [],
                  counts=svc.open_counts(session) if dispatcher else {},
                  can_assign=dispatcher and t.status in svc.ASSIGNABLE and not at_workshop,
                  unassign_block=service_unassign.blocked(session, t) if dispatcher and t.status in svc.ASSIGNABLE and t.status!='MOI' and not at_workshop else '', unassign_reasons=service_unassign.REASONS,
                  unassigned_now=request.query_params.get('huy_giao')=='1',
                  tech_ranks={r['id']: r for r in service_suggest.rank(session, t)} if dispatcher and t.status in svc.ASSIGNABLE and not at_workshop else {},
                  can_request_transfer=own and t.status in svc.OPEN and not t.transfer_request and not at_workshop,
                  can_reject_transfer=dispatcher and bool(t.transfer_request), transitions=targets,
                  transition_labels=labels, is_overdue=_is_overdue,
                  appointment_value=t.appointment_at.astimezone(TZ).strftime("%Y-%m-%dT%H:%M") if t.appointment_at else "",
                  form=form or {}, failed_action=failed_action, error=error, error_code=error_code,
                  retained_fields=retained_fields if error and failed_action not in visible_actions else [],
                  saved=request.query_params.get("da_luu") == "1" and not error, status=status,
                  **detail_context(session, user, t, charge_shown),
                  **part_context(session, user, t, part_form),
                  **custody_context(session,user,t,custody_shown),
                  **ticket_context(session,user,t,receipt_form,receipt_decision,failed_receipt_id,failed_receipt_action))
    ctx.update(service_machines.context(session,user,t,machine_form))
    # Báo giá sửa chữa đợt 3 (mẫu M3/M4 14/11/2026): thợ kiểm tra máy, điều phối áp giá bảng giá vào phiếu.
    from .. import repair_inspection as rinsp
    ctx['quoter']=svc.can_quote(user)
    from .. import service_workshop as _sw
    ctx['ws_report']=_sw.reported(session,[t.id]).get(t.id) if at_workshop else None
    ctx['ws_fail']=_sw.failed(session,[t.id]).get(t.id) if at_workshop else None
    ctx['ws_change']=at_workshop and _sw.can_change_repairer(session,user,t)
    ctx['ws_repairers']=[dict(id=u.id,name=u.full_name,load=n) for u,n in _sw.repairers(session) if u.id!=t.assignee_id] if ctx['ws_change'] else []
    ctx['ws_reasons']=_sw.CHANGE_REASONS
    ctx['can_reopen_quote']=at_workshop and _sw.can_reopen_quote(user,t)
    # In lại báo giá ở bước sau (TUẤN chọn 26/11/2026): lần khách đồng ý, không có thì lần mới nhất.
    from .. import repair_quotes as _rqs
    ctx['rq_print_vid']=None
    if svc.can_quote(user):
        _vs=_rqs.versions(session,t.id)
        _pick=next((v for v in _vs if v.status=='DONG_Y'),None) or (_vs[0] if _vs else None)
        ctx['rq_print_vid']=_pick.id if _pick is not None else None
    ctx['rq_inspect']=rinsp.can_inspect(user) and rinsp.is_waiting(t) and not t.quote_approved_at
    ctx['rq_done']=request.query_params.get('da_kiem_tra')==str(t.id)
    ctx['rq_applied']=request.query_params.get('da_ap_gia')=='1' and not error
    if ctx['xg_panel'] and t.hold_reason=='CHO_SUA_XUONG':
        from .repair_inspection import panel_context
        ctx.update(panel_context(session,user,t))
    else:
        ctx.update(rq=None,rq_warranty=None)
    if dispatcher:
        from .. import nhan_vien_ao
        ctx['virtual_note']=nhan_vien_ao.ticket_note(session,t)
        ctx['virtual_undone']=request.query_params.get('hoan_tac')=='1'
    if not technician_view:
        from .customer_overview import _service_next
        ctx['svc_next']=_service_next(t,ctx['users'],session)
        # Đợt 4 (TUẤN duyệt 18/11/2026): khung tóm tắt có nút Gọi khách; số người liên hệ của địa điểm trước, rồi số của khách.
        from ..models import CustomerPhone
        site_phone=ctx.get('site').contact_phone if ctx.get('site') is not None and getattr(ctx.get('site'),'contact_phone',None) else None
        ctx['svc_phone']=site_phone or session.scalar(select(CustomerPhone.phone).where(CustomerPhone.customer_code==t.customer_code)
                                                     .order_by(CustomerPhone.is_contact.desc(),CustomerPhone.phone).limit(1))
        ctx['workflow']=steps.service(t)
        ctx['check_heading']=''
        ctx['primary_checks']=steps.service_checks(session,t,ctx['next_step']['primary'] if ctx['next_step'] else None)
        if t.status=='HOAN_THANH':ctx['primary_checks']=[]  # waiting to close never blocks reporting receipts
    ctx['auto_close_checks']=steps.service_checks(session,t,None) if t.status=='HOAN_THANH' else []
    from .. import service_goods
    ctx.update(goods=service_goods.state(session,t),goods_last=service_goods.last_step(session,t),goods_reasons=service_goods.SHORT_REASONS)
    from .. import service_expenses
    from ..models import Attachment
    from .chi_phi import context as expense_context,photos_for
    expenses=service_expenses.for_ticket(session,t.id)
    if technician_view:expenses=[e for e in expenses if e.technician_id==user.id]  # thợ chỉ thấy khoản mình ghi
    ctx.update(expenses=expenses,expense_photos=photos_for(session,expenses),expense_kinds=service_expenses.KINDS,expense_statuses=service_expenses.STATUSES,
        expense_payers=service_expenses.PAYERS,expense_vat_rates=service_expenses.VAT_RATES,
        can_add_expense=technician_view and t.assignee_id==user.id and t.status in service_expenses.OPEN_WORK)
    if not technician_view:  # TUẤN duyệt 16/11/2026: văn phòng ghi chi phí phát sinh nội bộ + Lãi phiếu (GĐ/KT)
        ctx['exp']=expense_context(session,user,ticket=t,values=form if failed_action=='expense' else None,
            error=error if failed_action=='expense' else None,error_code=error_code if failed_action=='expense' else '')
    if technician_view:
        from .technician import detail_context as technician_context
        ctx.update(technician_context(session,user,t,ctx))
    # Ghi chú phiếu AI (15/11/2026): lưu ý từ lịch sử máy, khách; chỉ đọc.
    from .. import ghi_chu_phieu
    ctx['ai_notes']=ghi_chu_phieu.notes(session,user,ticket=t) if t.status!='DA_HUY' else []
    if not ctx.get('qr_url'):
        # QR chuyển khoản (08/11/2026): thợ đưa khách quét ngay khi đang làm, trước cả bước hoàn thành.
        from .. import vietqr
        ctx['qr_url']=f'/qr/dich-vu/{t.id}' if t.status not in ('DA_HUY',) and vietqr.company_account(session) else ''
    return render(request, 'tho_phieu.jinja' if technician_view else 'dich_vu_chi_tiet.jinja', **ctx)


# Đường dẫn /moi và các ô tìm/chọn được đăng ký trước /{ticket_id} ở cuối module.


def _intake_info(session, customer_code, machines, user=None):
    """Màn Nhận đơn mới: mỗi máy có hạn bảo hành, lần sửa cuối, phiếu đang mở/đang giữ máy; kèm các phiếu chưa xong của khách."""
    if not customer_code:
        return dict(machine_info={}, open_tickets=[], last_service=None, main_phone='')
    serials = [eq.serial for eq, _ in machines]
    busy, last = {}, {}
    if serials:
        for number, serial in session.execute(select(ServiceTicket.number, ServiceTicket.serial).where(ServiceTicket.serial.in_(serials),
                ServiceTicket.status.in_(svc.OPEN)).order_by(ServiceTicket.id)):
            busy.setdefault(serial, number)
        last = dict(session.execute(select(ServiceTicket.serial, func.max(ServiceTicket.created_at)).where(ServiceTicket.serial.in_(serials),
                ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG'))).group_by(ServiceTicket.serial)).all())
    held_ids = {eq.custody_ticket_id for eq, _ in machines if eq.custody_location != 'TAI_KHACH' and eq.custody_ticket_id is not None}
    held_numbers = dict(session.execute(select(ServiceTicket.id, ServiceTicket.number).where(ServiceTicket.id.in_(held_ids))).all()) if held_ids else {}
    today = svc._now().astimezone(TZ).date()
    info = {}
    for eq, _ in machines:
        held = held_numbers.get(eq.custody_ticket_id) if eq.custody_location != 'TAI_KHACH' and eq.custody_ticket_id is not None else None
        info[eq.serial] = dict(busy=held or busy.get(eq.serial), held=bool(held), last=last[eq.serial].astimezone(TZ).date() if eq.serial in last else None,
                               warranty=None if eq.warranty_until is None else eq.warranty_until >= today,
                               void=eq.warranty_void_on, void_reason=eq.warranty_void_reason)
    open_rows = list(session.scalars(select(ServiceTicket).where(ServiceTicket.customer_code == customer_code, ServiceTicket.status.in_(svc.OPEN))
                                     .order_by(ServiceTicket.id.desc()).limit(4)))
    # Ghi chú phiếu AI (15/11/2026): lưu ý theo khách hiện ngay, lưu ý từng máy hiện khi tick máy đó.
    from .. import ghi_chu_phieu
    cfg = ghi_chu_phieu.settings(session)
    ai_notes = ghi_chu_phieu.notes(session, user, customer_code=customer_code, cfg=cfg, part='customer') if cfg is not None else []
    machine_notes = {eq.serial: ghi_chu_phieu.notes(session, user, customer_code=customer_code, serial=eq.serial, cfg=cfg, part='machine')
                     for eq, _ in machines[:40]} if cfg is not None else {}
    # Đợt 4b (TUẤN duyệt 18/11/2026): khung "Lần trước" + máy lần trước xếp đầu (máy sửa gần nhất trước).
    last_service = service_repeat.last_service(session, customer_code) if user is not None and has_role(user, *svc.CREATORS) and not _ink_only(user) else None
    machines.sort(key=lambda row: (row[0].serial not in (last_service or {}).get('serials', []), -(info[row[0].serial]['last'].toordinal() if info[row[0].serial]['last'] else 0)))
    from ..models import CustomerPhone
    main_phone = session.scalar(select(CustomerPhone.phone).where(CustomerPhone.customer_code == customer_code)
                                .order_by(CustomerPhone.is_contact.desc(), CustomerPhone.phone).limit(1)) or ''
    return dict(machine_info=info, open_tickets=open_rows, ai_notes=ai_notes, machine_notes={k: v for k, v in machine_notes.items() if v}, last_service=last_service, main_phone=main_phone)


def _choices(session, customer_code):
    from ..models import CustomerSite, Equipment, Product
    sites = list(session.scalars(select(CustomerSite).where(CustomerSite.customer_code == customer_code,
                                 CustomerSite.active.is_(True)).order_by(CustomerSite.id))) if customer_code else []
    # F4: máy ngoài danh mục (không có mã hàng) cũng phải chọn được khi nhận đơn, cùng cách lấy tên với service_machines.
    machines = list(session.execute(select(Equipment, equipment.name_column()).outerjoin(Product, Product.code == Equipment.product_code)
                                    .where(Equipment.customer_code == customer_code, Equipment.active.is_(True))
                                    .order_by(Equipment.serial))) if customer_code else []
    return sites, machines


def _ink_only(user):
    # TUẤN 06/11/2026: kinh doanh không vào Phiếu dịch vụ, chỉ được nhận đơn Mực định kỳ.
    return has_role(user, *svc.CREATORS) and not nav.allowed(user, '/dich-vu')


def _new_form(request, session, data=None, error=None, error_code="", status=200, draft=None):
    data = data or {"customer_code": "", "site_id": "", "serial": "", "kind": "", "priority": "THUONG", "symptom": "", "warranty_of_id": ""}
    customer = session.get(Customer, data['customer_code']) if data['customer_code'] else None
    sites, machines = _choices(session, data['customer_code'])
    if not error:
        if 'site_id' not in data and len(sites)==1: data['site_id']=str(sites[0].id)
        # TUẤN 05/11: không tự chọn máy cũ của khách; người nhận đơn tự bấm chọn máy (hoặc để trống).
    can_create=has_role(request.state.user, *svc.CREATORS)
    ink_only=_ink_only(request.state.user)
    if ink_only: data['kind']='MUC_DINH_KY'
    repeat = service_repeat.last_ink(session, customer.code) if customer and can_create else []
    data.setdefault('site_keep', '1')
    return render(request, "dich_vu_moi.jinja", **_intake_info(session, customer.code if customer else '', machines, request.state.user), draft=draft, repeat=repeat, ink_only=ink_only, appointment_choices=service_appointments.choices(svc._now()), auto_appointment=service_appointments.label(*service_appointments.auto(session,svc._now())), auto_rule=service_appointments.auto_rule(), next_step=next_steps.block(next_steps.form("Nhận đơn","service-create","/dich-vu/moi")) if can_create else None,d=data, customer_card=picked.customer_cards(session,request.state.user,[customer]).get(customer.code) if customer else None, customer_name=customer.name if customer else "",
                  sites=sites, sites_main_address=customer.address if customer else '', machines=machines, warranty_selected=session.get(ServiceTicket,int(data['warranty_of_id'])) if str(data.get('warranty_of_id','')).isdigit() else None, error=error, error_code=error_code, status=status,
                  can_create_machine=service_machines.can_create(request.state.user),can_create=can_create,can_assign_new=has_role(request.state.user,*svc.DISPATCHERS),self_claim_minutes=service_self_claim.minutes(),technicians=_technicians(session) if has_role(request.state.user,*svc.DISPATCHERS) else [])


@router.get("/dich-vu/tim-khach")
def pick_customer(request: Request, q: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    rows=[c for c in customer_svc.search(session,q[:200]) if c.status=="DANG_DUNG"]
    return render(request,"dich_vu_chon_khach.jinja",rows=rows,customer_cards=picked.customer_cards(session,user,rows))


@router.get("/dich-vu/chon-khach")
def pick_choices(request: Request, customer_code: str = "", hg: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    sites, machines = _choices(session, customer_code)
    customer = session.get(Customer, customer_code[:50]) if customer_code else None
    repeat = service_repeat.last_ink(session, customer.code) if customer and has_role(user, *svc.CREATORS) else []
    d = dict(site_id=str(sites[0].id) if len(sites)==1 else '', serial='', site_keep='1')
    if hg and service_machines.can_create(user):
        # Đổi khách khi nhận đơn từ báo giá nhiều máy: giữ các khung máy đã điền sẵn.
        from .. import quick_quotes
        try:
            nm = quick_quotes.ticket_machines(quick_quotes.load_open(session, user, hg), service_machines.MAX_NEW)
        except BusinessError:
            nm = []
        if nm:
            d.update(create_machine='1', nm=nm, hg_machines=str(len(nm)))
    return render(request, "dich_vu_chon_may.jinja", **_intake_info(session, customer.code if customer else '', machines, user), repeat=repeat, can_create_machine=service_machines.can_create(user),sites=sites, machines=machines, sites_main_address=customer.address if customer else '', d=d)


@router.get("/dich-vu/moi")
def new(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    if 'tiep_theo' in request.query_params:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy trang này.', status=404)
    nhap = request.query_params.get('nhap', '')
    if nhap:
        # Phiếu nháp từ Zalo: điền sẵn khách/loại/lỗi/hẹn; máy và thợ để điều phối tự chọn.
        draft = zalo_phieu_nhap.check_open(session, user, _draft_id(nhap))
        return _new_form(request, session, zalo_phieu_nhap.prefill(session, draft, svc._now()), draft=draft)
    hg = request.query_params.get('hg', '')
    if hg:
        # Báo giá nhanh (đợt 2, 14/11/2026): khách đồng ý, hẹn thợ tới kiểm tra; điền sẵn khách + mô tả lỗi.
        from .. import quick_quotes
        quick = quick_quotes.load_open(session, user, hg)
        if _ink_only(user):
            raise BusinessError('INK_ONLY', 'Kinh doanh chỉ nhận đơn Mực định kỳ. Hãy chuyển thành phiếu nhận máy hoặc nhờ điều phối hẹn thợ.', status=403)
        c = session.get(Customer, quick.customer_code) if quick.customer_code else None
        code = c.code if c and c.status == 'DANG_DUNG' else ''
        data = dict(customer_code=code, kind='SUA_TAI_CHO', priority='THUONG',
                    symptom=quick_quotes.ticket_symptom(quick), warranty_of_id='', hg=str(quick.id))
        nm = quick_quotes.ticket_machines(quick, service_machines.MAX_NEW)
        if nm and service_machines.can_create(user):
            # Báo giá nhiều máy: điền sẵn mỗi máy một khung máy mới, lưu thì mỗi máy một phiếu (TUẤN 22/12/2026).
            data.update(create_machine='1', nm=nm, hg_machines=str(len(nm)))
        return _new_form(request, session, data)
    bh = request.query_params.get('bao_hanh', '')
    if bh.isdigit() and len(bh) <= 18 and not _ink_only(user):
        # Bảo hành sửa chữa (Care, TUẤN duyệt 19/11/2026): nhận máy bảo hành từ phiếu cũ, điền sẵn khách/địa điểm/máy/phiếu gốc.
        parent = session.get(ServiceTicket, int(bh))
        owner = session.get(Customer, parent.customer_code) if parent else None
        if parent and parent.status in ('HOAN_THANH', 'DA_DONG') and owner and owner.status == 'DANG_DUNG':
            return _new_form(request, session, dict(customer_code=owner.code, site_id=str(parent.site_id or ''), serial=parent.serial or '',
                                                    kind='BAO_HANH', priority='THUONG', symptom='', warranty_of_id=str(parent.id)))
    chosen = session.get(Customer, request.query_params.get('customer_code','')[:50]) if request.query_params.get('customer_code') else None
    if chosen and chosen.status == 'DANG_DUNG':
        # Quay về từ màn tạo/chọn khách: chọn sẵn khách, để _new_form tự chọn địa điểm duy nhất (máy không chọn sẵn).
        return _new_form(request, session, dict(customer_code=chosen.code, kind='', priority='THUONG', symptom='', warranty_of_id=''))
    return _new_form(request, session)


def _draft_id(raw) -> int:
    raw = str(raw or '').strip()
    if not raw.isdigit() or len(raw) > 18:
        raise BusinessError('NOT_FOUND', 'Không có phiếu nháp này.', status=404)
    return int(raw)


INK_NOTE='Giao mực định kỳ'


def _ink_shown(session,form):
    # Dòng mực đã chọn ở màn nhận đơn (mã, số lượng gõ, tên) để vẽ lại khi lỗi.
    from ..models import Product
    codes=[str(c).strip()[:16] for c in form.getlist('ink_code')][:40];qtys=[str(q).strip()[:20] for q in form.getlist('ink_qty')]
    names=dict(session.execute(select(Product.code,Product.name).where(Product.code.in_(codes))).all()) if codes else {}
    return [(c,qtys[i] if i<len(qtys) else '',names.get(c,'')) for i,c in enumerate(codes)]


def _ink_lines(form):
    from decimal import Decimal,InvalidOperation
    codes,qtys=form.getlist('ink_code'),form.getlist('ink_qty')
    if len(codes)!=len(qtys):raise BusinessError('BAD_FORM','Dòng mực chưa đủ dữ liệu.')
    lines=[]
    for c,q in zip(codes,qtys):
        try:qty=Decimal(str(q).strip().replace(',','.'))
        except InvalidOperation:raise BusinessError('BAD_QTY',f'Số lượng mực {c} chưa hợp lệ.')
        if not qty.is_finite() or qty<=0 or qty>Decimal('100000') or qty!=qty.quantize(Decimal('0.001')):raise BusinessError('BAD_QTY',f'Số lượng mực {c} phải lớn hơn 0.')
        lines.append((str(c).strip()[:16],qty))
    return lines


@router.get("/dich-vu/moi/tim-muc")
def ink_pick(request: Request, q: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import products
    from ..models import Warehouse
    from .parts import _stocks
    svc._require(user, svc.CREATORS, "Chỉ người nhận đơn được chọn mực.")
    rows = products.search(session, q[:200], active_only=True, limit=20)
    warehouses = [w.code for w in session.scalars(select(Warehouse).where(Warehouse.kind == 'KHO', Warehouse.active.is_(True)).order_by(Warehouse.code))]
    return render(request, 'linh_kien_chon.jinja', rows=rows, warehouses=warehouses, own_code=None, ink_pick=True,
                  stocks=_stocks(session, [r.code for r in rows], warehouses))


@router.post("/dich-vu/moi")
def create(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    # TUẤN duyệt mẫu 14/11/2026: nhận nhiều máy một lần (mỗi máy một phiếu), địa điểm khác nhập tay, lỗi riêng từng máy.
    data = {key: str(form.get(key, "")) for key in ("customer_code", "site_id", "serial", "kind", "priority", "symptom", "warranty_of_id", "appointment_at", "appointment_slot", "appointment_choice", "assignee_id", "create_machine", "tu_nhan", "site_address", "site_contact", "site_phone", "site_keep")}
    data['ink']=_ink_shown(session,form);data['ink_price']=str(form.get('ink_price',''))[:20]
    picks=[str(v).strip() for v in form.getlist('pick') if str(v).strip()][:svc.MAX_INTAKE_MACHINES+1]
    if not picks and data['serial'].strip():picks=[data['serial'].strip()]
    data['picks']=picks
    data['own']={serial:str(form.get('own_'+serial,'')).strip()[:500] for serial in picks}
    nm_own=[str(v).strip()[:500] for v in form.getlist('nm_own')]
    if data['create_machine']=='1':
        data['nm']=[dict(row,own=nm_own[i] if i<len(nm_own) else '') for i,row in enumerate(service_machines.shown_new(form))]
    if data['kind']=='MUC_DINH_KY' and not data['symptom'].strip():data['symptom']=INK_NOTE
    ink_only=_ink_only(request.state.user)
    nhap=str(form.get('nhap','')).strip();draft=None
    hg=str(form.get('hg','')).strip()[:18]
    try:
        if nhap: draft=zalo_phieu_nhap.check_open(session,request.state.user,_draft_id(nhap))
        if ink_only and data['kind']!='MUC_DINH_KY': raise BusinessError('INK_ONLY','Kinh doanh chỉ nhận đơn Mực định kỳ.')
        appointment, slot = service_appointments.parse(form,svc._now(),required=False)
        if appointment is None:
            # Không chọn hẹn: app tự điền theo giờ lên đơn (TUẤN 17/12/2026).
            if str(form.get('appointment_choice',''))=='GIO':
                raise BusinessError('APPOINTMENT_REQUIRED','Nhập ngày giờ hẹn, hoặc chọn Tự động.')
            appointment, slot = service_appointments.auto(session,svc._now())
        # Form cũ (một máy mới, ô new_*) vẫn nhận; màn mới gửi các khung nm_*.
        news=(service_machines.new_machines(form) if form.getlist('nm_idx') else [service_machines.new_machine(form)]) if data['create_machine']=='1' else []
        new_site=None
        if data['site_id']=='NEW':
            from ..schemas import CustomerSiteIn
            address=data['site_address'].strip()
            if len(address)<5: raise BusinessError('BAD_SITE','Địa điểm khác: nhập địa chỉ nơi thợ đến (ít nhất 5 ký tự).')
            new_site=CustomerSiteIn(name=address[:200],address=address[:2000],contact_name=data['site_contact'].strip()[:200],contact_phone=data['site_phone'].strip()[:32])
        body = ServiceTicketIn(customer_code=data['customer_code'],site_id=int(data['site_id']) if data['site_id'].isdigit() and len(data['site_id'])<=18 else None,
                               kind=data['kind'],priority=data['priority'],symptom=data['symptom'],warranty_of_id=data['warranty_of_id'] or None,
                               appointment_at=appointment,appointment_slot=slot)
        if data['site_id'] not in ('','NEW') and body.site_id is None: raise BusinessError('BAD_SITE','Địa điểm chưa hợp lệ.')
        ink=_ink_lines(form) if body.kind=='MUC_DINH_KY' else []
        price=str(form.get('ink_price','')).strip() if body.kind=='MUC_DINH_KY' else ''
        if price:
            from ..technician_work import money
            price=money(price)
        assignee=str(form.get('assignee_id','')).strip()
        if assignee and (not assignee.isdigit() or len(assignee)>18 or int(assignee)<1): raise BusinessError('BAD_ASSIGNEE','Thợ được chọn chưa hợp lệ.')
        tickets=svc.create_intake(session,request.state.user,body,picks=picks,new_machines=news,own_symptoms=data['own'],new_symptoms=nm_own[:len(news)],
                                  new_site=new_site,keep_site=data['site_keep']=='1',assignee_id=int(assignee) if assignee else None,
                                  ink=ink,ink_price=price or None,self_claim=data['tu_nhan']=='1')
        t=tickets[0]
    except (BusinessError, ValidationError) as exc:
        error, code, status = _message(exc)
        if draft is None and nhap and isinstance(exc, BusinessError):
            raise
        if hg: data['hg']=hg
        return _new_form(request, session, data, error, code, status, draft=draft)
    if draft is not None:
        zalo_phieu_nhap.mark_created(session, request.state.user, draft.id, t)
    if hg:
        from .. import quick_quotes
        quick_quotes.mark_converted(session, request.state.user, hg, t)
    if ink_only:
        return RedirectResponse(f"/khach-hang/nhac-muc?da_tao={quote(t.number)}", status_code=303)
    target=f"/dich-vu/{t.id}?da_luu=1"
    if len(tickets)>1: target+='&nhan='+','.join(x.number for x in tickets)
    return RedirectResponse(target, status_code=303)


@router.get('/dich-vu/tim-bao-hanh')
def warranty_suggestions(request: Request, customer_code: str = '', serial: str = '', q: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    svc._require(user, svc.CREATORS, 'Chỉ người nhận đơn hoặc điều phối được tìm phiếu bảo hành.')
    rows = service_warranty.suggestions(session, customer_code, svc._serial(serial), q[:200])
    return render(request, 'bao_hanh_chon.jinja', rows=rows,
        completions={t.id: service_warranty.completion(session,t) for t in rows},
        today=service_warranty.today(), warranty_tz=TZ, warranty_days=get_settings().service_warranty_days,
        users=_users(session))


@router.get("/dich-vu/{ticket_id}")
def detail(request: Request, ticket_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _detail(request, session, user, ticket_id)


def _workshop_materials(form):
    codes,quantities=form.getlist('material_product'),form.getlist('material_qty')
    if len(codes)!=len(quantities):
        raise BusinessError('BAD_FORM','Dòng vật tư chưa đủ dữ liệu.')
    return [dict(product_code=str(c),qty=str(q)) for c,q in zip(codes,quantities)]


@router.post('/tho/phieu/{ticket_id}/mang-ve-xuong')
@router.post('/dich-vu/{ticket_id}/mang-ve-xuong')
def workshop_bring(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    from .. import service_workshop
    from ..schemas import CustodyIntake
    from .custody import _accessory_values
    from .technician import owned
    user=request.state.user;owned(session,user,ticket_id)
    shown=dict(condition_note=str(form.get('condition_note','')),accessories=[str(v) for v in form.getlist('accessories')],accessories_note=str(form.get('accessories_note','')))
    try:
        shown['materials']=_workshop_materials(form)
        # Giữ nguyên dữ liệu thợ đã nhập cho từng máy của chuyến khi có lỗi.
        shown['trip_raw']={key:[str(v) for v in form.getlist(key)] for key in form if key.startswith('trip-')}
        shown['trip_picks']=[str(v) for v in form.getlist('trip_pick')] if form.get('trip_choose')=='1' else None
        trip_ids=set()
        for key in form:
            match=re.fullmatch(r'trip-([0-9]+)-(version|machine_version|accessories|accessories_note|condition_note)',key)
            if key.startswith('trip-') and match is None:
                raise BusinessError('BAD_TRIP','Trường nhận máy theo chuyến chưa hợp lệ.')
            if match:
                if len(match[1])>18:raise BusinessError('BAD_TRIP','Số phiếu trong chuyến chưa hợp lệ.')
                trip_ids.add(int(match[1]))
        if form.get('trip_choose')=='1':
            # TUẤN 13/11/2026: chỉ mang về máy thợ tick "Mang về cùng chuyến"; máy sửa xong tại chỗ ở lại.
            picked={int(v) for v in form.getlist('trip_pick') if str(v).isdigit() and len(str(v))<=18}
            trip_ids&=picked
        if trip_ids:
            from ..schemas import WorkshopTripItem
            trip_ids.add(ticket_id)
            items=[]
            for n in sorted(trip_ids):
                prefix=f'trip-{n}-'
                generic=n==ticket_id and prefix+'machine_version' not in form
                field=lambda name: name if generic else prefix+name
                items.append(WorkshopTripItem(ticket_id=n,version=_version(form) if generic else form.get(prefix+'version'),
                    machine_version=form.get(field('machine_version')),accessories=_accessory_values(form,field('accessories')),
                    accessories_note=str(form.get(field('accessories_note'),'')),condition_note=str(form.get(field('condition_note'),''))))
            shown['trip_items']=[item.model_dump(mode='json') for item in items]
            service_workshop.bring_trip(session,user,ticket_id,_version(form),items,shown['materials'])
        else:
            body=CustodyIntake(version=form.get('machine_version'),accessories=_accessory_values(form),
                condition_note=shown['condition_note'],accessories_note=shown['accessories_note'])
            service_workshop.bring(session,user,ticket_id,_version(form),body,shown['materials'],to_workshop=True)
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,failed_action='workshop',error=message,error_code=code,status=status,technician_view=True,workshop_form=shown)
    # Máy đã giao Kho kỹ thuật, phiếu rời màn thợ: về Hôm nay.
    return RedirectResponse('/tho',status_code=303)


@router.post('/dich-vu/{ticket_id}/sua-xong-cho-tra')
def workshop_repaired(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    from .. import service_workshop
    from .technician import owned,after_post,report_fields
    user=request.state.user;owned(session,user,ticket_id)
    shown={key:str(form.get(key,'')) for key in ('customer_amount','collection_mode','free_reason')}
    try:
        shown['materials']=_workshop_materials(form)
        fault,fix,report=report_fields(form);shown.update(report)
        service_workshop.repair_done(session,user,ticket_id,_version(form),shown['customer_amount'],shown['collection_mode'],
            shown['free_reason'],shown['materials'],fault,fix)
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,failed_action='repair-done',error=message,error_code=code,status=status,completion_form=shown,technician_view=True)
    return after_post(request,session,user,ticket_id,f'/tho/phieu/{ticket_id}?da_luu=1')


@router.post('/dich-vu/{ticket_id}/hen-tra-may')
def workshop_schedule(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    from .. import service_workshop
    user=request.state.user;svc._require(user,svc.DISPATCHERS,'Chỉ điều phối được hẹn trả máy.')
    try:
        appointment,slot=service_appointments.parse(form,svc._now())
        ident=str(form.get('assignee_id',''))
        if not ident.isdigit():raise BusinessError('BAD_ASSIGNEE','Chọn thợ đi trả máy.')
        service_workshop.schedule_return(session,user,ticket_id,_version(form),appointment,slot,int(ident),str(form.get('note','')))
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=form,failed_action='schedule-return',error=message,error_code=code,status=status)
    return RedirectResponse(f'/dich-vu/{ticket_id}?da_luu=1',status_code=303)


@router.post('/dich-vu/{ticket_id}/them-may')
@router.post('/tho/phieu/{ticket_id}/them-may')
def add_machines(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    """TUẤN 13/11/2026: "+ Thêm máy của khách" trên phiếu đã có máy; mỗi máy thêm một phiếu tách, cùng thợ."""
    user=request.state.user
    technician_view=request.url.path.startswith('/tho/') and 'technician' in user.roles
    shown=dict(add_picks=[str(v) for v in form.getlist('add_pick')],nm=service_machines.shown_new(form),add_open=True)
    try:
        serials,news=service_machines.add_picks(form)
        split=svc.add_machines(session,user,ticket_id,_version(form),serials,news)
    except (BusinessError,ValidationError) as exc:
        if isinstance(exc,BusinessError) and exc.status in (403,404):
            return render(request,'loi.jinja',error=exc,status=exc.status)
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,failed_action='add_machine',error=message,error_code=code,status=status,
                       technician_view=technician_view,machine_form=shown)
    target=f'/tho/phieu/{ticket_id}' if technician_view else f'/dich-vu/{ticket_id}'
    return RedirectResponse(target+'?da_luu=1&tach='+','.join(t.number for t in split),status_code=303)


@router.post('/dich-vu/{ticket_id}/may')
@router.post('/tho/phieu/{ticket_id}/may')
def set_machine(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    user=request.state.user
    technician_view=request.url.path.startswith('/tho/') and 'technician' in user.roles
    shown={key:str(form.get(key,'')) for key in service_machines.FORM_FIELDS}
    shown['machine_picks']=[str(v) for v in form.getlist('machine_pick')]
    shown['nm']=service_machines.shown_new(form)
    split=[]
    try:
        picks=[str(v) for v in form.getlist('machine_pick')]
        if len(picks)>=2 or ('NEW' in picks and form.getlist('nm_idx')):
            serials,news=service_machines.multiple(form)
            split=svc.set_machines(session,user,ticket_id,_version(form),serials,new_machines=news)[1:]
        else:
            svc.set_machine(session,user,ticket_id,service_machines.body(form,_version(form)))
    except (BusinessError,ValidationError) as exc:
        if isinstance(exc,BusinessError) and exc.status in (403,404):
            return render(request,'loi.jinja',error=exc,status=exc.status)
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,failed_action='machine',error=message,error_code=code,status=status,
                       technician_view=technician_view,machine_form=shown)
    target=f'/tho/phieu/{ticket_id}?da_luu=1' if technician_view else f'/dich-vu/{ticket_id}?da_luu=1'
    if split:target+='&tach='+','.join(t.number for t in split)
    return RedirectResponse(target,status_code=303)


@router.post('/dich-vu/{ticket_id}/kind')
def set_kind(request: Request, ticket_id: int, form=Depends(checked_form), session: Session=Depends(get_session)):
    user=request.state.user
    # F5 (báo cáo đồng bộ 25/10/2026): đổi loại tại chỗ, không tải lại trang để không mất tiền/nội dung/vật tư đang nhập.
    inline=request.headers.get('x-inline')=='1'
    try:
        t=svc.set_kind(session,user,ticket_id,ServiceKindSet(kind=form.get('kind'),version=_version(form)))
    except (BusinessError,ValidationError) as exc:
        error,code,status=_message(exc)
        if inline:
            return JSONResponse(dict(error=error,code=code),status_code=status)
        if isinstance(exc,BusinessError) and exc.status in (403,404):
            return render(request,'loi.jinja',error=exc,status=exc.status)
        return _detail(request,session,user,ticket_id,form,failed_action='kind',error=error,error_code=code,status=status)
    if inline:
        from .. import form_keys
        return JSONResponse(dict(ok=True,version=t.version,form_key=form_keys.form_key(),kind=t.kind,label=KINDS[t.kind]))
    from .technician import after_post
    return after_post(request,session,user,ticket_id,f'/dich-vu/{ticket_id}?da_luu=1')


@router.post("/dich-vu/{ticket_id}/{action}")
def action(request: Request, ticket_id: int, action: str, background: BackgroundTasks, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    if ('technician' in user.roles and (form.get('appointment_choice') or (form.get('to_status')=='DA_HUY' and not has_role(user,*svc.DISPATCHERS)))):
        from .technician import owned
        owned(session,user,ticket_id)
    # Người chỉ nhận giữ máy bị 403 khi sửa phiếu; thợ ngoài cuộc vẫn 404.
    svc._get(session, user, ticket_id, lock=True)
    failed_action = "transition:" + str(form.get("to_status", "")) if action == "transition" else action
    try:
        if form.get("appointment_choice") == "LAN_SAU":
            raise BusinessError("BAD_APPOINTMENT", "Khung hẹn chưa hợp lệ.")
        version = _version(form)
        if action == "assign":
            body = ServiceAssign(assignee_id=form.get('assignee_id'), version=version, note=form.get('note', ''))
            note = body.note or ''
            # Gợi ý thợ (TUẤN 05/11/2026): form gửi kèm thợ app đã gợi ý để thống kê theo gợi ý / chọn khác.
            tip = str(form.get('goi_y', '')).strip()
            if tip.isdigit() and len(tip) <= 18:
                tag = service_suggest.assign_note(session, int(tip), int(body.assignee_id), str(form.get('ly_do_khac', '')))
                if tag:
                    note = f"{tag}. {note.strip()}" if note.strip() else tag
            # B4 (TUẤN duyệt mẫu 09/12/2026): phiếu chưa có hẹn thì hộp Giao thợ gửi kèm hẹn khách.
            appointment, slot = (service_appointments.parse(form, svc._now()) if form.get('appointment_choice') or form.get('appointment_at') else (None, None))
            svc.assign(session, user, ticket_id, body.assignee_id, body.version, note, appointment, slot, require_appointment=True)
            back = str(form.get('quay_ve', ''))
            if back.startswith('/dieu-phoi') and '//' not in back and '\\' not in back and len(back) < 200:
                t_number = session.scalar(select(ServiceTicket.number).where(ServiceTicket.id == ticket_id))
                tech_name = session.scalar(select(User.full_name).where(User.id == int(body.assignee_id)))
                sep = '&' if '?' in back else '?'
                return RedirectResponse(back + sep + urlencode(dict(da_giao=f'{t_number} cho {tech_name}')), status_code=303)
        elif action == 'huy-giao-tho':
            # Hủy giao thợ (TUẤN duyệt mẫu 21/11/2026): phiếu về chưa giao thợ, báo thợ cũ qua Zalo.
            _, old_id, label = service_unassign.unassign(session, user, ticket_id, version, str(form.get('ly_do', '')), str(form.get('note', '')))
            background.add_task(service_unassign.notify, ticket_id, old_id, label)
            return RedirectResponse(f'/dich-vu/{ticket_id}?huy_giao=1', status_code=303)
        elif action == 'reschedule':
            appointment, slot = service_appointments.parse(form,svc._now())
            svc.reschedule(session,user,ticket_id,version,appointment,slot,str(form.get('note','')))
        elif action in ("transition", "no-show"):
            if action=='transition' and form.get('to_status')=='DA_HUY' and not has_role(user,*svc.DISPATCHERS):
                technician_returns.cancel_by_technician(session,user,ticket_id,version,str(form.get('note','')),return_lines(form) if form.getlist('return_product') else None)
                from .technician import after_post
                return after_post(request,session,user,ticket_id,f'/dich-vu/{ticket_id}?da_luu=1')
            slot = None
            appointment = str(form.get("appointment_at", "")).strip()
            if appointment:
                try:
                    value = datetime.fromisoformat(appointment)
                except ValueError:
                    raise BusinessError("BAD_APPOINTMENT", "Ngày giờ hẹn chưa hợp lệ.")
                # datetime-local không có múi giờ: luôn gửi giờ Việt Nam +07:00 tới lõi.
                appointment = value.replace(tzinfo=TZ).isoformat() if value.tzinfo is None else value.isoformat()
            if form.get('appointment_choice') or form.get('appointment_slot'):
                value, slot = service_appointments.parse(form,svc._now())
                appointment = value.isoformat()
            body = ServiceTransition(appointment_slot=slot, to_status="DA_HEN" if action == "no-show" else form.get('to_status'), version=version,
                                     note=form.get('note', ''), appointment_at=appointment or None, hold_reason=str(form.get("hold_reason", "")))
            if action == "no-show":
                svc.no_show(session, user, ticket_id, body.version, body.note, body.appointment_at, body.appointment_slot)
            else:
                svc.transition(session, user, ticket_id, body.to_status, body.version, body.note, body.appointment_at, body.hold_reason, body.appointment_slot)
                if body.to_status == 'DANG_LAM' and form.get('gps_lat'):
                    service_visits.record_arrival(session, user, ticket_id, form.get('gps_lat'), form.get('gps_lng'), form.get('gps_accuracy'))
        elif action == 'update-info':
            raw_site = str(form.get('site_id', '')).strip()
            try:
                site_id = int(raw_site) if raw_site else None
            except ValueError:
                raise BusinessError('BAD_SITE', 'Địa điểm không hợp lệ.')
            svc.update_info(session, user, ticket_id, version, str(form.get('symptom', '')), str(form.get('priority', '')), site_id)
        elif action == 'fix-dates':
            # Sửa ngày phiếu (TUẤN duyệt 26/11/2026): chỉ giám đốc, ô trống = giữ ngày cũ.
            def _day(key):
                raw = str(form.get(key, '') or '').strip()
                if not raw:
                    return None
                try:
                    return date.fromisoformat(raw)
                except ValueError:
                    raise BusinessError('BAD_DATE', 'Ngày chưa hợp lệ.')
            service_dates.fix_dates(session, user, ticket_id, version, _day('ngay_nhan'), _day('ngay_xong'), _day('ngay_chot'),
                                    str(form.get('reason', '')))
        elif action in ("transfer-request", "transfer-reject"):
            body = ServiceReason(reason=form.get('reason', ''), version=version)
            fn = svc.request_transfer if action == "transfer-request" else svc.reject_transfer
            fn(session, user, ticket_id, body.reason, body.version)
        else:
            raise BusinessError("NOT_FOUND", "Không tìm thấy thao tác này.", status=404)
    except (BusinessError, ValidationError) as exc:
        error, code, status = _message(exc)
        return _detail(request, session, user, ticket_id, form, failed_action, error, code, status, return_form=return_lines(form, photos=False) if form.getlist("return_product") else None)
    from .technician import after_post
    return after_post(request,session,user,ticket_id,f"/dich-vu/{ticket_id}?da_luu=1")


@router.post("/dich-vu/{ticket_id}/anh/tai")
async def photo_upload(request: Request, ticket_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.load(session, user, ticket_id)
    tag = str(form.get("tag", ""))
    try:
        if tag not in ("TRUOC", "SAU", "KHAC"):
            raise BusinessError("BAD_TAG", "Hãy chọn ảnh trước, ảnh sau sửa hoặc tệp khác.")
        upload = form.get("file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            raise BusinessError("EMPTY_FILE", "Hãy chọn ảnh hoặc tệp cần tải.")
        limit = get_settings().max_upload_mb * 1024 * 1024
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise BusinessError("FILE_TOO_LARGE", "Tệp quá lớn.", {"max_mb": get_settings().max_upload_mb})
        if tag in ("TRUOC", "SAU") and data.startswith(b"%PDF-"):
            raise BusinessError("BAD_FILE_TYPE", "Ảnh trước và ảnh sau sửa phải là ảnh JPEG, PNG hoặc WEBP.")
        attachments.add(session, user, "service_ticket", str(ticket_id), tag, upload.filename, data)
    except BusinessError as exc:
        return _detail(request, session, user, ticket_id, error=exc.message, error_code=exc.code,
                       status=exc.status, photo_form={"tag": tag})
    from .technician import after_post
    return after_post(request,session,user,ticket_id,f"/dich-vu/{ticket_id}?da_luu=1#anh")


@router.post("/dich-vu/{ticket_id}/anh/{attachment_id}/an")
def photo_hide(request: Request, ticket_id: int, attachment_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.load(session, user, ticket_id)
    # D5 giới hạn quyền ẩn tại màn hình này hơn API D4 (API còn cho người tải tự ẩn).
    if not has_role(user, "dispatcher"):
        raise BusinessError("FORBIDDEN", "Chỉ điều phối hoặc giám đốc được ẩn ảnh.", status=403)
    files = attachments.list_for(session, user, "service_ticket", str(ticket_id))
    if attachment_id not in {a.id for a in files}:
        raise BusinessError("NOT_FOUND", "Không tìm thấy tệp của phiếu này.", status=404)
    try:
        attachments.hide(session, user, attachment_id, str(form.get("reason", "")), _version(form))
    except BusinessError as exc:
        return _detail(request, session, user, ticket_id, error=exc.message, error_code=exc.code, status=exc.status,
                       photo_form={"attachment_id": attachment_id, "reason": str(form.get("reason", "")),
                                   "version": form.get("version", "")})
    from .technician import after_post
    return after_post(request,session,user,ticket_id,f"/dich-vu/{ticket_id}?da_luu=1#anh")


@router.get("/dich-vu/{ticket_id}/bien-ban")
def acceptance_report(request: Request, ticket_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Biên bản nghiệm thu và bàn giao máy một phiếu (TUẤN duyệt mẫu 23/11/2026)."""
    from . import bien_ban
    from .lists import _today
    t = svc.load(session, user, ticket_id)
    return render(request, "dich_vu_bien_ban.jinja", year=_today().year, **bien_ban.single_context(session, user, t))


@router.get("/dich-vu/{ticket_id}/bien-ban-gop")
def acceptance_report_group(request: Request, ticket_id: int, p: list[int] = Query(default=[]), chon: int = 0,
                            user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Biên bản gộp nhiều máy của một khách: chưa chọn máy thì ra màn chọn (máy cùng chỗ đã sửa xong chọn sẵn)."""
    from . import bien_ban
    from .lists import _today
    from ..models import Equipment, Product
    t = svc.load(session, user, ticket_id)
    error = ''
    if p and not chon:
        try:
            return render(request, "dich_vu_bien_ban_gop.jinja", year=_today().year, **bien_ban.group_context(session, user, t, p))
        except BusinessError as exc:
            error = exc.message
    rows = bien_ban.candidates(session, user, t)
    serials = [x.serial for x, _, _ in rows if x.serial]
    names = dict(session.execute(select(Equipment.serial, equipment.name_column()).outerjoin(Product, Product.code == Equipment.product_code)
                                 .where(Equipment.serial.in_(serials))).all()) if serials else {}
    return render(request, "dich_vu_bien_ban_chon.jinja", t=t, customer=session.get(Customer, t.customer_code), error=error,
                  rows=[(x, ready, same, names.get(x.serial, '')) for x, ready, same in rows])


@router.get("/dich-vu/{ticket_id}/phieu-nhan-may")
def intake_print(request: Request, ticket_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return intake_print_page(request, session, svc.load(session, user, ticket_id), back=f"/dich-vu/{ticket_id}")


def intake_print_page(request, session, t, back):
    """Phiếu tiếp nhận máy: lần nhận máy đầu tiên của phiếu (thợ nhận tại khách, hoặc quầy nhận máy khách mang tới)."""
    from ..config import get_settings
    from ..models import CustomerSite, Equipment, EquipmentCustody, Product
    from .. import equipment_custody
    intake = session.scalar(select(EquipmentCustody).where(EquipmentCustody.ticket_id == t.id, EquipmentCustody.status == 'DA_NHAN',
                                                           EquipmentCustody.location.in_(('THO_GIU', 'KHO_KY_THUAT'))).order_by(EquipmentCustody.id).limit(1))
    if intake is None:
        raise BusinessError('NO_INTAKE', 'Phiếu chưa nhận máy của khách, chưa có phiếu tiếp nhận.', status=404)
    machine = session.get(Equipment, t.serial) if t.serial else None
    product = session.get(Product, machine.product_code) if machine and machine.product_code else None
    receiver = session.get(User, intake.holder_id or intake.confirmed_by or intake.created_by)
    from .. import vietqr
    return render(request, "dich_vu_nhan_may_in.jinja", t=t, intake=intake, customer=session.get(Customer, t.customer_code), company=get_settings(),
                  back=back, qr=vietqr.for_document(session, t.number, t.total) if t.total and t.billing != 'MIEN_PHI' else None, site=session.get(CustomerSite, t.site_id) if t.site_id else None, machine=machine,
                  machine_name=equipment.display_name(machine, product) if machine else '', receiver=receiver.full_name if receiver else '',
                  accessories=', '.join(equipment_custody.ACCESSORIES.get(code, code) for code in intake.accessories),
                  locations=equipment_custody.LOCATIONS, watermark='ĐÃ HỦY' if t.status == 'DA_HUY' else '')


def return_lines(form, photos=True):
    from ..config import get_settings
    from starlette.datastructures import UploadFile
    codes=form.getlist('return_product');quantities=form.getlist('return_qty');warehouses=form.getlist('return_warehouse')
    if not len(codes)==len(quantities)==len(warehouses): raise BusinessError('BAD_LINE','Dòng trả kho chưa đủ thông tin.')
    rows=[]
    for i,(code,qty,warehouse) in enumerate(zip(codes,quantities,warehouses)):
        row=dict(product_code=str(code),qty=str(qty),to_warehouse_code=str(warehouse),
            condition=str(form.get(f'return_condition_{i}','TOT')),damage_reason=str(form.get(f'return_damage_reason_{i}','')))
        upload=form.get(f'return_photo_{i}')
        if photos and isinstance(upload,UploadFile) and upload.filename:
            row['photo']=dict(filename=upload.filename,data=upload.file.read(get_settings().max_upload_mb*1024*1024+1))
        rows.append(row)
    return rows


@router.post('/tho/phieu/{ticket_id}/ban-giao-xuong')
def workshop_handover(request:Request,ticket_id:int,form=Depends(checked_form),session:Session=Depends(get_session)):
    from .. import service_workshop
    from ..schemas import CustodyHandover
    user=request.state.user;shown={k:str(form.get(k,'')) for k in ('version','machine_version','location','partner_name','expected_back')}
    try:
        try:machine_version=int(shown['machine_version'])
        except ValueError:raise BusinessError('VERSION_REQUIRED','Tải lại máy trước khi bàn giao.')
        body=CustodyHandover(version=machine_version,location=shown['location'],partner_name=shown['partner_name'],expected_back=shown['expected_back'] or None)
        service_workshop.hand_to_workshop(session,user,ticket_id,_version(form),body)
    except (BusinessError,ValidationError) as exc:
        if isinstance(exc,BusinessError) and exc.status in (403,404):return render(request,'loi.jinja',error=exc,status=exc.status)
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=shown,failed_action='xg1',error=message,error_code=code,status=status,technician_view=True,xg_form=shown)
    return RedirectResponse('/tho?da_luu=1',status_code=303)


@router.post('/dich-vu/{ticket_id}/xuong/{action}')
def workshop_dispatch(request:Request,ticket_id:int,action:str,background:BackgroundTasks,form=Depends(checked_form),session:Session=Depends(get_session)):
    from datetime import date
    from .. import service_workshop
    from . import technician as technician_web
    user=request.state.user
    svc._require(user,svc.DISPATCHERS,'Chỉ điều phối được xử lý sửa ở xưởng.')
    shown={k:str(form.get(k,'')) for k in ('version','promised_return_on','note','repaired_by','mode','reason','fee','fault','fix','warranty_months','warranty_scope','assignee_id','repairer')};shown['action']=action
    try:
        version=_version(form)
        if action=='dong-y':
            try:day=date.fromisoformat(shown['promised_return_on'])
            except ValueError:raise BusinessError('BAD_APPOINTMENT','Chọn ngày hẹn trả hợp lệ.')
            try:repairer=int(shown['repairer']) if shown['repairer'] else None
            except ValueError:raise BusinessError('BAD_ASSIGNEE','Chọn thợ sửa trong danh sách.')
            service_workshop.quote_approve(session,user,ticket_id,version,day,shown['note'],repairer_id=repairer)
        elif action=='khong-sua':
            service_workshop.quote_decline(session,user,ticket_id,version,shown['mode'],shown['fee'],shown['reason'])
        elif action=='sua-xong':
            try:repairer=int(shown['repaired_by']) if shown['repaired_by'] else None
            except ValueError:raise BusinessError('REPAIRER_REQUIRED','Chọn thợ đã sửa máy.')
            try:months=int(shown['warranty_months']) if shown['warranty_months'] else None
            except ValueError:raise BusinessError('WARRANTY_REQUIRED','Chọn số tháng bảo hành hợp lệ.')
            fault,fix=shown['fault'],shown['fix']
            if not fix:  # màn xưởng mới: kết quả bằng nút + chip (phương án A); fault ẩn giữ lỗi ghi lúc báo giá
                chips,fix,rep=technician_web.report_fields(form);fault=chips or fault
                shown.update(repair_result=rep['repair_result'],fix_extra=rep['fix_extra'],picked=rep['fault']+rep['work'])
            service_workshop.workshop_repaired(session,user,ticket_id,version,repairer,shown['mode'],shown['reason'],fault,fix,months,shown['warranty_scope'])
        elif action=='sua-bao-gia':
            # Sửa báo giá sau khi khách đồng ý (TUẤN chọn 26/11/2026): về bước Báo giá, gửi lần mới.
            service_workshop.reopen_quote(session,user,ticket_id,version,shown['reason'])
            background.add_task(service_workshop.notify_quote_reopen,ticket_id)
            return RedirectResponse(f'/dich-vu/{ticket_id}?sua_bao_gia=1',status_code=303)
        elif action=='doi-tho':
            ident=shown['assignee_id']
            if not ident.isascii() or not ident.isdigit() or len(ident)>18:raise BusinessError('BAD_ASSIGNEE','Chọn thợ sửa.')
            _,old_id=service_workshop.change_repairer(session,user,ticket_id,version,int(ident),shown['reason'],shown['note'])
            background.add_task(service_workshop.notify_repairer,ticket_id,old_id)
            return RedirectResponse(f'/dich-vu/{ticket_id}?doi_tho_sua=1#doi-tho-sua',status_code=303)
        else:raise BusinessError('NOT_FOUND','Không có thao tác này.',status=404)
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=shown,failed_action=action if action in ('doi-tho','sua-bao-gia') else 'xg1',error=message,error_code=code,status=status,xg_form=shown)
    return RedirectResponse(f'/dich-vu/{ticket_id}?da_luu=1',status_code=303)
