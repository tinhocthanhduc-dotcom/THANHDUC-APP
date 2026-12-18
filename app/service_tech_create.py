"""Thợ tự tạo phiếu phát sinh ngoài app (TUẤN duyệt 05/12/2026).

Khách gọi thẳng thợ, hoặc nhờ thêm việc khi thợ đang ở chỗ: thợ bấm + ở màn Hôm nay để lập phiếu dịch vụ,
phiếu giao luôn cho chính thợ (Đã nhận; Sửa tại chỗ thì vào Đang làm ngay). TUẤN 08/12/2026 bỏ bước điều phối
xác nhận: phiếu ghi xác nhận luôn lúc tạo, hoa hồng tính như phiếu được giao. Tiền, vật tư, kho đi như phiếu thường.

Quy tắc TUẤN chốt: không giới hạn số phiếu mỗi ngày, bật cho mọi thợ (TD_THO_TAO_PHIEU), được Miễn phí (lý do
bắt buộc như phiếu thường, điều phối soát khi xác nhận). Thợ không chọn Bảo hành, Khẩn; cùng máy đang có phiếu
mở thì không tạo phiếu mới.

Khách mang máy tới (TUẤN 17/12/2026): thợ đang ở cửa hàng nhận máy khách mang tới bằng chính phiếu phát sinh. Đi đúng luồng
nhận máy tại quầy (service_counter.intake): phiếu Mang về, ảnh nhận máy, máy vào Kho kỹ thuật, phiếu chờ sửa ở xưởng; báo giá,
khách đồng ý, giao thợ sửa vẫn do điều phối như máy nhận tại quầy.
"""
from datetime import timedelta

from sqlalchemy import func, select

from . import attachments, service_sla
from . import service_tickets as svc
from .config import get_settings
from .errors import BusinessError
from .models import ServiceTicket, User
from .schemas import ServiceTicketIn

NOTE = 'Thợ tự tạo'
KINDS = ('SUA_TAI_CHO', 'MANG_VE', 'MUC_DINH_KY')
# Loại việc không bắt chọn máy: Mực định kỳ (TUẤN 12/12/2026), Sửa tại chỗ (TUẤN 18/12/2026: nạp hộp mực khách
# mang tới lấy liền, gắn mực, vệ sinh). Không có máy thì không có serial, không tạo Thiết bị.
NO_MACHINE_KINDS = ('SUA_TAI_CHO', 'MUC_DINH_KY')
# CUA_HANG (TUẤN 18/12/2026): khách mang hộp mực/máy tới cửa hàng, làm lấy liền.
SOURCES = {'GOI_THO': 'Gọi thẳng thợ', 'TAI_CHO': 'Đang ở chỗ khách', 'CUA_HANG': 'Khách tới cửa hàng', 'GIOI_THIEU': 'Người quen giới thiệu'}
FAULTS = ('Kẹt giấy', 'In mờ', 'Hết mực', 'Lỗi nguồn', 'Báo lỗi', 'Vệ sinh máy', 'Cài đặt máy in')
SAME_CUSTOMER_DAYS = 7
WALK_IN = 'KHACH_TOI'  # loại việc trên form thợ, lưu thành phiếu Mang về nhận tại quầy


def enabled() -> bool:
    return bool(get_settings().tho_tao_phieu)


def can_create(user: User) -> bool:
    return enabled() and svc.TECHNICIAN in user.roles and bool(user.active)


def _require(user: User):
    if not enabled():
        raise BusinessError('DISABLED', 'Giám đốc đang tắt chức năng thợ tự tạo phiếu.', status=403)
    if svc.TECHNICIAN not in user.roles or not user.active:
        raise BusinessError('FORBIDDEN', 'Chỉ kỹ thuật viên được tự tạo phiếu phát sinh.', status=403)


def _temp_serial(session, body: ServiceTicketIn) -> ServiceTicketIn:
    m = body.new_machine
    if m is not None and m.serial.strip() == svc.TEMP_SERIAL:
        # Máy mất tem: app cấp mã tạm MT-yy-nnnnn như màn nhận đơn (TUẤN 13/11/2026).
        from .doc_numbers import next_number
        m = m.model_copy(update={'serial': next_number(session, 'MT', svc._now().astimezone(service_sla.TZ).date()),
                                 'note': (m.note + '\n' if m.note else '') + 'Máy mất tem, mã tạm do app cấp.'})
        body = body.model_copy(update={'new_machine': m})
    return body


def create_walk_in(session, user: User, body: ServiceTicketIn, accessories, accessories_note: str, condition_note: str,
                   photo: tuple[str, bytes] | None, gps: str = '') -> ServiceTicket:
    """Khách mang máy tới cửa hàng, thợ nhận: như nhận tại quầy, phiếu ghi thợ tự tạo, đứng tên thợ nhận (điều phối đổi thợ sửa được)."""
    from . import service_counter
    _require(user)
    if body.priority != 'THUONG' or body.warranty_of_id is not None or body.appointment_at is not None:
        raise BusinessError('BAD_FORM', 'Phiếu thợ tự tạo không chọn ưu tiên, bảo hành hay lịch hẹn.')
    if not photo or not photo[1]:
        raise BusinessError('PHOTO_REQUIRED', 'Chụp 1 ảnh máy trước khi tạo phiếu.')
    if not body.serial and body.new_machine is None:
        raise BusinessError('MACHINE_REQUIRED', 'Chọn máy của khách hoặc Máy mới.')

    def prepare(b):
        serial = svc._serial(b.serial)
        if serial:
            dup = session.scalar(select(ServiceTicket.number).where(ServiceTicket.serial == serial, ServiceTicket.status.in_(svc.OPEN)))
            if dup:
                raise BusinessError('DUPLICATE_OPEN', f'Máy này đang có phiếu mở {dup}. Làm tiếp trên phiếu đó, không tạo phiếu mới.',
                                    {'number': dup}, status=409)
        return _temp_serial(session, b)

    def mark(t):
        # Ghi trước bước "Nhận máy tại quầy" để nhật ký của bước đó có luôn cờ thợ tự tạo. Thợ nhận máy đứng tên phiếu
        # như máy thợ mang về xưởng; điều phối đổi thợ sửa ở Bảng xưởng nếu người khác sửa.
        t.assignee_id = user.id
        t.tech_created, t.lead_source = True, ''
        t.confirmed_at, t.confirmed_by = svc._now(), user.id

    return service_counter.intake(session, user, body.model_copy(update={'kind': 'MANG_VE'}), accessories, accessories_note,
                                  condition_note, photo, _technician=True,
                                  _before=prepare, _mark=mark,
                                  _note=NOTE + ' · khách mang máy tới cửa hàng' + (f' · GPS {gps}' if gps else ''))


def create(session, user: User, body: ServiceTicketIn, lead_source: str, photo: tuple[str, bytes] | None,
           gps: str = '') -> ServiceTicket:
    _require(user)
    if body.kind not in KINDS:
        raise BusinessError('BAD_KIND', 'Chọn loại việc: Sửa tại chỗ, Mang về hoặc Mực định kỳ.')
    if body.priority != 'THUONG' or body.warranty_of_id is not None or body.appointment_at is not None:
        raise BusinessError('BAD_FORM', 'Phiếu thợ tự tạo không chọn ưu tiên, bảo hành hay lịch hẹn.')
    if lead_source not in SOURCES:
        raise BusinessError('LEAD_REQUIRED', 'Chọn khách đến từ đâu.')
    if not photo or not photo[1]:
        raise BusinessError('PHOTO_REQUIRED', 'Chụp 1 ảnh máy trước khi tạo phiếu.')
    with svc._transaction(session):
        serial = svc._serial(body.serial)
        if serial:
            # Khóa theo máy để hai phiếu cùng máy tạo cùng lúc không lọt.
            from sqlalchemy import text
            session.execute(text('select pg_advisory_xact_lock(hashtext(:k))'), {'k': 'tho-tao:' + serial})
            dup = session.scalar(select(ServiceTicket.number).where(ServiceTicket.serial == serial, ServiceTicket.status.in_(svc.OPEN)))
            if dup:
                raise BusinessError('DUPLICATE_OPEN', f'Máy này đang có phiếu mở {dup}. Làm tiếp trên phiếu đó, không tạo phiếu mới.',
                                    {'number': dup}, status=409)
        body = _temp_serial(session, body)
        t = svc.create_in_tx(session, user, body, _technician=True)
        t.tech_created, t.lead_source = True, lead_source
        before, from_status = svc.snapshot(t), t.status
        now = svc._now()
        t.assignee_id, t.status = user.id, 'DA_GIAO'
        t.due_at = service_sla.due_at('DA_GIAO', t.priority, now, None)
        svc._record(session, user, t, 'assign', before, from_status, NOTE + (f' · GPS {gps}' if gps else ''))
        svc.transition_in_tx(session, user, t, 'DA_NHAN', NOTE)
        # TUẤN 08/12/2026: bỏ bước điều phối xác nhận; phiếu ghi xác nhận luôn lúc tạo (người tạo) nên hoa hồng
        # tính như phiếu được giao. Cột confirmed_* giữ lại để biết phiếu nào thợ tự tạo, ai tạo, lúc nào.
        t.confirmed_at, t.confirmed_by = now, user.id
        attachments.add(session, user, 'service_ticket', str(t.id), 'TRUOC', photo[0] or 'anh.jpg', photo[1], _in_tx=True)
        if t.kind == 'SUA_TAI_CHO':
            # Sửa tại chỗ: thợ đang ở chỗ khách, làm ngay, không qua bước hẹn khách (TUẤN 08/12/2026).
            t.appointment_at = now
            svc.transition_in_tx(session, user, t, 'DANG_LAM', NOTE)
    return t


def pending():
    """Điều kiện phiếu thợ tự tạo chờ điều phối xác nhận (dùng trong where)."""
    t = ServiceTicket
    return t.tech_created.is_(True) & t.confirmed_at.is_(None) & (t.status != 'DA_HUY')


def confirm(session, user: User, ticket_id: int, version: int | None) -> ServiceTicket:
    if not svc.has_role(user, *svc.DISPATCHERS):
        raise BusinessError('FORBIDDEN', 'Chỉ điều phối hoặc giám đốc xác nhận phiếu thợ tự tạo.', status=403)
    with svc._transaction(session):
        t = svc._get(session, user, ticket_id, lock=True)
        svc._check_version(t, version)
        if not t.tech_created:
            raise BusinessError('NOT_TECH_CREATED', 'Phiếu này không phải phiếu thợ tự tạo.', status=409)
        if t.confirmed_at is not None:
            raise BusinessError('ALREADY_CONFIRMED', f'Phiếu {t.number} đã được xác nhận.', status=409)
        if t.status == 'DA_HUY':
            raise BusinessError('BAD_STATUS', f'Phiếu {t.number} đã hủy.', status=409)
        before = svc.snapshot(t)
        t.confirmed_at, t.confirmed_by = svc._now(), user.id
        svc._record(session, user, t, 'confirm_tech', before, t.status, 'Điều phối xác nhận phiếu thợ tự tạo')
    return t


def flags(session, t: ServiceTicket) -> list[str]:
    """Cờ để điều phối soát kỹ khi xác nhận."""
    out = []
    if t.billing == 'MIEN_PHI':
        out.append('Miễn phí' + (f': {t.free_reason}' if t.free_reason else ''))
    since = t.created_at - timedelta(days=SAME_CUSTOMER_DAYS)
    other = session.scalar(select(ServiceTicket.number).where(
        ServiceTicket.customer_code == t.customer_code, ServiceTicket.id != t.id, ServiceTicket.status != 'DA_HUY',
        ServiceTicket.created_at >= since, ServiceTicket.created_at <= t.created_at + timedelta(days=SAME_CUSTOMER_DAYS))
        .order_by(ServiceTicket.id.desc()).limit(1))
    if other:
        out.append(f'Cùng khách có phiếu {other} trong {SAME_CUSTOMER_DAYS} ngày')
    return out


def pending_count(session) -> int:
    return session.scalar(select(func.count()).select_from(ServiceTicket).where(pending())) or 0
