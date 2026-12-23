"""Dot · Tích hợp (TUẤN 05/12/2026): cửa để trợ lý Dot vận hành nghiệp vụ hiện có, theo bảng quyền giám đốc bật.

Nguyên tắc (anh Tuấn chọn "toàn quyền, nhạy cảm chờ anh duyệt"):
- Dot dùng khóa riêng (Trợ lý AI › khóa "dot", hết hạn 90 ngày, tạm dừng / thu hồi / tạo khóa mới được) và đứng tên
  tài khoản hệ thống "Dot · Tích hợp" (không đăng nhập được, ẩn khỏi danh sách nhân viên). Không mạo danh người dùng.
- Mỗi thao tác một công tắc, mặc định tắt. Giám đốc có nút "Bật tất cả vận hành".
- 4 nhóm nhạy cảm (đổi quyền người dùng, hủy hàng loạt, xuất hóa đơn, duyệt/chi tiền) là công tắc riêng, không nằm
  trong "Bật tất cả vận hành"; khi có, Dot chỉ gửi đề xuất, giám đốc bấm Duyệt mới chạy.
- Mọi việc gọi đúng hàm nghiệp vụ sẵn có (kiểm dữ liệu, số phiếu, nhật ký như bấm tay). Không ghi thẳng database,
  không chạy lệnh, không xóa cứng, không sửa nhật ký.
- Yêu cầu ghi bắt buộc có mã yêu cầu (Idempotency-Key): gửi lại cùng mã trả đúng kết quả cũ, không tạo trùng.
"""
import hashlib
import json
import re
import secrets
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import audit, part_requests, service_tickets
from .vat import current as vat_now
from .errors import BusinessError
from .models import AiKey, DotPermission, DotRequest, Product, User
from .schemas import ServiceCharges, ServiceTicketIn
from .service_appointments import bounds
from .service_sla import TZ
from .stock_docs import _transaction

USERNAME = 'dot-tich-hop'
FULL_NAME = 'Dot · Tích hợp'
# Vai trò nghiệp vụ của tài khoản hệ thống: đủ cho các hàm Dot được gọi. Tài khoản không đăng nhập được, nên
# quyền thật của Dot là bảng công tắc bên dưới, kiểm ở từng cửa /dot/v1.
ROLES = ['dispatcher', 'sales', 'warehouse']

SENSITIVE_GROUP = 'Nhạy cảm'
# (mã, nhóm, tên, nhạy cảm, đã có cửa). Thêm thao tác mới: thêm dòng ở đây và cửa ở dot_api.
# Việc đổi tiền / tồn kho thật (chốt đơn, ghi sổ kho, thu chi) không nằm ở đây: Dot chỉ lập nháp, người làm ghi sổ.
PERMISSIONS = (
    ('muc_dinh_ky.tao', 'Dịch vụ', 'Tạo phiếu Mực định kỳ', False, True),
    ('dich_vu.xem', 'Dịch vụ', 'Xem phiếu dịch vụ, danh sách thợ', False, True),
    ('dich_vu.lap', 'Dịch vụ', 'Nhận đơn dịch vụ (sửa tại chỗ, mang về, bảo hành)', False, True),
    ('lich.sua', 'Lịch kỹ thuật', 'Đặt / dời giờ hẹn (trước khi thợ bắt đầu làm)', False, True),
    ('phan_cong.giao', 'Phân công', 'Giao / đổi thợ', False, True),
    ('phan_cong.tu_giao', 'Phân công', 'Tự giao việc sau khi chốt (cần bật cả Giao / đổi thợ)', False, True),
    ('khach_hang.xem', 'Khách hàng', 'Tra cứu khách hàng', False, True),
    ('khach_hang.sua', 'Khách hàng', 'Tạo / sửa khách hàng (không đổi hạn mức nợ)', False, True),
    ('ban_hang.xem', 'Bán hàng', 'Xem báo giá, đơn bán', False, True),
    ('ban_hang.lap', 'Bán hàng', 'Lập báo giá, đơn bán nháp (người làm chốt)', False, True),
    ('bao_gia.phat_hanh', 'Bán hàng', 'Phát hành báo giá (chuyển sang Đã gửi, không nhắn khách)', False, True),
    ('bao_gia.pdf', 'Bán hàng', 'Xuất PDF báo giá đã phát hành', False, True),
    ('ban_hang.tu_chot', 'Bán hàng', 'Tự xác nhận đơn bán khi khách đồng ý rõ qua Zalo (sai lệch thì chuyển người)', False, True),
    ('kho.xem', 'Kho', 'Xem tồn kho (không giá vốn)', False, True),
    ('kho.phieu', 'Kho', 'Lập phiếu kho nháp (thủ kho ghi sổ)', False, True),
    ('bao_cao.xem', 'Báo cáo', 'Xem báo cáo vận hành (không số tiền)', False, True),
    ('cham_cong.xem', 'Chấm công', 'Tra cứu chấm công', False, True),
    ('nguoi_dung.doi_quyen', SENSITIVE_GROUP, 'Đổi quyền người dùng', True, False),
    ('hang_loat.huy', SENSITIVE_GROUP, 'Hủy / ngừng hàng loạt', True, False),
    ('hoa_don.xuat', SENSITIVE_GROUP, 'Xuất hóa đơn', True, False),
    ('tien.duyet_chi', SENSITIVE_GROUP, 'Duyệt hoặc chi tiền', True, False),
)
BY_CODE = {p[0]: p for p in PERMISSIONS}
# Quyền giám đốc bật riêng từng cái (TUẤN 05/12/2026): không nằm trong nút "Bật tất cả vận hành".
MANUAL = frozenset({'bao_gia.phat_hanh', 'bao_gia.pdf', 'ban_hang.tu_chot', 'phan_cong.tu_giao'})
REQUEST_ID = re.compile(r'^[A-Za-z0-9_.:-]{8,64}$')


def _director(user):
    if not user.active or 'director' not in user.roles:
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được đổi quyền của Dot.', status=403)


def dot_user(session) -> User:
    """Tài khoản đứng tên việc Dot làm. active=False: không đăng nhập được, không hiện trong danh sách người làm."""
    user = session.scalar(select(User).where(User.username == USERNAME))
    if user is None:
        from .security import hash_password
        user = User(username=USERNAME, full_name=FULL_NAME, password_hash=hash_password(secrets.token_urlsafe(32)),
                    roles=list(ROLES), active=False)
        session.add(user)
        session.commit()
    elif sorted(user.roles or []) != sorted(ROLES) or user.active:
        # Tài khoản tạo từ bản trước (chỉ có vai điều phối): cập nhật vai cho đủ các cửa mới, vẫn không đăng nhập được.
        before = dict(roles=list(user.roles or []), active=user.active)
        user.roles, user.active = list(ROLES), False
        audit.record(session, None, 'dot.system_user', 'user', str(user.id), before, dict(roles=list(ROLES), active=False))
        session.commit()
    return user


# ---------- Bảng quyền ----------

def states(session) -> dict[str, DotPermission]:
    return {r.code: r for r in session.scalars(select(DotPermission))}


def table(session) -> list[dict]:
    """Bảng quyền cho màn giám đốc và cho Dot tự xem: nhóm → thao tác, trạng thái bật/tắt."""
    rows = states(session)
    groups: dict[str, list] = {}
    for code, group, label, sensitive, ready in PERMISSIONS:
        r = rows.get(code)
        groups.setdefault(group, []).append(dict(code=code, label=label, sensitive=sensitive, ready=ready, manual=code in MANUAL,
                                                 enabled=bool(r and r.enabled and ready), version=r.version if r else 0))
    return [dict(group=g, sensitive=g == SENSITIVE_GROUP, items=items) for g, items in groups.items()]


def _set(session, user, code, enabled, version=None):
    spec = BY_CODE.get(code)
    if spec is None:
        raise BusinessError('BAD_PERMISSION', 'Không có thao tác này.', status=404)
    if enabled and not spec[4]:
        raise BusinessError('NOT_READY', 'Thao tác này chưa có cửa cho Dot, chưa bật được.', status=409)
    row = session.get(DotPermission, code, with_for_update=True)
    if version is not None and version != (row.version if row else 0):
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa đổi quyền này, hãy tải lại.', status=409)
    before = dict(enabled=bool(row and row.enabled))
    if row is None:
        row = DotPermission(code=code, enabled=bool(enabled), version=1, updated_by=user.id)
        session.add(row)
    else:
        if row.enabled == bool(enabled):
            return row
        row.enabled, row.version, row.updated_by, row.updated_at = bool(enabled), row.version + 1, user.id, datetime.now(TZ)
    session.flush()
    audit.record(session, user, 'dot.permission', 'dot_permission', code, before, dict(enabled=row.enabled, label=spec[2]))
    return row


def set_permission(session, user, code: str, enabled: bool, version: int | None):
    _director(user)
    with _transaction(session):
        return _set(session, user, code, enabled, version)


def enable_all_operational(session, user) -> int:
    """Nút "Bật tất cả vận hành": bật mọi thao tác thường ngày đã có cửa. Không bật nhóm nhạy cảm."""
    _director(user)
    count = 0
    with _transaction(session):
        for code, _, _, sensitive, ready in PERMISSIONS:
            if ready and not sensitive and code not in MANUAL:
                row = session.get(DotPermission, code)
                if not (row and row.enabled):
                    _set(session, user, code, True)
                    count += 1
    return count


def disable_all(session, user) -> int:
    _director(user)
    count = 0
    with _transaction(session):
        for row in list(session.scalars(select(DotPermission).where(DotPermission.enabled.is_(True)).with_for_update())):
            _set(session, user, row.code, False)
            count += 1
    return count


def is_enabled(session, code: str) -> bool:
    spec = BY_CODE.get(code)
    row = session.get(DotPermission, code)
    return bool(spec and spec[4] and row is not None and row.enabled)


def require(session, code: str):
    spec = BY_CODE.get(code)
    row = session.get(DotPermission, code)
    if spec is None or not spec[4] or row is None or not row.enabled:
        raise BusinessError('DOT_PERMISSION', f'Giám đốc chưa bật quyền "{spec[2] if spec else code}" cho Dot.',
                            {'permission': code}, status=403)


# ---------- Chống gửi lặp ----------

def _hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _replay(session, request_id, action, body_hash):
    row = session.scalar(select(DotRequest).where(DotRequest.request_id == request_id))
    if row is None:
        return None
    if row.action != action or row.body_hash != body_hash:
        raise BusinessError('IDEMPOTENCY_MISMATCH', 'Mã yêu cầu này đã dùng cho một yêu cầu khác. Mỗi yêu cầu mới phải có mã mới.',
                            {'request_id': request_id}, status=409)
    return dict(row.response, lap_lai=True)


def _check_request_id(request_id):
    if not request_id or not REQUEST_ID.match(request_id):
        raise BusinessError('REQUEST_ID_REQUIRED', 'Thiếu hoặc sai Idempotency-Key (8–64 ký tự chữ, số, - _ . :).', status=400)


def run_once(session, key: AiKey, request_id: str, action: str, body: dict, work):
    """Chạy work(actor) đúng một lần cho mỗi mã yêu cầu, cùng một transaction với việc ghi lại kết quả.
    work trả (entity, entity_id, response). Lỗi giữa chừng thì không còn gì được lưu, kể cả mã yêu cầu."""
    _check_request_id(request_id)
    # Kiểm quyền trước cả khi trả kết quả cũ: giám đốc tắt quyền thì gửi lại cũng bị từ chối.
    require(session, action)
    body_hash = _hash(body)
    done = _replay(session, request_id, action, body_hash)
    if done is not None:
        return done
    actor = dot_user(session)
    try:
        with _transaction(session):
            entity, entity_id, response = work(actor)
            session.add(DotRequest(request_id=request_id, action=action, body_hash=body_hash, entity=entity,
                                   entity_id=str(entity_id), response=response, key_id=key.id))
            session.flush()
            audit.record(session, actor, 'dot.' + action, entity, str(entity_id), None,
                         dict(request_id=request_id, key=key.prefix, **{k: response.get(k) for k in ('ma_phieu', 'tong_cong')}))
    except IntegrityError:
        # Hai yêu cầu cùng mã chạy song song: yêu cầu sau trả kết quả của yêu cầu trước.
        done = _replay(session, request_id, action, body_hash)
        if done is None:
            raise
        return done
    return dict(response, lap_lai=False)


# ---------- Mực định kỳ ----------

class InkLine(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ma_hang: str = Field(min_length=1, max_length=16)
    so_luong: int = Field(strict=True, gt=0, le=1000)
    don_gia_chua_vat: int = Field(strict=True, ge=0, le=1_000_000_000)
    # Bỏ trống = thuế suất mặc định của app (Thiết lập tài chính > Thuế VAT mặc định), như giá mực hợp đồng trên màn nhận đơn.
    vat: int | None = None

    @field_validator('vat')
    @classmethod
    def vat_rate(cls, value):
        if value is not None and value not in (0, 5, 8, 10):
            raise ValueError('Thuế suất chỉ nhận 0, 5, 8 hoặc 10.')
        return value


class InkTicketIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ma_khach: str = Field(min_length=1, max_length=16)
    dia_diem_id: int | None = Field(default=None, ge=1)
    serial: str | None = Field(default=None, max_length=64)
    ngay_giao: date
    ca_giao: str = Field(pattern='^(SANG|CHIEU)$')
    dong: list[InkLine] = Field(min_length=1, max_length=20)
    ghi_chu: str = Field(default='', max_length=500)


def create_ink_ticket(session, key: AiKey, request_id: str, body: InkTicketIn) -> dict:
    """Tạo trọn phiếu Mực định kỳ trong một transaction: phiếu DV (hẹn theo ca), yêu cầu cấp mực Chờ cấp, dòng tiền chưa VAT."""
    def work(actor):
        appointment = datetime.combine(body.ngay_giao, bounds(body.ca_giao)[0], TZ)
        symptom = 'Giao mực định kỳ (Dot)' + (': ' + body.ghi_chu if body.ghi_chu else '')
        t = service_tickets.create_in_tx(session, actor, ServiceTicketIn(
            customer_code=body.ma_khach, site_id=body.dia_diem_id, serial=body.serial, kind='MUC_DINH_KY',
            symptom=symptom, appointment_at=appointment, appointment_slot=body.ca_giao))
        requests = part_requests.add_ink_in_tx(session, actor, t, [(x.ma_hang, x.so_luong) for x in body.dong])
        names = dict(session.execute(select(Product.code, Product.name).where(Product.code.in_([x.ma_hang for x in body.dong]))).all())
        from .service_charges import set_charges_in_tx
        set_charges_in_tx(session, actor, t, ServiceCharges(billing='THU_TIEN', lines=[
            dict(kind='PHI', description=f'Mực định kỳ · {x.ma_hang} {names.get(x.ma_hang, "")}'.strip()[:500],
                 qty=x.so_luong, unit_price=x.don_gia_chua_vat, vat_rate=vat_now() if x.vat is None else x.vat)
            for x in body.dong]))
        net = sum(x.amount for x in t.lines)
        vat = sum(x.vat_amount for x in t.lines)
        return 'service_ticket', t.id, dict(
            ma_phieu=t.number, phieu_id=t.id, trang_thai=t.status, ma_khach=t.customer_code,
            hen=appointment.isoformat(timespec='minutes'), ca_giao=body.ca_giao,
            yeu_cau_kho=[r.number for r in requests], tong_chua_vat=net, tien_vat=vat, tong_cong=net + vat)
    return run_once(session, key, request_id, 'muc_dinh_ky.tao', body.model_dump(mode='json'), work)
