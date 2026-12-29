"""Phiếu dịch vụ (D2): nhận đơn, giao thợ, chuyển trạng thái có hạn xử lý. Màn hình chỉ gọi các hàm ở đây.

Quyền kiểm tại lõi: điều phối giao và hủy; thợ chỉ thấy và chuyển phiếu được giao cho mình.
Mỗi thay đổi ghi một dòng service_steps (chỉ thêm) và một dòng audit_log trong cùng transaction.
"""
import re
from datetime import UTC, datetime

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from . import audit, service_sla, service_visits
from .config import get_settings
from .doc_numbers import next_number
from .errors import BusinessError
from .models import SERVICE_PRIORITIES, Customer, CustomerSite, Equipment, EquipmentCustody, SalesReceipt, ServiceStep, ServiceTicket, User
from .schemas import ServiceKindSet, ServiceMachineSet, ServiceTicketIn, ServiceTicketOut
from .security import has_role
from .stock_docs import _transaction
from .text import fold
from . import search as tim

CREATORS = ("dispatcher", "sales", "reception")
DISPATCHERS = ("dispatcher",)
# Duyệt giá sửa xưởng, gửi khách, ghi khách trả lời: kinh doanh hoặc giám đốc (TUẤN 17/11/2026); kho/điều phối chỉ kiểm tra máy.
QUOTERS = ("sales",)


def can_quote(user: User) -> bool:
    """Màn báo giá nằm trong phiếu dịch vụ (cần quyền điều phối để mở khung xưởng) nên người duyệt cần cả hai."""
    return has_role(user, *QUOTERS) and has_role(user, *DISPATCHERS)
TECHNICIAN = "technician"

OPEN = ("MOI", "DA_GIAO", "DA_NHAN", "DA_HEN", "DANG_LAM", "CHO_LINH_KIEN", "TAM_DUNG")
# Ô "Không có serial" trên máy mới: app cấp mã tạm MT-yy-nnnnn.
TEMP_SERIAL = "__MA_TAM__"
CLOSED = ("HOAN_THANH", "DA_DONG", "KHONG_LAM_DUOC", "DA_HUY")
# Trạng thái đích ngoài giao thợ; điều phối còn được hủy các trạng thái CANCELLABLE.
FLOW = {
    "DA_GIAO": {"DA_NHAN"},
    "DA_NHAN": {"DA_HEN", "KHONG_LAM_DUOC"},
    "DA_HEN": {"DA_HEN", "DANG_LAM", "KHONG_LAM_DUOC"},  # DA_HEN -> DA_HEN là dời lịch hẹn
    "DANG_LAM": {"DA_HEN", "HOAN_THANH", "CHO_LINH_KIEN", "TAM_DUNG", "KHONG_LAM_DUOC", "DA_HUY"},
    "CHO_LINH_KIEN": {"DANG_LAM", "KHONG_LAM_DUOC", "DA_HUY"},
    "TAM_DUNG": {"DANG_LAM", "DA_HEN", "KHONG_LAM_DUOC", "DA_HUY"},
    "HOAN_THANH": {"DANG_LAM", "DA_DONG"},  # chỉ điều phối: mở lại nghiệm thu (có lý do) hoặc đóng hồ sơ
    "DA_DONG": {"DANG_LAM"},
}
# Phiếu đã hoàn thành chỉ điều phối được mở lại, hủy hoặc đóng; hủy lúc đó trả vật tư về kho.
CANCELLABLE = OPEN + ("HOAN_THANH", "DA_DONG")
HOLD_REASONS = {"CHO_SUA_XUONG": "Chờ sửa ở xưởng", "CHO_KHACH_DUYET": "Chờ khách duyệt", "CHO_KY_THUAT_KHAC": "Chờ kỹ thuật khác",
                "CHO_DOI_TAC": "Chờ đối tác", "HEN_NGAY_KHAC": "Hẹn ngày khác", "KHAC": "Khác", "SUA_XONG_CHO_TRA": "Sửa xong, chờ trả máy"}
NEEDS_REASON = ("KHONG_LAM_DUOC", "DA_HUY")
ASSIGNABLE = ("MOI", "DA_GIAO", "DA_NHAN", "DA_HEN", "DANG_LAM", "CHO_LINH_KIEN", "TAM_DUNG")


def _now() -> datetime:
    return datetime.now(UTC)


def snapshot(t: ServiceTicket) -> dict:
    return ServiceTicketOut.model_validate(t).model_dump(mode="json")


def _own_only(user: User) -> bool:
    """Thợ (không kiêm điều phối, kinh doanh, lễ tân) chỉ thấy phiếu của mình."""
    return TECHNICIAN in user.roles and not has_role(user, *CREATORS)


def _require(user: User, roles, message: str):
    if not has_role(user, *roles):
        raise BusinessError("FORBIDDEN", message, status=403)


def _get(session: Session, user: User, ticket_id: int, lock: bool = False) -> ServiceTicket:
    stmt = select(ServiceTicket).where(ServiceTicket.id == ticket_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    t = session.scalars(stmt).first()
    # Người nhận giữ máy chỉ có quyền giữ máy; không có quyền sửa phiếu của thợ khác.
    if t is not None and lock and _own_only(user) and t.assignee_id != user.id:
        from .models import EquipmentCustody
        if session.scalar(select(EquipmentCustody.id).where(EquipmentCustody.ticket_id==t.id,
            or_(EquipmentCustody.holder_id==user.id,EquipmentCustody.created_by==user.id)).limit(1)):
            raise BusinessError('FORBIDDEN','Bạn chỉ được thao tác giữ máy, không được sửa phiếu này.',status=403)
    # Thợ không thấy phiếu của người khác: trả như không tồn tại.
    if t is None or (_own_only(user) and t.assignee_id != user.id):
        raise BusinessError("NOT_FOUND", "Không tìm thấy phiếu dịch vụ.", status=404)
    return t


def load(session: Session, user: User, ticket_id: int) -> ServiceTicket:
    t = _get(session, user, ticket_id)
    session.refresh(t, ["steps", "lines"])
    return t


def _check_version(t: ServiceTicket, version: int | None):
    if version is not None and t.version != version:
        raise BusinessError("VERSION_CONFLICT", "Người khác vừa cập nhật phiếu, hãy tải lại.", {"current": t.version}, status=409)


def _record(session, user, t, action, before, from_status, note="", reason=""):
    session.add(ServiceStep(ticket_id=t.id, action=action, from_status=from_status, to_status=t.status,
                            actor_id=user.id, assignee_id=t.assignee_id, note=note))
    session.flush()
    audit.record(session, user, "service_ticket." + action, "service_ticket", str(t.id), before, snapshot(t), reason)


def _serial(value: str | None) -> str | None:
    s = re.sub(r"\s+", "", value or "").upper()
    return s or None


def _check_site_and_serial(session: Session, customer_code: str, site_id: int | None, serial: str | None, ticket_id: int | None = None):
    if site_id is not None:
        site = session.get(CustomerSite, site_id)
        if site is None or not site.active or site.customer_code != customer_code:
            raise BusinessError("BAD_SITE", "Địa điểm không thuộc khách này hoặc đã ngừng dùng.", {"site_id": site_id})
    if serial is not None:
        eq = session.scalar(select(Equipment).where(Equipment.serial==serial).with_for_update(read=True).execution_options(populate_existing=True))
        if eq is None or not eq.active:
            raise BusinessError("BAD_SERIAL", "Máy chưa có trong danh mục thiết bị, hãy thêm ở trang Thiết bị trước.", {"serial": serial})
        if eq.customer_code is not None and eq.customer_code != customer_code:
            raise BusinessError("BAD_SERIAL", "Máy này đang ghi cho khách khác.", {"serial": serial, "customer_code": eq.customer_code})
        # TUẤN 24/10: máy đang được giữ (thợ/xưởng/đối tác) theo phiếu khác thì không gắn vào phiếu này,
        # nếu không phiếu này kẹt ở bước "Máy đã trả khách" và không hoàn thành được.
        if eq.custody_location != 'TAI_KHACH' and eq.custody_ticket_id is not None and eq.custody_ticket_id != ticket_id:
            held = session.get(ServiceTicket, eq.custody_ticket_id)
            raise BusinessError("MACHINE_HELD", f"Máy {serial} đang được giữ theo phiếu {held.number if held else eq.custody_ticket_id}, chưa trả khách. Chọn máy khác hoặc trả máy theo phiếu đó trước.",
                                {"serial": serial, "ticket_id": eq.custody_ticket_id}, status=409)


INK_FEE_DESCRIPTION = 'Mực định kỳ theo hợp đồng'


def _ink(session, user, t, ink, ink_price=None):
    # Mực định kỳ: mực điều phối chọn lúc nhận đơn thành yêu cầu Chờ cấp; loại khác bỏ qua.
    if t.kind != 'MUC_DINH_KY':
        return
    if ink:
        from . import part_requests
        part_requests.add_ink_in_tx(session, user, t, ink)
    if ink_price:
        # TUẤN 27/10: giá hợp đồng mỗi lần giao (đã gồm VAT) thành dòng phí của phiếu; màn thợ điền sẵn, mỗi phiếu ghi nợ riêng.
        from .vat import current as vat_now
        from .schemas import ServiceCharges
        from .service_charges import set_charges_in_tx
        from .technician_work import net_from_gross
        net, _ = net_from_gross(ink_price, vat_now())
        set_charges_in_tx(session, user, t, ServiceCharges(billing='THU_TIEN', lines=[dict(kind='PHI', description=INK_FEE_DESCRIPTION,
                                                                                        qty=1, unit_price=net, vat_rate=vat_now(), gross=ink_price)]))


def create(session: Session, user: User, body: ServiceTicketIn, ink=None, ink_price=None, self_claim: bool = False) -> ServiceTicket:
    _require(user, CREATORS, "Chỉ điều phối, kinh doanh, lễ tân hoặc giám đốc được nhận đơn.")
    with _transaction(session):
        t = create_in_tx(session,user,body)
        _ink(session, user, t, ink, ink_price)
        if self_claim:
            # TUẤN 04/11/2026: phiếu chưa giao thợ hiện ở màn tất cả thợ trong 30 phút cho thợ tự nhận.
            from . import service_self_claim
            service_self_claim.open_in_tx(t, _now())
        return t


def create_in_tx(session: Session, user: User, body: ServiceTicketIn, *, _split_from=None, _counter=False, _intake=False, _technician=False) -> ServiceTicket:
    # _technician: thợ tự tạo phiếu phát sinh (service_tech_create kiểm quyền thợ trước khi gọi).
    if (_split_from is None or _intake) and not _technician:
        # _intake: các phiếu tách ngay lúc nhận đơn nhiều máy, người nhận đơn tạo được (TUẤN 14/11/2026).
        _require(user, CREATORS, "Chỉ điều phối, kinh doanh, lễ tân hoặc giám đốc được nhận đơn.")
    if _split_from is not None:
        if not _intake:
            _split_permission(user, _split_from)
        fields=('customer_code','site_id','kind','priority','symptom','appointment_at','appointment_slot')
        # Máy thêm vào phiếu bảo hành không có căn cứ bảo hành: phiếu tách là Sửa tại chỗ (TUẤN 13/11/2026).
        kind_ok=lambda k:k=='kind' and _split_from.kind=='BAO_HANH' and body.kind=='SUA_TAI_CHO'
        if body.new_machine is not None or body.warranty_of_id is not None or any(getattr(body,k)!=getattr(_split_from,k) and not kind_ok(k) for k in fields):
            raise BusinessError('BAD_SPLIT','Thông tin phiếu tách phải lấy từ phiếu gốc.',status=409)
    customer = session.scalars(select(Customer).where(Customer.code == body.customer_code).with_for_update(read=True)).first()
    if customer is None or customer.status != "DANG_DUNG":
        details = {"merged_into": customer.merged_into} if customer is not None and customer.merged_into else {}
        raise BusinessError("BAD_CUSTOMER", "Khách hàng không tồn tại hoặc đã ngừng/gộp.", details)
    if customer.is_walk_in:
        raise BusinessError("WALK_IN_ONLY_COUNTER", "Khách lẻ chỉ dùng cho đơn bán tại quầy; phiếu dịch vụ cần chọn khách có tên.", status=409)
    serial = _machine_serial(session, user, customer.code, body.site_id, body.serial, body.new_machine, body.kind, check=not _counter)
    _check_site_and_serial(session, customer.code, body.site_id, serial)
    now = _now()
    if _split_from is None and (body.appointment_at is not None or body.appointment_slot is not None):
        from .service_appointments import validate
        validate(body.appointment_at, body.appointment_slot, now)
    t = ServiceTicket(
        number=next_number(session, "DV", now.astimezone(service_sla.TZ).date()),
        customer_code=customer.code, site_id=body.site_id, serial=serial,
        kind=body.kind, priority=body.priority, symptom=body.symptom, status="MOI",
        split_from_id=_split_from.id if _split_from is not None else None,
        appointment_at=body.appointment_at, appointment_slot=body.appointment_slot,
        due_at=service_sla.due_at("MOI", body.priority, now, None), created_by=user.id,
    )
    from . import service_warranty
    service_warranty.apply(session, t, body.warranty_of_id)
    session.add(t)
    session.flush()
    _record(session, user, t, "create", None, None, "Tách từ "+_split_from.number if _split_from is not None else "")
    return t


def _machine_serial(session, user, customer_code, site_id, serial, new_machine, kind, check=True):
    serial = _serial(serial)
    if new_machine is not None:
        from . import equipment
        # Quầy nhận máy khách mang tới (kể cả kinh doanh) được ghi máy mới của khách ngay lúc nhận.
        machine = equipment.create_in_tx(session, user, new_machine.model_copy(update={
            'customer_code': customer_code,
            'site_id': new_machine.site_id if new_machine.site_id is not None else site_id,
        }), check=check)
        serial = machine.serial
    if kind == 'MANG_VE' and serial is None:
        raise BusinessError('SERIAL_REQUIRED', 'Phiếu Mang về phải chọn máy của khách.')
    return serial


def _machine_ticket(session, user, ticket_id, version):
    _require(user, (*DISPATCHERS, TECHNICIAN), 'Chỉ điều phối, giám đốc hoặc thợ được giao được chọn máy.')
    t=session.scalar(select(ServiceTicket).where(ServiceTicket.id==ticket_id).with_for_update().execution_options(populate_existing=True))
    if t is None:raise BusinessError('NOT_FOUND','Không tìm thấy phiếu dịch vụ.',status=404)
    _split_permission(user,t)
    _check_version(t,version)
    if t.status not in OPEN:raise BusinessError('BAD_STATUS','Chỉ chọn máy khi phiếu còn mở.',status=409)
    if session.scalar(select(EquipmentCustody.id).where(EquipmentCustody.ticket_id==t.id).limit(1)) is not None:
        raise BusinessError('SERIAL_LOCKED','Máy đã được nhận về xưởng, không đổi máy được.',status=409)
    if t.warranty_of_id is not None or t.warranty_basis is not None:
        raise BusinessError('WARRANTY_MISMATCH','Phiếu đã có căn cứ bảo hành, không đổi máy được.')
    return t


def _split_permission(user, t):
    if not has_role(user,*DISPATCHERS) and (TECHNICIAN not in user.roles or t.assignee_id!=user.id):
        raise BusinessError('FORBIDDEN','Chỉ thợ được giao hoặc điều phối được chọn máy cho phiếu này.',status=403)


def _set_machine_in_tx(session,user,t,serial,new_machine=None):
    before=snapshot(t)
    serial=_machine_serial(session,user,t.customer_code,t.site_id,serial,new_machine,t.kind)
    _check_site_and_serial(session,t.customer_code,t.site_id,serial,t.id)
    if t.serial!=serial:
        t.serial=serial;t.version+=1
        _record(session,user,t,'set_machine',before,t.status)
    return t


def set_machine(session: Session, user: User, ticket_id: int, body: ServiceMachineSet) -> ServiceTicket:
    with _transaction(session):
        t=_machine_ticket(session,user,ticket_id,body.version)
        return _set_machine_in_tx(session,user,t,body.serial,body.new_machine)


def _split_child(user,t,source):
    _split_permission(user,source)
    if source.status not in OPEN or t.split_from_id!=source.id or t.customer_code!=source.customer_code:
        raise BusinessError('BAD_SPLIT','Phiếu không thuộc lần tách này.',status=409)


def _new_serials(session,user,t,new_machines):
    """Tạo các máy mới của khách trên phiếu; máy mất tem (serial trống) nhận mã tạm MT-yy-nnnnn (TUẤN 13/11/2026)."""
    out=[]
    for m in new_machines:
        if not (m.serial or '').strip() or m.serial.strip()==TEMP_SERIAL:
            m=m.model_copy(update={'serial':next_number(session,'MT',_now().astimezone(service_sla.TZ).date()),
                'note':(m.note+'\n' if m.note else '')+'Máy mất tem, mã tạm do app cấp.'})
        out.append(_machine_serial(session,user,t.customer_code,t.site_id,None,m,t.kind))
    return out


def _check_extra(session,t,chosen,same_site=True):
    """Khóa và kiểm các máy sẽ tách phiếu: đúng khách, đúng địa điểm, không đang gắn phiếu mở khác."""
    for serial in sorted(chosen):
        eq=session.scalar(select(Equipment).where(Equipment.serial==serial).with_for_update().execution_options(populate_existing=True))
        _check_site_and_serial(session,t.customer_code,t.site_id,serial,t.id)
        # Lúc nhận đơn mới, người nhận đơn tự chọn địa điểm cho cả nhóm máy (máy có thể đang ghi ở địa điểm khác).
        if same_site and eq.site_id is not None and eq.site_id!=t.site_id:
            raise BusinessError('BAD_SERIAL','Máy không thuộc địa điểm của phiếu.',{'serial':serial})
    busy=session.execute(select(ServiceTicket.number,ServiceTicket.serial).where(ServiceTicket.serial.in_(chosen),
        ServiceTicket.status.in_(OPEN),ServiceTicket.id!=t.id).order_by(ServiceTicket.id).limit(1)).first()
    if busy:
        raise BusinessError('SERIAL_BUSY',f'Máy {busy.serial} đang gắn với phiếu mở {busy.number}.',{'ticket_number':busy.number,'serial':busy.serial},status=409)


def _spawn_children(session,user,t,serials,action='split',_intake=False):
    """Mỗi máy thêm một phiếu tách từ t: cùng khách, địa điểm, thợ, hẹn; đuổi theo trạng thái của t."""
    result=[]
    # Phiếu bảo hành: máy thêm không có căn cứ bảo hành, tách thành Sửa tại chỗ.
    kind='SUA_TAI_CHO' if t.kind=='BAO_HANH' else t.kind
    for serial in serials:
        child=create_in_tx(session,user,ServiceTicketIn(customer_code=t.customer_code,site_id=t.site_id,serial=serial,
            kind=kind,priority=t.priority,symptom=t.symptom,appointment_at=t.appointment_at,appointment_slot=t.appointment_slot),_split_from=t,_intake=_intake)
        note='Tách từ '+t.number
        if t.assignee_id is not None:
            assign_in_tx(session,user,child.id,t.assignee_id,child.version,note,_split_from=t)
        if t.status in ('DA_NHAN','DA_HEN','DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):
            transition_in_tx(session,user,child,'DA_NHAN',note,_split_from=t)
        if t.status in ('DA_HEN','DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):
            transition_in_tx(session,user,child,'DA_HEN',note,t.appointment_at,appointment_slot=t.appointment_slot,_split_from=t)
        if t.status in ('DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):
            transition_in_tx(session,user,child,'DANG_LAM',note,_split_from=t)
        if t.status in ('CHO_LINH_KIEN','TAM_DUNG'):
            transition_in_tx(session,user,child,t.status,note,hold_reason=t.hold_reason,_split_from=t)
        result.append(child)
    if result:
        before=snapshot(t)
        t.version+=1
        label='Thêm máy tại chỗ' if action=='add_machines' else 'Nhận cùng đơn' if _intake else 'Tách thêm'
        session.add(ServiceStep(ticket_id=t.id,action=action,from_status=t.status,to_status=t.status,actor_id=user.id,
            assignee_id=t.assignee_id,note=label+': '+', '.join(c.number for c in result)))
        session.flush()
        audit.record(session,user,'service_ticket.split','service_ticket',str(t.id),before,
            {**snapshot(t),'split_tickets':[c.number for c in result]})
    return result


def set_machines(session: Session,user: User,ticket_id: int,version: int,serials: list[str],new_machine=None,new_machines=()) -> list[ServiceTicket]:
    news=list(new_machines)+([new_machine] if new_machine is not None else [])
    with _transaction(session):
        t=_machine_ticket(session,user,ticket_id,version)
        chosen=[_serial(value) for value in serials]
        if any(value is None or len(value)>64 for value in chosen):
            raise BusinessError('BAD_SERIAL','Danh sách máy chưa hợp lệ.')
        typed=[_serial(m.serial) for m in news if (m.serial or '').strip() and m.serial.strip()!=TEMP_SERIAL]
        if len(chosen+typed)!=len(set(chosen+typed)):
            raise BusinessError('SERIAL_DUPLICATE','Không chọn trùng một máy nhiều lần.')
        chosen+=_new_serials(session,user,t,news)
        if not chosen:
            return [_set_machine_in_tx(session,user,t,None)]
        # Serialize multi-machine selections, including two different source tickets.
        _check_extra(session,t,chosen)
        _set_machine_in_tx(session,user,t,chosen[0])
        return [t]+_spawn_children(session,user,t,chosen[1:])


ADD_STATUSES=('MOI','DA_GIAO','DA_NHAN','DA_HEN','DANG_LAM')

MAX_INTAKE_MACHINES = 30


def create_intake(session: Session, user: User, body: ServiceTicketIn, *, picks=(), new_machines=(), own_symptoms=None,
                  new_symptoms=(), new_site=None, keep_site=True, assignee_id=None, ink=None, ink_price=None, self_claim=False) -> list[ServiceTicket]:
    """Màn Nhận đơn mới (TUẤN duyệt 14/11/2026): một lần nhận nhiều máy, mỗi máy một phiếu (phiếu đầu là phiếu gốc),
    cùng hẹn và cùng thợ. Địa điểm khác nhập tay thành địa điểm của khách; không lưu cho lần sau thì ngừng dùng sau khi tạo phiếu.
    Lỗi riêng từng máy thay mô tả lỗi chung của phiếu máy đó. Mực định kỳ: mực và giá hợp đồng ghi ở phiếu gốc."""
    _require(user, CREATORS, "Chỉ điều phối, kinh doanh, lễ tân hoặc giám đốc được nhận đơn.")
    own_symptoms = {_serial(k): str(v)[:500] for k, v in (own_symptoms or {}).items() if _serial(k)}
    new_symptoms = [str(v or '')[:500] for v in new_symptoms]
    with _transaction(session):
        site = None
        if new_site is not None:
            customer = session.get(Customer, body.customer_code)
            if customer is None or customer.status != "DANG_DUNG":
                raise BusinessError("BAD_CUSTOMER", "Khách hàng không tồn tại hoặc đã ngừng/gộp.")
            site = CustomerSite(customer_code=customer.code, created_by=user.id, active=True, **new_site.model_dump(exclude={'active'}))
            session.add(site)
            session.flush()
            from .schemas import CustomerSiteOut
            audit.record(session, user, 'customer_site.create', 'customer_site', str(site.id), None,
                         CustomerSiteOut.model_validate(site).model_dump(mode='json'), 'Nhận đơn dịch vụ: địa điểm khác')
            body = body.model_copy(update={'site_id': site.id})
        chosen = [_serial(value) for value in picks]
        if any(value is None or len(value) > 64 for value in chosen):
            raise BusinessError('BAD_SERIAL', 'Danh sách máy chưa hợp lệ.')
        news = list(new_machines)
        if body.new_machine is not None:
            news.insert(0, body.new_machine)
        if len(chosen) + len(news) > MAX_INTAKE_MACHINES:
            raise BusinessError('BAD_SERIAL', f'Một lần nhận tối đa {MAX_INTAKE_MACHINES} máy.')
        if body.serial and not chosen and not news:
            chosen = [_serial(body.serial)]
        typed = [_serial(m.serial) for m in news if (m.serial or '').strip() and m.serial.strip() != TEMP_SERIAL]
        if len(chosen + typed) != len(set(chosen + typed)):
            raise BusinessError('SERIAL_DUPLICATE', 'Không chọn trùng một máy nhiều lần.')
        from types import SimpleNamespace
        created = _new_serials(session, user, SimpleNamespace(customer_code=body.customer_code, site_id=body.site_id, kind=body.kind), news)
        own_symptoms = {**own_symptoms, **{serial: own for serial, own in zip(created[len(created) - len(new_machines):], new_symptoms) if own}}
        chosen += created
        root = create_in_tx(session, user, body.model_copy(update={'serial': chosen[0] if chosen else None, 'new_machine': None}))
        _ink(session, user, root, ink, ink_price)
        if assignee_id is not None:
            assign_in_tx(session, user, root.id, assignee_id, root.version)
        tickets = [root]
        if len(chosen) > 1:
            _check_extra(session, root, chosen, same_site=False)
            tickets += _spawn_children(session, user, root, chosen[1:], _intake=True)
        for t in tickets:
            own = (own_symptoms.get(t.serial) or '').strip()
            if own and own != t.symptom:
                t.symptom = own[:4000]
        if self_claim and assignee_id is None:
            from . import service_self_claim
            now = _now()
            for t in tickets:
                service_self_claim.open_in_tx(t, now)
        if site is not None and not keep_site:
            site.active = False
        session.flush()
        return tickets


def add_machines(session: Session,user: User,ticket_id: int,version: int,serials: list[str],new_machines=()) -> list[ServiceTicket]:
    """TUẤN 13/11/2026: thợ (tại chỗ) hoặc điều phối thêm máy của khách vào phiếu đã có máy; mỗi máy một phiếu tách.
    Máy của phiếu gốc giữ nguyên, kể cả phiếu bảo hành hoặc đã có máy giữ."""
    with _transaction(session):
        _require(user,(*DISPATCHERS,TECHNICIAN),'Chỉ điều phối, giám đốc hoặc thợ được giao được thêm máy.')
        t=session.scalar(select(ServiceTicket).where(ServiceTicket.id==ticket_id).with_for_update().execution_options(populate_existing=True))
        if t is None:raise BusinessError('NOT_FOUND','Không tìm thấy phiếu dịch vụ.',status=404)
        _split_permission(user,t)
        _check_version(t,version)
        held=session.scalar(select(EquipmentCustody.id).where(EquipmentCustody.ticket_id==t.id).limit(1)) is not None
        if t.status not in ADD_STATUSES or t.counter_intake or held:
            raise BusinessError('BAD_STATUS','Chỉ thêm máy khi phiếu chưa xong và máy chưa mang về.',status=409)
        chosen=[_serial(value) for value in serials]
        if any(value is None or len(value)>64 for value in chosen):
            raise BusinessError('BAD_SERIAL','Danh sách máy chưa hợp lệ.')
        news=list(new_machines)
        typed=[_serial(m.serial) for m in news if (m.serial or '').strip() and m.serial.strip()!=TEMP_SERIAL]
        if len(chosen+typed)!=len(set(chosen+typed)) or (t.serial and t.serial in chosen+typed):
            raise BusinessError('SERIAL_DUPLICATE','Không chọn trùng một máy nhiều lần.')
        chosen+=_new_serials(session,user,t,news)
        if not chosen:
            raise BusinessError('BAD_SERIAL','Chọn ít nhất một máy để thêm.')
        _check_extra(session,t,chosen)
        return _spawn_children(session,user,t,chosen,action='add_machines')


def family(session: Session, t: ServiceTicket) -> list[ServiceTicket]:
    """Các phiếu cùng chỗ: phiếu gốc trên cùng và mọi phiếu tách từ nó (nhiều tầng), theo id."""
    root=t
    for _ in range(10):
        if root.split_from_id is None:break
        root=session.get(ServiceTicket,root.split_from_id)
    seen={root.id:root};frontier=[root.id]
    while frontier:
        kids=list(session.scalars(select(ServiceTicket).where(ServiceTicket.split_from_id.in_(frontier))))
        frontier=[k.id for k in kids if k.id not in seen]
        seen.update({k.id:k for k in kids})
    return sorted(seen.values(),key=lambda x:x.id)


def _technician(session: Session, user_id: int) -> User:
    u = session.get(User, user_id)
    if u is None or not u.active or TECHNICIAN not in u.roles:
        raise BusinessError("BAD_ASSIGNEE", "Người được giao phải là kỹ thuật viên đang làm việc.", {"assignee_id": user_id})
    return u


def set_kind(session: Session, user: User, ticket_id: int, body: ServiceKindSet) -> ServiceTicket:
    _require(user, (*DISPATCHERS, TECHNICIAN), 'Chỉ thợ được giao hoặc điều phối được chọn loại dịch vụ.')
    with _transaction(session):
        t = session.scalar(select(ServiceTicket).where(ServiceTicket.id == ticket_id)
                           .with_for_update().execution_options(populate_existing=True))
        if t is None:
            raise BusinessError('NOT_FOUND', 'Không tìm thấy phiếu dịch vụ.', status=404)
        if not has_role(user, *DISPATCHERS) and t.assignee_id != user.id:
            raise BusinessError('FORBIDDEN', 'Chỉ thợ được giao hoặc điều phối được chọn loại dịch vụ.', status=403)
        _check_version(t, body.version)
        if t.status not in OPEN:
            raise BusinessError('BAD_STATUS', 'Chỉ chọn loại khi phiếu còn mở.', status=409)
        if (t.warranty_of_id is not None or t.warranty_basis is not None) and body.kind != 'BAO_HANH':
            raise BusinessError('WARRANTY_MISMATCH', 'Cần xử lý liên kết bảo hành trước khi đổi loại dịch vụ.')
        if t.kind != body.kind:
            before = snapshot(t)
            t.kind = body.kind
            t.version += 1
            _record(session, user, t, 'set_kind', before, t.status)
    return t


def require_kind(t: ServiceTicket):
    if t.kind is None:
        raise BusinessError('KIND_REQUIRED', 'Chọn loại dịch vụ trước khi hoàn thành.')


def needs_appointment(t) -> bool:
    """B4 (TUẤN duyệt mẫu 09/12/2026): phiếu thợ phải đến chỗ khách mà chưa có hẹn thì chưa giao được.
    Không áp cho khách mang máy tới quầy, phiếu thợ tự tạo (làm ngay) và phiếu đã đi lượt đầu."""
    return (t.appointment_at is None and not t.counter_intake and not t.tech_created
            and t.status in ('MOI', 'DA_GIAO', 'DA_NHAN'))


def assign(session: Session, user: User, ticket_id: int, assignee_id: int, version: int | None, note: str = "",
           appointment_at: datetime | None = None, appointment_slot: str | None = None, require_appointment: bool = False) -> ServiceTicket:
    """Giao thợ, hoặc chuyển sang thợ khác (cũng là cách duyệt yêu cầu chuyển việc). Phiếu về DA_GIAO.
    require_appointment: hộp Giao thợ trên web bắt chọn hẹn khách nếu phiếu chưa có (B4)."""
    _require(user, DISPATCHERS, "Chỉ điều phối hoặc giám đốc được giao thợ.")
    with _transaction(session):
        return assign_in_tx(session,user,ticket_id,assignee_id,version,note,
                            _appointment=(appointment_at,appointment_slot),_require_appointment=require_appointment)


def assign_in_tx(session: Session, user: User, ticket_id: int, assignee_id: int, version: int | None, note: str = "", *, _technician_transfer=False, _split_from=None, _stock_moved=False,
                 _appointment=(None, None), _require_appointment=False) -> ServiceTicket:
    """Giao thợ, hoặc chuyển sang thợ khác (cũng là cách duyệt yêu cầu chuyển việc). Phiếu về DA_GIAO."""
    if not _technician_transfer and _split_from is None:
        _require(user, DISPATCHERS, "Chỉ điều phối hoặc giám đốc được giao thợ.")
    if _split_from is not None:
        t=session.scalar(select(ServiceTicket).where(ServiceTicket.id==ticket_id).with_for_update().execution_options(populate_existing=True))
        if t is None:raise BusinessError('NOT_FOUND','Không tìm thấy phiếu tách.',status=404)
        _split_child(user,t,_split_from)
        if t.status!='MOI' or t.assignee_id is not None or assignee_id!=_split_from.assignee_id:
            raise BusinessError('BAD_SPLIT','Chỉ giao cùng thợ cho phiếu vừa tách.',status=409)
    else:
        t = _get(session, user, ticket_id, lock=True)
    if _technician_transfer and ("technician" not in user.roles or t.assignee_id!=user.id or t.status not in ("DA_GIAO","DA_NHAN","DA_HEN","DANG_LAM","CHO_LINH_KIEN","TAM_DUNG")):
        raise BusinessError("FORBIDDEN","Không được chuyển phiếu này.",status=403)
    _check_version(t, version)
    if t.status=='TAM_DUNG' and t.hold_reason=='CHO_SUA_XUONG':
        raise BusinessError('BAD_STATUS','Phiếu đang sửa ở xưởng; dùng Giao thợ trả máy khi xong.',status=409)
    if t.status not in ASSIGNABLE:
        raise BusinessError("BAD_STATUS", "Phiếu đã đóng, không giao thợ được.", {"status": t.status}, status=409)
    tech = _technician(session, assignee_id)
    if t.assignee_id == tech.id and t.status == "DA_GIAO":
        raise BusinessError("SAME_ASSIGNEE", "Phiếu đang giao cho thợ này rồi.", status=409)
    before, from_status = snapshot(t), t.status
    if _appointment[0] is not None:
        from .service_appointments import validate
        validate(_appointment[0], _appointment[1], _now())
        t.appointment_at, t.appointment_slot = _appointment
    elif _require_appointment and needs_appointment(t):
        raise BusinessError("APPOINTMENT_REQUIRED", "Phiếu chưa có giờ hẹn khách. Chọn hẹn rồi mới giao thợ được.", status=409)
    if from_status == "DANG_LAM" and not _technician_transfer:
        service_visits.close_visit(session, t, "CHUYEN_THO", _now(), note.strip())
    action = "assign" if t.assignee_id is None else "reassign"
    if action == "reassign" and t.assignee_id != tech.id and not _stock_moved:
        # Hàng đã cấp cho phiếu đi theo thợ mới (TUẤN 29/10/2026).
        from . import technician_reassign
        moved = technician_reassign.describe(session, *technician_reassign.move_ticket_stock(session, user, t, tech.id))
        if moved:
            note = f"{note.strip()}. {moved}" if note.strip() else moved
    t.assignee_id, t.status, t.transfer_request = tech.id, "DA_GIAO", ""
    t.hold_reason = ""
    t.due_at = service_sla.due_at("DA_GIAO", t.priority, _now(), None)
    _record(session, user, t, action, before, from_status, note)
    # Đơn Thợ giao kèm phiếu chưa có thợ đi theo thợ của phiếu (TUẤN 07/11/2026).
    from . import delivery_claim
    delivery_claim.follow_ticket(session, user, t)
    return t


def transition(session: Session, user: User, ticket_id: int, to_status: str, version: int | None,
               note: str = "", appointment_at: datetime | None = None, hold_reason: str = "", appointment_slot: str | None = None) -> ServiceTicket:
    if to_status == "DA_HUY" and not has_role(user, *DISPATCHERS):
        from .technician_returns import cancel_by_technician
        return cancel_by_technician(session, user, ticket_id, version, note)
    return _transition(session, user, ticket_id, to_status, version, note, appointment_at, hold_reason, appointment_slot=appointment_slot)


def no_show(session: Session, user: User, ticket_id: int, version: int | None,
            note: str = '', appointment_at: datetime | None = None, appointment_slot: str | None = None) -> ServiceTicket:
    """Ghi nhận lần đến không gặp khách bằng đường dời hẹn hiện có."""
    return _transition(session, user, ticket_id, 'DA_HEN', version, note, appointment_at, no_show=True, appointment_slot=appointment_slot)


def _transition(session: Session, user: User, ticket_id: int, to_status: str, version: int | None,
                note: str = '', appointment_at: datetime | None = None, hold_reason: str = '',
                no_show: bool = False, appointment_slot: str | None = None) -> ServiceTicket:
    note = (note or "").strip()
    with _transaction(session):
        t = _get(session, user, ticket_id, lock=True)
        _check_version(t, version)
        return transition_in_tx(session, user, t, to_status, note, appointment_at, hold_reason, no_show, appointment_slot)


def transition_in_tx(session: Session, user: User, t: ServiceTicket, to_status: str,
                     note: str = "", appointment_at: datetime | None = None, hold_reason: str = "",
                     no_show: bool = False, appointment_slot: str | None = None, *, auto_close: bool = True,
                     return_lines=None, _action=None, _split_from=None) -> ServiceTicket:
    """Caller đã khóa phiếu, kiểm phiên bản và quản lý transaction."""
    if _split_from is not None:
        _split_child(user,t,_split_from)
        if t.assignee_id!=_split_from.assignee_id or to_status not in ('DA_NHAN','DA_HEN','DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):
            raise BusinessError('BAD_SPLIT','Bước phiếu tách phải theo phiếu gốc.',status=409)
        if to_status=='DA_HEN' and (appointment_at!=_split_from.appointment_at or appointment_slot!=_split_from.appointment_slot):
            raise BusinessError('BAD_APPOINTMENT','Phiếu tách phải giữ lịch đã ghi của phiếu gốc.')
    note = (note or "").strip()
    is_dispatcher = has_role(user, *DISPATCHERS)
    ready=t.status=='TAM_DUNG' and t.hold_reason=='SUA_XONG_CHO_TRA'
    # Khách tới lấy tại quầy: service_counter đã kiểm quyền quầy, máy ở Kho kỹ thuật, không qua thợ.
    counter=_action=='counter_return' and ready and to_status=='HOAN_THANH'
    if t.status=='TAM_DUNG' and t.hold_reason=='CHO_SUA_XUONG':
        if not is_dispatcher:raise BusinessError('FORBIDDEN','Phiếu đang do điều phối xử lý tại xưởng.',status=403)
        if to_status!='DA_HUY':raise BusinessError('BAD_TRANSITION','Dùng Khách đồng ý, Sửa xong hoặc Khách không sửa tại xưởng.',status=409)
    if t.status=='TAM_DUNG' and to_status=='DA_HEN':
        if not is_dispatcher:raise BusinessError('FORBIDDEN','Chỉ điều phối được hẹn trả máy.',status=403)
        if not ready:raise BusinessError('BAD_TRANSITION','Chỉ hẹn trả khi máy đã sửa xong chờ trả.',status=409)
    if ready and to_status=='DANG_LAM':
        raise BusinessError('BAD_TRANSITION','Điều phối cần hẹn trả máy trước khi thợ đi trả.',status=409)
    if to_status == 'KHACH_HEN_SAU':
        raise BusinessError('BAD_TRANSITION', 'Trạng thái này không còn được sử dụng.', status=409)
    technician_cancel = to_status == 'DA_HUY' and not is_dispatcher
    if technician_cancel and ('technician' not in user.roles or t.assignee_id != user.id or
                              t.status not in ('DANG_LAM','CHO_LINH_KIEN','TAM_DUNG')):
        raise BusinessError('FORBIDDEN', 'Chỉ thợ được giao được hủy khi đang làm, chờ linh kiện hoặc tạm dừng.', status=403)
    if to_status in ('HOAN_THANH','KHONG_LAM_DUOC','DA_HUY','DA_DONG') and (
            is_dispatcher or counter or (t.assignee_id == user.id and t.status not in ('HOAN_THANH','DA_DONG'))):
        if to_status == 'HOAN_THANH':
            require_kind(t)
        from .equipment_custody import check_returned
        check_returned(session,t)
    if to_status == "DA_HUY":
        if t.status not in CANCELLABLE:
            raise BusinessError("BAD_STATUS", "Phiếu đã đóng, không hủy được.", {"status": t.status}, status=409)
    else:
        if not is_dispatcher and not counter and (t.assignee_id != user.id or t.status in ('HOAN_THANH','DA_DONG')):
            raise BusinessError("FORBIDDEN", "Chỉ thợ được giao hoặc điều phối được cập nhật phiếu này.", status=403)
        direct_arrival = t.status == "DA_NHAN" and to_status == "DANG_LAM" and t.appointment_at is not None
        if not direct_arrival and not counter and to_status not in FLOW.get(t.status, ()):
            raise BusinessError("BAD_TRANSITION", "Không chuyển được sang trạng thái này.",
                                {"from": t.status, "to": to_status, "allowed": sorted(FLOW.get(t.status, ()))}, status=409)
    if to_status == 'DA_DONG':
        from .service_recovered_parts import check_received
        check_received(session, t)
    returning = t.status == 'DANG_LAM' and to_status == 'DA_HEN'
    if no_show and not (t.status == 'DA_HEN' or (t.status == 'DA_NHAN' and t.appointment_at is not None)):
        raise BusinessError('BAD_STATUS', 'Chỉ ghi không gặp khách trên phiếu đang hẹn.', status=409)
    if returning or no_show:
        if not note:
            raise BusinessError('REASON_REQUIRED', 'Phải ghi lý do / người liên hệ và đã gọi khách chưa.')
        if appointment_at is None:
            raise BusinessError('APPOINTMENT_REQUIRED', 'Phải chọn giờ hẹn mới.')
        from .service_appointments import validate
        validate(appointment_at, appointment_slot, _now())
    if to_status == "TAM_DUNG":
        from .service_charges import return_locked
        if hold_reason=='CHO_SUA_XUONG' and _action!='workshop_handover':
            raise BusinessError('WORKSHOP_REQUIRED','Dùng thao tác Bàn giao máy về xưởng.')
        if hold_reason=='SUA_XONG_CHO_TRA' and not return_locked(t):
            raise BusinessError('WORKSHOP_REQUIRED','Dùng thao tác Sửa xong, chờ trả máy để chốt kết quả và tiền.')
        if hold_reason not in HOLD_REASONS:
            raise BusinessError("HOLD_REASON_REQUIRED", "Phải chọn lý do tạm dừng.")
        if hold_reason == "KHAC" and not note:
            raise BusinessError("REASON_REQUIRED", "Tạm dừng vì lý do khác phải ghi chú.")
    elif hold_reason:
        raise BusinessError("BAD_HOLD_REASON", "Chỉ gửi lý do tạm dừng khi tạm dừng phiếu.")
    if to_status == "HOAN_THANH":
        from .attachments import has_visible  # attachments cũng dùng module này

        from .service_workshop import check_handover_record
        # TUẤN 23/12: khách tới lấy tại quầy không bắt buộc ảnh trả máy.
        if not counter:check_handover_record(session,t)
        # TUẤN 18/12: Mực định kỳ bắt buộc ít nhất 1 ảnh phiếu giao (cùng ô ảnh SAU, cho nhiều ảnh); các loại sửa khác bắt ảnh SAU.
        if t.declined_at is None and not has_visible(session, "service_ticket", t.id, "SAU"):
            raise BusinessError("PHOTO_REQUIRED", "Phải chụp ít nhất một ảnh phiếu giao mực trước khi hoàn thành."
                                if t.kind == "MUC_DINH_KY" else "Phải chụp ảnh sau khi sửa trước khi hoàn thành.")
    reopening = t.status in ('HOAN_THANH','DA_DONG') and to_status in ("DANG_LAM", "DA_HUY")
    if reopening and session.scalar(select(SalesReceipt.id).where(
        SalesReceipt.ticket_id==t.id,SalesReceipt.status.in_(('CHO_XAC_NHAN','DA_XAC_NHAN'))).limit(1)) is not None:
        raise BusinessError('HAS_RECEIPTS','Tài chính phải từ chối hoặc hủy báo thu trước.',status=409)
    if (to_status in NEEDS_REASON or reopening) and len(note) < 3:
        raise BusinessError("REASON_REQUIRED", "Phải ghi lý do.")
    if to_status == "DA_HEN":
        if appointment_at is None:
            raise BusinessError("APPOINTMENT_REQUIRED", "Phải chọn giờ hẹn khách.")
    elif appointment_at is not None or appointment_slot is not None:
        raise BusinessError("BAD_APPOINTMENT", "Chỉ gửi giờ hẹn khi chốt lịch hẹn.")
    if technician_cancel:
        from .technician_returns import prepare_cancel, finish_cancel
        cancellation = prepare_cancel(session, t, return_lines)
    if to_status == 'DANG_LAM' and t.status in ('DA_NHAN', 'DA_HEN') and not is_dispatcher and _split_from is None:
        # TUẤN 30/10/2026: phiếu có hàng kèm theo thì thợ xác nhận đủ hàng (hoặc báo thiếu) trước khi đến khách.
        from .service_goods import check_arrival
        check_arrival(session, t)
    before, from_status = snapshot(t), t.status
    from . import service_charges  # service_charges cũng dùng module này

    if to_status == "HOAN_THANH":
        service_charges.complete(session, user, t)
    elif reopening:
        service_charges.release(session, user, t, note)
    stamp = _now()
    if from_status == 'DANG_LAM':
        outcome = {'HOAN_THANH': 'XONG', 'DA_HEN': 'HEN_LAI', 'DA_HUY': 'HUY'}.get(to_status, to_status)
        service_visits.close_visit(session, t, outcome, stamp, note, appointment_at if returning else None)
    if to_status == 'DANG_LAM':
        if service_charges.return_locked(t):
            from . import equipment_custody
            eq=equipment_custody._machine(session,t.serial,lock=True)
            last=equipment_custody.latest(session,t.serial)
            # Máy đã trả khách theo phiếu này trước khi bấm Đã đến khách (DV-26-00008): cho vào bước Hoàn thành để thu tiền.
            returned=eq.custody_location=='TAI_KHACH' and last is not None and last.ticket_id==t.id and last.location=='TAI_KHACH'
            if not returned and (eq.custody_ticket_id!=t.id or eq.custody_location!='THO_GIU' or eq.custody_holder_id!=t.assignee_id or equipment_custody.pending(session,t.serial)):
                raise BusinessError('MACHINE_NOT_RECEIVED','Thợ đi trả cần xác nhận đã nhận máy trước khi đến khách.',status=409)
        visit_stamp=stamp
        if _split_from is not None:
            from .models import ServiceVisit
            visit_stamp=session.scalar(select(ServiceVisit.started_at).where(ServiceVisit.ticket_id==_split_from.id,
                ServiceVisit.ended_at.is_(None))) or stamp
        service_visits.open_visit(session, t, visit_stamp)
    if no_show:
        service_visits.open_visit(session, t, stamp)
        service_visits.close_visit(session, t, 'KHONG_GAP_KHACH', stamp, note, appointment_at)
    if to_status == 'DA_HEN':
        from .service_appointments import validate
        if _split_from is None:
            validate(appointment_at, appointment_slot, _now())
        t.appointment_at = appointment_at
        t.appointment_slot = appointment_slot
    t.status = to_status
    if technician_cancel:
        t.receivable = 0
        t.appointment_at = t.appointment_slot = None
    if to_status == "TAM_DUNG":
        t.hold_reason = hold_reason
    elif to_status == "DANG_LAM":
        t.hold_reason = ""
    if to_status in NEEDS_REASON:
        t.status_reason = note
    if to_status in CLOSED:
        t.transfer_request = ""
    if to_status == "HOAN_THANH":
        t.done_at = None  # hoàn thành lại: bỏ ngày hoàn thành đã sửa tay
    t.due_at = service_sla.due_at(to_status, t.priority, _now(), t.appointment_at, t.appointment_slot)
    action = ("cancel" if to_status == "DA_HUY" else "reschedule" if from_status == to_status
              else "reopen" if reopening else "close" if to_status == "DA_DONG" else "transition")
    if no_show:
        # Một lượt mới vẫn đổi phiên bản khi giờ hẹn tình cờ bằng giờ đã lưu.
        t.version += 1
        action = "no_show"
    _record(session, user, t, _action or action, before, from_status, note, note if to_status in NEEDS_REASON or reopening else "")
    if technician_cancel:
        finish_cancel(session, user, t, note, cancellation)
    elif to_status in CLOSED and from_status not in CLOSED:
        from .part_requests import cancel_pending_for_ticket
        cancel_pending_for_ticket(session, user, t, 'Tự hủy: phiếu ' + t.number + ' ' + {'HOAN_THANH': 'đã hoàn thành', 'DA_DONG': 'đã đóng', 'KHONG_LAM_DUOC': 'không làm được', 'DA_HUY': 'đã hủy'}[to_status])
    if to_status=='HOAN_THANH' and auto_close:
        auto_close_in_tx(session,user,t)
    return t


def auto_close_in_tx(session: Session, user: User, t: ServiceTicket) -> bool:
    """Caller holds the ticket lock; never commit or require dispatcher rights."""
    if t.status!='HOAN_THANH':return False
    from .equipment_custody import check_returned
    from .service_recovered_parts import check_received
    try:
        check_received(session,t)
        check_returned(session,t)
    except BusinessError:
        return False
    before=snapshot(t)
    t.status='DA_DONG'
    t.transfer_request=''
    t.due_at=service_sla.due_at('DA_DONG',t.priority,_now(),t.appointment_at,t.appointment_slot)
    _record(session,user,t,'close',before,'HOAN_THANH','Tự đóng: đủ điều kiện')
    return True


def request_transfer(session: Session, user: User, ticket_id: int, reason: str, version: int | None) -> ServiceTicket:
    """Thợ xin chuyển việc cho người khác; điều phối duyệt bằng assign hoặc từ chối bằng reject_transfer."""
    reason = (reason or "").strip()
    with _transaction(session):
        t = _get(session, user, ticket_id, lock=True)
        _check_version(t, version)
        if t.assignee_id != user.id:
            raise BusinessError("FORBIDDEN", "Chỉ thợ đang được giao mới xin chuyển việc.", status=403)
        if t.status not in OPEN:
            raise BusinessError("BAD_STATUS", "Phiếu đã đóng.", {"status": t.status}, status=409)
        if len(reason) < 3:
            raise BusinessError("REASON_REQUIRED", "Phải ghi lý do xin chuyển việc.")
        if t.transfer_request:
            raise BusinessError("TRANSFER_PENDING", "Đã có yêu cầu chuyển việc đang chờ duyệt.", status=409)
        before = snapshot(t)
        t.transfer_request = reason
        _record(session, user, t, "transfer_request", before, t.status, reason)
    return t


def reject_transfer(session: Session, user: User, ticket_id: int, reason: str, version: int | None) -> ServiceTicket:
    _require(user, DISPATCHERS, "Chỉ điều phối hoặc giám đốc được duyệt chuyển việc.")
    with _transaction(session):
        t = _get(session, user, ticket_id, lock=True)
        _check_version(t, version)
        if not t.transfer_request:
            raise BusinessError("NO_TRANSFER", "Phiếu không có yêu cầu chuyển việc.", status=409)
        before = snapshot(t)
        t.transfer_request = ""
        _record(session, user, t, "transfer_reject", before, t.status, (reason or "").strip())
    return t


_ANY = object()
PRIORITY_RANK = {"KHAN": 0, "GAP": 1, "THUONG": 2}


def _search_stmt(user: User, status: str | None = None, assignee_id: int | None = None, overdue: bool = False,
                 q: str | None = None, statuses=None, kind=_ANY, unassigned: bool = False,
                 received_from: datetime | None = None, received_to: datetime | None = None):
    stmt = select(ServiceTicket)
    # Lọc ngày nhận phiếu (created_at): từ đầu ngày received_from tới trước received_to (đã cộng 1 ngày).
    if received_from is not None:
        stmt = stmt.where(ServiceTicket.created_at >= received_from)
    if received_to is not None:
        stmt = stmt.where(ServiceTicket.created_at < received_to)
    if _own_only(user):
        stmt = stmt.where(ServiceTicket.assignee_id == user.id, ~((ServiceTicket.status=='TAM_DUNG') & (ServiceTicket.hold_reason=='CHO_SUA_XUONG')))
    if status is not None:
        stmt = stmt.where(ServiceTicket.status == status)
    if statuses is not None:
        stmt = stmt.where(ServiceTicket.status.in_(tuple(statuses)))
    if assignee_id is not None:
        stmt = stmt.where(ServiceTicket.assignee_id == assignee_id)
    if unassigned:
        stmt = stmt.where(ServiceTicket.assignee_id.is_(None))
    if kind is not _ANY:
        stmt = stmt.where(ServiceTicket.kind.is_(None) if kind is None else ServiceTicket.kind == kind)
    if overdue:
        stmt = stmt.where(ServiceTicket.status.in_(OPEN), ServiceTicket.due_at < _now())
    needle = fold(q)
    if needle:
        stmt = stmt.join(Customer, Customer.code == ServiceTicket.customer_code).where(or_(
            ServiceTicket.number.ilike(f"%{needle}%"),
            ServiceTicket.serial.ilike(f"%{needle}%"),
            and_(*tim.like_all(Customer.search_text, q)),
        ))
    return stmt


def search(session: Session, user: User, status: str | None = None, assignee_id: int | None = None,
           overdue: bool = False, q: str | None = None, limit: int | None = None, *, statuses=None, kind=_ANY,
           unassigned: bool = False, offset: int = 0, by_priority: bool = False,
           received_from: datetime | None = None, received_to: datetime | None = None) -> list[ServiceTicket]:
    stmt = _search_stmt(user, status, assignee_id, overdue, q, statuses, kind, unassigned, received_from, received_to)
    # Quá hạn lâu nhất lên đầu, phiếu không có hạn xếp sau.
    if overdue:
        order = (ServiceTicket.due_at.asc().nulls_last(), ServiceTicket.id.desc())
    elif by_priority:
        rank = case(PRIORITY_RANK, value=ServiceTicket.priority, else_=3)
        order = (rank, ServiceTicket.due_at.asc().nulls_last(), ServiceTicket.id.desc())
    else:
        order = (ServiceTicket.id.desc(),)
    return list(session.scalars(stmt.order_by(*order).offset(offset).limit(limit or get_settings().search_limit * 5)))


def count_by_status(session: Session, user: User, assignee_id: int | None = None, overdue: bool = False,
                    q: str | None = None, kind=_ANY, unassigned: bool = False,
                    received_from: datetime | None = None, received_to: datetime | None = None) -> dict[str, int]:
    """Số phiếu theo trạng thái với cùng bộ lọc của danh sách (trừ lọc trạng thái)."""
    sub = _search_stmt(user, None, assignee_id, overdue, q, None, kind, unassigned, received_from, received_to).subquery()
    return dict(session.execute(select(sub.c.status, func.count()).group_by(sub.c.status)).all())


def open_counts(session: Session) -> dict[int, int]:
    """Số phiếu đang mở của từng thợ, cho màn hình giao thợ."""
    rows = session.execute(
        select(ServiceTicket.assignee_id, func.count()).where(ServiceTicket.status.in_(OPEN), ServiceTicket.assignee_id.is_not(None))
        .group_by(ServiceTicket.assignee_id)
    )
    return {uid: n for uid, n in rows}


def reschedule(session, user, ticket_id, version, appointment_at, appointment_slot=None, note=''):
    with _transaction(session):
        return reschedule_in_tx(session, user, ticket_id, version, appointment_at, appointment_slot, note)


def reschedule_in_tx(session, user, ticket_id, version, appointment_at, appointment_slot=None, note=''):
    _require(user, DISPATCHERS, 'Chỉ điều phối được đổi hẹn trước khi làm.')
    t = _get(session,user,ticket_id,lock=True);_check_version(t,version)
    if t.status not in ('MOI','DA_GIAO','DA_NHAN','DA_HEN'):
        raise BusinessError('BAD_STATUS','Chỉ đổi hẹn trước khi bắt đầu làm.',status=409)
    from .service_appointments import validate
    validate(appointment_at,appointment_slot,_now())
    before=snapshot(t);t.appointment_at=appointment_at;t.appointment_slot=appointment_slot
    t.due_at=service_sla.due_at(t.status,t.priority,_now(),t.appointment_at,t.appointment_slot)
    t.version += 1
    _record(session,user,t,'reschedule',before,t.status,note)
    return t


def update_info(session, user, ticket_id, version, symptom, priority, site_id):
    """Điều phối sửa mô tả lỗi, mức ưu tiên, địa điểm khi phiếu còn mở (TUẤN 03/11/2026).

    Không đổi tiền, máy, thợ hay trạng thái; hạn xử lý giữ nguyên. Thợ thấy thay đổi trong lịch sử
    và nhận thông báo; thợ muốn sửa thì dùng Báo sai thông tin.
    """
    _require(user, DISPATCHERS, 'Chỉ điều phối hoặc giám đốc được sửa thông tin phiếu.')
    symptom = (symptom or '').strip()
    if not symptom or len(symptom) > 4000:
        raise BusinessError('BAD_FORM', 'Mô tả lỗi không được trống (tối đa 4000 ký tự).')
    if priority not in SERVICE_PRIORITIES:
        raise BusinessError('BAD_FORM', 'Mức ưu tiên không hợp lệ.')
    with _transaction(session):
        t = _get(session, user, ticket_id, lock=True); _check_version(t, version)
        if t.status not in OPEN:
            raise BusinessError('BAD_STATUS', 'Phiếu đã hoàn thành, đóng hoặc hủy, không sửa thông tin được.', status=409)
        _check_site_and_serial(session, t.customer_code, site_id, None)
        if (t.symptom, t.priority, t.site_id) == (symptom, priority, site_id):
            return t
        before = snapshot(t)
        changed = [label for label, old, new in (('mô tả lỗi', t.symptom, symptom), ('ưu tiên', t.priority, priority),
                   ('địa điểm', t.site_id, site_id)) if old != new]
        t.symptom, t.priority, t.site_id = symptom, priority, site_id
        if priority == 'KHAN' and t.status == 'MOI' and t.self_claim_until is not None and t.self_claim_until > _now():
            t.self_claim_until = _now()  # đổi sang Khẩn: thôi chờ thợ tự nhận, điều phối giao ngay
        t.version += 1
        _record(session, user, t, 'update_info', before, t.status, 'Sửa ' + ', '.join(changed))
    return t


def create_and_assign(session,user,body,assignee_id,ink=None,ink_price=None):
    with _transaction(session):
        ticket=create_in_tx(session,user,body)
        _ink(session,user,ticket,ink,ink_price)
        return assign_in_tx(session,user,ticket.id,assignee_id,ticket.version)
