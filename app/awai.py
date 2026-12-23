"""Cổng AWAI R1 (Siêu Tốc Việt), TUẤN 02/12/2026. CHỈ ĐỌC, bản chạy thử.

Không viết lại tra cứu: mọi công cụ READ gọi đúng hàm Trợ lý Zalo đã duyệt (app/zalo_tra_cuu.py, app/zalo_agent.py)
và Việc của tôi (app/my_work.py), với đúng quyền của nhân viên đang hỏi. Cổng chỉ thêm các lớp bảo vệ:

1. Công tắc tổng TD_AWAI_ENABLED (mặc định tắt) → 503.
2. Khóa riêng 'awai' (phạm vi awai_read) của Trợ lý AI: băm, thu hồi, tạm dừng, chỉ dùng trong máy chủ, hết hạn sau
   TD_AWAI_KEY_DAYS ngày. Không dùng chung khóa/phiên với ChatGPT, Codex, Growth OS.
3. Mã gắn nhân viên (tdu_…) do giám đốc tạo: app kiểm vai trò THẬT của nhân viên đó; AWAI không tự khai vai trò được.
4. Chống lặp: X-AWAI-Request-Id duy nhất + X-AWAI-Timestamp lệch tối đa TD_AWAI_CLOCK_SKEW_SECONDS.
5. Giới hạn tần suất theo khóa và theo nhân viên (đếm trong 60 giây, ở database nên đúng cả khi nhiều tiến trình).
6. Danh sách công cụ cố định; công cụ ngoài danh sách → 404, WRITE luôn khóa (không có hàm chạy), không có DELETE.
7. Kiểm tham số theo schema (chỉ chuỗi, có độ dài tối đa, enum) trước khi chạy.
8. Lọc trường trả về theo allowlist từng công cụ: SĐT, địa chỉ, giá vốn, lương, hoa hồng không bao giờ ra ngoài.
9. Mỗi yêu cầu một dòng awai_requests + một dòng audit_log 'ai.awai_tool' (xem ở Đội AI › Nhật ký).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import ai_agent, audit
from .config import get_settings
from .errors import BusinessError
from .models import AiKey, AwaiRequest, AwaiUserLink, User

AGENT = 'awai'
SCOPE = 'awai_read'
VERSION = 'R1'
USER_PREFIX = 'tdu_'
REQUEST_ID = re.compile(r'^[A-Za-z0-9._:-]{16,64}$')
ARG_MAX = 120
STATUS_LABELS = {'DA_TRA': 'Đã trả', 'TU_CHOI': 'Từ chối', 'LOI': 'Lỗi', 'NHAN': 'Đang chạy'}
ALWAYS = frozenset(('loi', 'ghi_chu'))  # R2: bỏ 'link' (địa chỉ nội bộ không cần cho AWAI)
STR_MAX = 200
# R3 (TUẤN 03/12/2026): chữ tự do (lỗi khách báo, ghi chú) là nội dung KHÔNG TIN CẬY: cắt 120 ký tự, gắn nhãn untrusted_fields.
UNTRUSTED = ('loi', 'ghi_chu')
FREE_MAX = 120
_PHONE = re.compile(r'(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?!\d)')
_EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')


def _now():
    return ai_agent._now()


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------- Danh sách công cụ ----------

@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    mode: str  # READ | WRITE (DELETE không bao giờ có)
    description: str
    params: dict
    required: tuple
    fields: frozenset
    backend: str
    roles: str
    allow: Callable[[User], bool]
    run: Callable | None = None
    enabled: bool = True
    approval: str = 'Không cần (chỉ đọc)'
    verify: str = 'Trả as_of; AWAI đọc lại bằng chính công cụ này khi cần số mới.'
    output: dict = field(default_factory=dict)

    def output_schema(self) -> dict:
        return output_schema(self.fields | ALWAYS)

    def input_schema(self) -> dict:
        return dict(type='object', properties=self.params, required=list(self.required), additionalProperties=False)

    def public(self) -> dict:
        return dict(name=self.name, title=self.title, mode=self.mode, enabled=self.enabled, description=self.description,
                    input_schema=self.input_schema(), output_fields=sorted(self.fields | ALWAYS), output_schema=self.output_schema(), backend=self.backend,
                    required_roles=self.roles, approval=self.approval, verify=self.verify)


# ---------- Schema kết quả (R2) ----------
# Bộ lọc không phân tầng: ở MỌI tầng object chỉ có các trường trong allowlist của công cụ. Schema mô tả đúng như vậy:
# một kiểu "node" đệ quy, mỗi trường có kiểu cố định; chuỗi tối đa STR_MAX ký tự, đã che SĐT/email.
_STR = dict(type=['string', 'null'], maxLength=STR_MAX)
_INT = dict(type=['integer', 'null'])
_NUM = dict(type=['number', 'null'])
_BOOL = dict(type=['boolean', 'null'])
_STRS = dict(type='array', items=dict(type='string', maxLength=STR_MAX), maxItems=50)
_NODE = {'$ref': '#/$defs/node'}
_NODES = dict(type='array', items=_NODE, maxItems=50)
FIELD_TYPES = {
    **{f: _STR for f in ('ten', 'ma', 'don_vi', 'du_kien', 'khach', 'lan_cuoi', 'model', 'goi', 'gia_hop_dong', 'serial', 'may',
                         'bao_hanh_may_den', 'bao_hanh_sua_den', 'lan_sua_gan_nhat', 'loai', 'trang_thai', 'ngay_tao', 'hen_giao',
                         'da_giao_luc', 'tho', 'hen', 'han', 'loi', 'ngay_nhan', 'tre', 'ky', 'tu', 'den', 'nhom', 'number', 'status',
                         'customer', 'due_at', 'appointment_at', 'cong_cu_goc', 'luc')},
    **{f: {**_STR, 'maxLength': FREE_MAX, 'x-untrusted': True} for f in UNTRUSTED},
    'tinh_trang': dict(type='string', enum=['DONE', 'REJECTED', 'FAILED', 'UNKNOWN']),
    'ma_yeu_cau': dict(type='string', maxLength=64), 'ma_loi': dict(type=['string', 'null'], maxLength=32), 'so_dong': _INT,
    **{f: _INT for f in ('so_don', 'con_no_gom_vat', 'trong_do_dang_o_nhan_vien', 'khach_chua_tra', 'so_chung_tu', 'con_no', 'so_ngay',
                         'doanh_so_cua_toi_chua_vat', 'doanh_thu_ban_hang_chua_vat', 'doanh_thu_dich_vu_chua_vat',
                         'tong_doanh_thu_chua_vat', 'so_don_giao', 'da_thu_da_xac_nhan', 'so_lan_thu', 'so_tien', 'so_lan',
                         'tong_qua_hen', 'hoan_thanh_hom_nay', 'dang_mo', 'bao_hanh_thang', 'gia_ban_chua_vat', 'tai_cua_hang', 'tan_noi',
                         'chinh_hang_tai_cua_hang', 'chinh_hang_tan_noi', 'id')},
    **{f: _NUM for f in ('so_luong', 'da_giu_cho_don', 'con_ban_duoc', 'qty')},
    **{f: _BOOL for f in ('con_bao_hanh_may', 'con_bao_hanh_sua', 'overdue')},
    **{f: _STRS for f in ('vai_tro', 'cong_cu', 'phieu_hoan_thanh_hom_nay', 'serial_gan_giong', 'model_gan_giong', 'cac_tho')},
    **{f: _NODES for f in ('ket_qua', 'hang_muc', 'da_mua', 'nhom_viec', 'dong', 'phieu_dang_mo_theo_thu_tu')},
    **{f: _NODE for f in ('dang_ve', 'gia_gom_vat', 'bao_thu_cho_xac_nhan_hien_tai')},
    'so': dict(type=['string', 'integer', 'null'], maxLength=STR_MAX),  # số chứng từ, hoặc số việc trong nhóm
    'kho': dict(oneOf=[_NODES, dict(type='string', maxLength=STR_MAX)]),  # danh sách kho, hoặc "Hết hàng ở mọi kho"
}


def output_schema(fields) -> dict:
    missing = set(fields) - set(FIELD_TYPES)
    assert not missing, f'Thiếu kiểu cho trường: {missing}'
    node = dict(type='object', additionalProperties=False, properties={f: FIELD_TYPES[f] for f in sorted(fields)})
    return {'$schema': 'https://json-schema.org/draft/2020-12/schema', '$defs': {'node': node}, '$ref': '#/$defs/node'}


_PY = {'string': str, 'integer': int, 'number': (int, float), 'boolean': bool, 'null': type(None), 'object': dict, 'array': list}


def conform(value, schema, root=None, path='$') -> str | None:
    """Kiểm kết quả theo đúng tập con JSON Schema ở trên. Trả đường dẫn chỗ sai, None nếu khớp (không cần thư viện ngoài)."""
    root = root or schema
    if '$ref' in schema:
        return conform(value, root['$defs']['node'], root, path)
    if 'oneOf' in schema:
        return None if any(conform(value, s, root, path) is None for s in schema['oneOf']) else path
    types = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
    ok = any(isinstance(value, _PY[t]) and not (t in ('integer', 'number') and isinstance(value, bool)) for t in types)
    if not ok:
        return path
    if isinstance(value, str) and len(value) > schema.get('maxLength', 10 ** 9):
        return path
    if 'enum' in schema and value not in schema['enum']:
        return path
    if isinstance(value, dict):
        props = schema.get('properties', {})
        for k, v in value.items():
            if k not in props:
                return f'{path}.{k}'
            bad = conform(v, props[k], root, f'{path}.{k}')
            if bad:
                return bad
    if isinstance(value, list):
        if len(value) > schema.get('maxItems', 10 ** 9):
            return path
        for i, v in enumerate(value):
            bad = conform(v, schema['items'], root, f'{path}[{i}]')
            if bad:
                return bad
    return None


def _s(desc: str, max_len: int = ARG_MAX, enum=None) -> dict:
    out = dict(type='string', description=desc, maxLength=max_len)
    if enum:
        out['enum'] = list(enum)
    return out


def _rights(user):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.rights(user)


def _staff(user) -> bool:
    return bool(user.active and set(user.roles) - {'admin'})


def _run_whoami(session, user, args):
    return dict(ten=user.full_name, vai_tro=list(user.roles), cong_cu=[t.name for t in tools_for(user)])


def _run_my_work(session, user, args):
    return dict(nhom_viec=ai_agent._work(session, user))


def _run_stock(session, user, args):
    from . import zalo_agent
    return zalo_agent.tool_stock(session, args.get('tu_khoa'), zalo_agent.can_do(user)['price'])


def _run_customers(session, user, args):
    from . import zalo_agent
    return zalo_agent.tool_customers(session, args.get('tu_khoa'))


def _run_history(session, user, args):
    from . import zalo_agent
    return zalo_agent.tool_history(session, args.get('ma_khach'), args.get('tu_khoa'))


def _run_repair(session, user, args):
    from . import zalo_agent
    return zalo_agent.tool_repair_prices(session, args.get('model'), args.get('tu_khoa'), args.get('ma_khach'))


def _run_warranty(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_warranty(session, args.get('serial'))


def _run_status(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_status(session, user, _rights(user), args.get('so_hoac_ma_khach'))


def _run_overdue(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_overdue(session, user, _rights(user))


def _run_technician(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_technician(session, user, _rights(user), args.get('ten_tho', ''))


def _run_debt(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_debt(session, user, args.get('ma_khach'))


def _run_revenue(session, user, args):
    from . import zalo_tra_cuu
    return zalo_tra_cuu.tool_revenue(session, user, _rights(user), args.get('ky'))


def _can_repair(user):
    from . import price_book
    return price_book.can_view(user)


def _run_reconcile(session, user, args):
    """R3 đối soát khi mất ACK: chỉ trạng thái, không nội dung. Chỉ thấy yêu cầu của chính nhân viên này; còn lại UNKNOWN.
    UNKNOWN nghĩa là chưa có dòng nào được ghi (yêu cầu chưa tới, hoặc lỗi giữa chừng đã hoàn tác: chưa có kết quả nào)."""
    rid = args.get('ma_yeu_cau', '')
    row = session.scalar(select(AwaiRequest).where(AwaiRequest.request_id == rid))
    if row is None or row.user_id != user.id:
        return dict(ma_yeu_cau=rid, tinh_trang='UNKNOWN')
    state = {'DA_TRA': 'DONE', 'TU_CHOI': 'REJECTED', 'LOI': 'FAILED'}.get(row.status, 'UNKNOWN')
    return dict(ma_yeu_cau=rid, tinh_trang=state, ma_loi=row.error_code or None, cong_cu_goc=row.tool, so_dong=row.rows,
                luc=row.created_at.astimezone(ai_agent.TZ).isoformat() if row.created_at else None)


TICKET_FIELDS = ('so', 'loai', 'trang_thai', 'tho', 'hen', 'han', 'loi', 'ngay_nhan', 'khach')
PERIODS = ('hom_nay', 'hom_qua', 'tuan_nay', 'thang_nay', 'thang_truoc')

_READ = (
    Tool('toi_la_ai', 'Tôi là ai', 'READ', 'Tên, vai trò của nhân viên đang hỏi và các công cụ người đó được dùng.',
         {}, (), frozenset(('ten', 'vai_tro', 'cong_cu')), 'users (tài khoản app)', 'Mọi nhân viên đã gắn', _staff, _run_whoami),
    Tool('viec_cua_toi', 'Việc của tôi', 'READ', 'Các nhóm việc đang chờ chính nhân viên này (như màn Việc của tôi), tối đa 10 dòng mỗi nhóm, không có số tiền.',
         {}, (), frozenset(('nhom_viec', 'nhom', 'ten', 'so', 'dong', 'id', 'number', 'status', 'customer', 'overdue', 'due_at',
                            'appointment_at', 'qty')), 'my_work.collect', 'Mọi nhân viên đã gắn', _staff, _run_my_work),
    Tool('tra_ton', 'Tra tồn kho', 'READ', 'Tồn theo mã hoặc tên hàng (tối đa 6 mã): từng kho, đang giữ cho đơn, hàng đang về. Giá bán chưa VAT chỉ khi người hỏi là kinh doanh/kế toán/giám đốc.',
         dict(tu_khoa=_s('Mã TD hoặc tên hàng, không dấu cũng được', 100)), ('tu_khoa',),
         frozenset(('ket_qua', 'ma', 'ten', 'don_vi', 'kho', 'so_luong', 'da_giu_cho_don', 'con_ban_duoc', 'gia_ban_chua_vat',
                    'dang_ve', 'du_kien')), 'zalo_agent.tool_stock', 'Mọi nhân viên đã gắn (giá: sales/finance/director)', _staff, _run_stock),
    Tool('tim_khach', 'Tìm khách', 'READ', 'Tìm khách theo tên hoặc mã KTD (tối đa 5). Chỉ trả mã và tên, KHÔNG trả số điện thoại, địa chỉ.',
         dict(tu_khoa=_s('Tên hoặc mã KTD', 100)), ('tu_khoa',), frozenset(('ket_qua', 'ma', 'ten')),
         'zalo_agent.tool_customers', 'Mọi nhân viên đã gắn', _staff, _run_customers),
    Tool('lich_su_mua', 'Hàng khách hay mua', 'READ', '8 mã hàng khách mua gần nhất, lọc thêm theo từ khóa.',
         dict(ma_khach=_s('Mã KTD lấy từ tim_khach', 16), tu_khoa=_s('Lọc theo tên hàng, có thể trống', 100)), ('ma_khach',),
         frozenset(('khach', 'da_mua', 'ma', 'ten', 'lan_cuoi', 'so_don')), 'zalo_agent.tool_history', 'Mọi nhân viên đã gắn', _staff, _run_history),
    Tool('tra_gia_sua', 'Giá gói sửa theo model', 'READ', 'Giá gói sửa (đã gồm VAT) theo model máy in, giá tại cửa hàng / tận nơi; có mã khách thì áp giá hợp đồng.',
         dict(model=_s('Tên model máy, vd. HP M404dn', 160), tu_khoa=_s('Lọc tên gói, có thể trống', 100),
              ma_khach=_s('Mã KTD, có thể trống', 16)), ('model',),
         frozenset(('model', 'ket_qua', 'goi', 'gia_gom_vat', 'tai_cua_hang', 'tan_noi', 'chinh_hang_tai_cua_hang', 'chinh_hang_tan_noi', 'bao_hanh_thang',
                    'gia_hop_dong', 'model_gan_giong')), 'zalo_agent.tool_repair_prices', 'Người xem được Bảng giá (price_book.can_view)',
         _can_repair, _run_repair),
    Tool('bao_hanh', 'Bảo hành theo serial', 'READ', 'Máy theo serial: tên máy, khách, hạn bảo hành máy và lần sửa gần nhất.',
         dict(serial=_s('Số serial máy', 64)), ('serial',),
         frozenset(('serial', 'may', 'khach', 'bao_hanh_may_den', 'con_bao_hanh_may', 'lan_sua_gan_nhat', 'bao_hanh_sua_den',
                    'con_bao_hanh_sua', 'serial_gan_giong')), 'zalo_tra_cuu.tool_warranty', 'Mọi nhân viên đã gắn', _staff, _run_warranty),
    Tool('trang_thai', 'Trạng thái đơn/phiếu', 'READ', 'Trạng thái đơn bán (DB-…) hoặc phiếu dịch vụ (DV-…), hoặc 5 đơn + 5 phiếu gần nhất của mã khách. Thợ chỉ thấy phiếu của mình.',
         dict(so_hoac_ma_khach=_s('Số đơn, số phiếu hoặc mã KTD', 60)), ('so_hoac_ma_khach',),
         frozenset(('khach', 'ket_qua', 'ngay_tao', 'hen_giao', 'da_giao_luc', *TICKET_FIELDS)), 'zalo_tra_cuu.tool_status',
         'sales/warehouse/finance (đơn); dispatcher/reception/finance/warehouse (mọi phiếu); technician (phiếu của mình)',
         lambda u: (lambda r: r['orders'] or r['tickets_all'] or r['tickets_own'])(_rights(u)), _run_status),
    Tool('phieu_qua_hen', 'Phiếu quá hẹn', 'READ', 'Phiếu dịch vụ đang mở đã quá hạn, trễ nhất trước (tối đa 10). Thợ chỉ thấy phiếu của mình.',
         {}, (), frozenset(('tong_qua_hen', 'ket_qua', 'tre', *TICKET_FIELDS)), 'zalo_tra_cuu.tool_overdue',
         'dispatcher/reception/finance/warehouse; technician (phiếu của mình)',
         lambda u: (lambda r: r['tickets_all'] or r['tickets_own'])(_rights(u)), _run_overdue),
    Tool('viec_tho', 'Việc của thợ', 'READ', 'Phiếu hoàn thành hôm nay và phiếu đang mở của một thợ. Thợ chỉ hỏi được chính mình.',
         dict(ten_tho=_s('Tên thợ; thợ tự hỏi thì để trống', 80)), (),
         frozenset(('tho', 'hoan_thanh_hom_nay', 'phieu_hoan_thanh_hom_nay', 'dang_mo', 'phieu_dang_mo_theo_thu_tu', 'cac_tho',
                    *TICKET_FIELDS)), 'zalo_tra_cuu.tool_technician', 'dispatcher (mọi thợ); technician (chính mình)',
         lambda u: (lambda r: r['all_technicians'] or r['tickets_own'])(_rights(u)), _run_technician),
    Tool('no_khach', 'Công nợ khách', 'READ', 'Công nợ hiện tại của một khách (gồm VAT): tổng, phần đang ở nhân viên, từng chứng từ.',
         dict(ma_khach=_s('Mã KTD', 16)), ('ma_khach',),
         frozenset(('khach', 'con_no_gom_vat', 'trong_do_dang_o_nhan_vien', 'khach_chua_tra', 'so_chung_tu', 'hang_muc', 'so', 'loai',
                    'con_no', 'so_ngay')), 'zalo_tra_cuu.tool_debt', 'finance, director', lambda u: _rights(u)['debt'], _run_debt),
    Tool('doanh_thu', 'Doanh thu', 'READ', 'Doanh thu chưa VAT và tiền đã thu trong kỳ. Kinh doanh chỉ thấy doanh số đơn của mình.',
         dict(ky=_s('Kỳ', 16, PERIODS)), ('ky',),
         frozenset(('ky', 'tu', 'den', 'doanh_so_cua_toi_chua_vat', 'so_don', 'doanh_thu_ban_hang_chua_vat', 'doanh_thu_dich_vu_chua_vat',
                    'tong_doanh_thu_chua_vat', 'so_don_giao', 'da_thu_da_xac_nhan', 'so_lan_thu', 'bao_thu_cho_xac_nhan_hien_tai',
                    'so_tien', 'so_lan')), 'zalo_tra_cuu.tool_revenue', 'finance, director (cả công ty); sales (của mình)',
         lambda u: (lambda r: r['revenue_all'] or r['revenue_own'])(_rights(u)), _run_revenue),
    Tool('doi_soat_yeu_cau', 'Đối soát yêu cầu', 'READ', 'Trạng thái xử lý của một yêu cầu trước (DONE/REJECTED/FAILED/UNKNOWN) theo mã yêu cầu, '
         'không trả lại nội dung kết quả. Chỉ thấy yêu cầu của chính nhân viên đó. Dùng khi mất ACK, thay cho gửi lại.',
         dict(ma_yeu_cau=_s('id phong bì / X-AWAI-Request-Id của yêu cầu cần đối soát', 64)), ('ma_yeu_cau',),
         frozenset(('ma_yeu_cau', 'tinh_trang', 'ma_loi', 'cong_cu_goc', 'so_dong', 'luc')), 'awai_requests (lịch sử yêu cầu)',
         'Mọi nhân viên đã gắn (chỉ yêu cầu của mình)', _staff, _run_reconcile,
         verify='Trạng thái lấy từ bảng lịch sử yêu cầu có ràng buộc duy nhất theo mã; không tạo lại kết quả.'),
)

# WRITE: chỉ đăng ký để AWAI biết sẽ có gì. Không có hàm chạy (run=None) nên bật cờ cũng không ghi được; R2 phải code + duyệt riêng.
_WRITE = (
    Tool('tao_don_nhap', 'Tạo đơn bán nháp', 'WRITE', 'Đơn bán NHÁP (chưa chốt, không giữ hàng) để kinh doanh kiểm giá rồi chốt trên app.',
         dict(ma_khach=_s('Mã KTD', 16)), ('ma_khach',), frozenset(('so', 'trang_thai')), 'zalo_agent.tool_draft (chưa nối)',
         'sales', lambda u: False, None, enabled=False,
         approval='Nhân viên xem trước trên AWAI + bấm xác nhận; kinh doanh chốt trên app.',
         verify='Đọc lại đơn theo số bằng trang_thai sau khi tạo.'),
    Tool('tao_phieu_nhap', 'Tạo phiếu dịch vụ nháp', 'WRITE', 'Phiếu dịch vụ NHÁP chờ điều phối duyệt, không giao thợ.',
         dict(ma_khach=_s('Mã KTD', 16)), ('ma_khach',), frozenset(('so', 'trang_thai')), 'zalo_phieu_nhap (chưa nối)',
         'dispatcher, reception', lambda u: False, None, enabled=False,
         approval='Nhân viên xác nhận trên AWAI; điều phối duyệt trên app.', verify='Đọc lại phiếu theo số bằng trang_thai.'),
)

# R3: catalog mã lỗi. phase: pre_auth (chưa xác thực, không trả result), post_auth (result ký có body.error),
# stop (Thành Đức ngắt: dừng, không trả gì). action: hành động bên gọi phải làm; KHÔNG retry mù.
ERRORS = {
    'AWAI_DISABLED': (503, 'stop', 'STOP', 'Công tắc AWAI trên máy chủ đang tắt'),
    'AI_PAUSED': (423, 'stop', 'STOP', 'Thành Đức tạm dừng AWAI'),
    'AWAI_NO_KEY': (401, 'stop', 'STOP', 'Chưa có khóa AWAI hoặc đã thu hồi'),
    'AWAI_KEY_EXPIRED': (401, 'stop', 'STOP', 'Khóa AWAI quá hạn 90 ngày'),
    'AWAI_NO_KEYS': (503, 'stop', 'STOP', 'Chưa cấu hình 2 khóa ký phong bì'),
    'AI_LOCAL_ONLY': (403, 'pre_auth', 'FIX_REQUEST', 'Gọi cổng R1 từ ngoài máy chủ'),
    'UNAUTHENTICATED': (401, 'pre_auth', 'FIX_REQUEST', 'Thiếu/sai khóa R1'),
    'AI_SCOPE': (403, 'pre_auth', 'FIX_REQUEST', 'Khóa không thuộc phạm vi AWAI'),
    'AWAI_REQUEST_ID': (400, 'pre_auth', 'FIX_REQUEST', 'Thiếu/sai mã yêu cầu R1'),
    'AWAI_TIMESTAMP': (401, 'pre_auth', 'FIX_REQUEST', 'Giờ R1 lệch quá giới hạn'),
    'AWAI_SIGNATURE': (401, 'pre_auth', 'FIX_REQUEST', 'Chữ ký phong bì sai'),
    'AWAI_ENVELOPE': (400, 'pre_auth', 'FIX_REQUEST', 'Phong bì sai dạng'),
    'AWAI_TENANT': (403, 'pre_auth', 'FIX_REQUEST', 'Sai tenant'),
    'AWAI_EXPIRED': (401, 'pre_auth', 'FIX_REQUEST', 'Phong bì hết hạn hoặc iat/exp sai'),
    'AWAI_TOO_LARGE': (413, 'pre_auth', 'FIX_REQUEST', 'Phong bì quá 64 KiB'),
    'AWAI_USER': (401, 'post_auth', 'NEW_GRANT', 'Subject/mã nhân viên không có, bị thu hồi, hoặc tài khoản khóa'),
    'AWAI_USER_EXPIRED': (401, 'post_auth', 'NEW_GRANT', 'Mã gắn nhân viên hết hạn'),
    'AWAI_RATE_LIMIT': (429, 'post_auth', 'RETRY_AFTER', 'Quá giới hạn tần suất; chờ details.retry_after giây rồi gửi task mới'),
    'AWAI_TOOL_UNKNOWN': (404, 'post_auth', 'FIX_REQUEST', 'Công cụ ngoài danh sách'),
    'AWAI_TOOL_LOCKED': (403, 'post_auth', 'FIX_REQUEST', 'Công cụ ghi đang khóa'),
    'FORBIDDEN': (403, 'post_auth', 'FIX_REQUEST', 'Nhân viên không có quyền dùng công cụ'),
    'AWAI_BAD_ARGS': (422, 'post_auth', 'FIX_REQUEST', 'Tham số sai schema'),
    'AWAI_REPLAY': (409, 'post_auth', 'RECONCILE_ONLY', 'Mã yêu cầu đã dùng; hỏi doi_soat_yeu_cau, không chạy lại'),
    'AWAI_OUTPUT_SCHEMA': (500, 'post_auth', 'RECONCILE_ONLY', 'Kết quả lệch schema, đã chặn; báo Thành Đức'),
    'AWAI_TOOL_ERROR': (500, 'post_auth', 'RECONCILE_ONLY', 'Công cụ lỗi khi đọc; đã ghi nhật ký'),
    'AWAI_MISMATCH': (409, 'post_auth', 'RECONCILE_ONLY', 'Kết quả không khớp task (phía nhận kiểm)'),
}


def error_catalog() -> list[dict]:
    return [dict(code=c, http=h, phase=p, action=a, meaning=m) for c, (h, p, a, m) in ERRORS.items()]


TOOLS: dict[str, Tool] = {t.name: t for t in (*_READ, *_WRITE)}
assert all(t.mode in ('READ', 'WRITE') for t in TOOLS.values()), 'Không có công cụ DELETE'
assert all(not t.enabled and t.run is None for t in TOOLS.values() if t.mode == 'WRITE'), 'WRITE phải khóa ở R1'


def tools_for(user: User | None) -> list[Tool]:
    return [t for t in TOOLS.values() if t.enabled and (user is None or t.allow(user))]


def scrub(text: str, limit: int = STR_MAX) -> str:
    """Chuỗi ra ngoài: che SĐT/email rồi cắt (chữ tự do 120, còn lại 200 ký tự)."""
    text = _EMAIL.sub('[đã ẩn email]', _PHONE.sub('[đã ẩn SĐT]', text))
    return text[:limit]


def _filter(value, allow, key=''):
    if isinstance(value, dict):
        return {k: _filter(v, allow, k) for k, v in value.items() if k in allow}
    if isinstance(value, (list, tuple)):
        return [_filter(v, allow, key) for v in value]
    if isinstance(value, str):
        return scrub(value, FREE_MAX if key in UNTRUSTED else STR_MAX)
    return value


def _keys(value) -> set:
    if isinstance(value, dict):
        return set(value) | set().union(*(_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys(v) for v in value)) if value else set()
    return set()


# Cặp (tổng, danh sách đã cắt): tổng lớn hơn số dòng trả về thì kết quả là THIẾU (partial).
_TOTALS = (('tong_qua_hen', 'ket_qua'), ('dang_mo', 'phieu_dang_mo_theo_thu_tu'), ('so_chung_tu', 'hang_muc'))
_LISTS = ('ket_qua', 'da_mua', 'nhom_viec')


def result_status(data: dict) -> str:
    """R3: kết quả tự nói trạng thái. not_found: công cụ báo không có/không xem được (trường loi ở tầng ngoài);
    empty: tìm hợp lệ nhưng 0 dòng; partial: có dòng nhưng ít hơn tổng; ok: đủ. Lỗi thì không có response mà có error."""
    if 'loi' in data:
        return 'not_found'
    for total, rows in _TOTALS:
        if isinstance(data.get(total), int) and isinstance(data.get(rows), list) and data[total] > len(data[rows]):
            return 'partial'
    present = [data[k] for k in _LISTS if isinstance(data.get(k), list)]
    if present and not any(present):
        return 'empty'
    return 'ok'


def _count(value) -> int:
    if isinstance(value, dict):
        lists = [v for v in value.values() if isinstance(v, list)]
        return sum(len(v) for v in lists) if lists else 1
    return len(value) if isinstance(value, list) else 1


def check_args(tool: Tool, args) -> dict:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise BusinessError('AWAI_BAD_ARGS', 'Tham số phải là một object JSON.', status=422)
    extra = set(args) - set(tool.params)
    if extra:
        raise BusinessError('AWAI_BAD_ARGS', 'Tham số không có trong schema: ' + ', '.join(sorted(extra)[:5]), status=422)
    out = {}
    for name, spec in tool.params.items():
        value = args.get(name)
        if value is None or value == '':
            if name in tool.required:
                raise BusinessError('AWAI_BAD_ARGS', f'Thiếu tham số {name}.', status=422)
            out[name] = ''
            continue
        if not isinstance(value, str):
            raise BusinessError('AWAI_BAD_ARGS', f'{name} phải là chuỗi.', status=422)
        if len(value) > spec['maxLength'] or '\x00' in value:
            raise BusinessError('AWAI_BAD_ARGS', f'{name} quá dài (tối đa {spec["maxLength"]} ký tự).', status=422)
        if 'enum' in spec and value not in spec['enum']:
            raise BusinessError('AWAI_BAD_ARGS', f'{name} chỉ nhận: ' + ', '.join(spec['enum']), status=422)
        out[name] = value.strip()
    return out


# ---------- Xác thực ----------

def ensure_enabled():
    if not get_settings().awai_enabled:
        raise BusinessError('AWAI_DISABLED', 'Cổng AWAI đang tắt trên máy chủ Thành Đức.', status=503)


def key_expires_at(key: AiKey) -> datetime:
    return key.created_at + timedelta(days=get_settings().awai_key_days)


def authenticate_key(session: Session, raw: str, headers) -> AiKey:
    ensure_enabled()
    key = ai_agent.authenticate(session, raw, headers, SCOPE)
    if key.agent != AGENT:
        raise BusinessError('AI_SCOPE', 'Khóa này không được dùng cho AWAI.', status=403)
    if key_expires_at(key) <= _now():
        raise BusinessError('AWAI_KEY_EXPIRED', 'Khóa AWAI đã hết hạn. Giám đốc tạo khóa mới ở Đội AI › Trợ lý AI.', status=401)
    return key


def check_request_headers(headers) -> tuple[str, datetime]:
    rid = (headers.get('x-awai-request-id') or '').strip()
    if not REQUEST_ID.match(rid):
        raise BusinessError('AWAI_REQUEST_ID', 'Thiếu X-AWAI-Request-Id (16–64 ký tự chữ, số, . _ : -), mỗi yêu cầu một mã mới.', status=400)
    raw = (headers.get('x-awai-timestamp') or '').strip()
    try:
        at = datetime.fromtimestamp(int(raw), tz=ai_agent.TZ)
    except (ValueError, OverflowError, OSError):
        raise BusinessError('AWAI_TIMESTAMP', 'Thiếu X-AWAI-Timestamp (giây Unix).', status=400)
    if abs((_now() - at).total_seconds()) > get_settings().awai_clock_skew_seconds:
        raise BusinessError('AWAI_TIMESTAMP', 'X-AWAI-Timestamp lệch quá xa giờ máy chủ; yêu cầu cũ bị từ chối.', status=401)
    return rid, at


def resolve_user(session: Session, raw: str | None) -> tuple[AwaiUserLink, User]:
    raw = (raw or '').strip()
    if not raw.startswith(USER_PREFIX):
        raise BusinessError('AWAI_USER', 'Thiếu mã gắn nhân viên (X-AWAI-User).', status=401)
    link = session.scalar(select(AwaiUserLink).where(AwaiUserLink.token_hash == _hash(raw), AwaiUserLink.revoked_at.is_(None)))
    if link is None or not hmac.compare_digest(link.token_hash, _hash(raw)):
        raise BusinessError('AWAI_USER', 'Mã gắn nhân viên không đúng hoặc đã bị thu hồi.', status=401)
    if link.expires_at <= _now():
        raise BusinessError('AWAI_USER_EXPIRED', 'Mã gắn nhân viên đã hết hạn.', status=401)
    user = session.get(User, link.user_id)
    if user is None or not _staff(user):
        raise BusinessError('AWAI_USER', 'Tài khoản nhân viên đã khóa.', status=401)
    return link, user


def resolve_subject(session: Session, subject: str) -> tuple[AwaiUserLink, User]:
    """R2: phong bì chỉ mang subject ẩn danh; ánh xạ về nhân viên thật, kiểm hạn, thu hồi, tài khoản ở mỗi lần gọi."""
    link = session.scalar(select(AwaiUserLink).where(AwaiUserLink.subject == str(subject or ''), AwaiUserLink.revoked_at.is_(None)))
    if link is None:
        raise BusinessError('AWAI_USER', 'Subject không có hoặc đã bị thu hồi.', status=401)
    if link.expires_at <= _now():
        raise BusinessError('AWAI_USER_EXPIRED', 'Mã gắn nhân viên đã hết hạn.', status=401)
    user = session.get(User, link.user_id)
    if user is None or not _staff(user):
        raise BusinessError('AWAI_USER', 'Tài khoản nhân viên đã khóa.', status=401)
    return link, user


def _rate(session: Session, column, value, limit: int, since: datetime, what: str):
    n = session.scalar(select(func.count()).select_from(AwaiRequest).where(column == value, AwaiRequest.created_at >= since)) or 0
    if n >= limit:
        raise BusinessError('AWAI_RATE_LIMIT', f'Quá {limit} yêu cầu/phút cho {what}. Thử lại sau ít giây.', status=429,
                            details=dict(retry_after=60))


# ---------- Chạy công cụ ----------

def _log(session: Session, row: AwaiRequest, user: User | None, args: dict):
    who = user.full_name if user else 'chưa rõ nhân viên'
    title = f'AWAI · {who} · {row.tool} · {STATUS_LABELS.get(row.status, row.status)}' + (f' ({row.error_code})' if row.error_code else '')
    audit.record(session, user, 'ai.awai_tool', 'awai_request', str(row.id), None,
                 dict(title=title, request_id=row.request_id, tool=row.tool, status=row.status, error_code=row.error_code,
                      rows=row.rows, args={k: str(v)[:60] for k, v in (args or {}).items()}))


def call(session: Session, key: AiKey, headers, name: str, args) -> dict:
    """Đường R1: gọi trong máy chủ bằng header (mã tdu_ của nhân viên)."""
    rid, _ = check_request_headers(headers)
    return run_tool(session, key, rid, name, args, lambda: resolve_user(session, headers.get('x-awai-user')))


def run_tool(session: Session, key: AiKey, rid: str, name: str, args, resolve, anonymous: bool = False) -> dict:
    """Lõi chung R1 (header) và R2 (phong bì ký HMAC). resolve() trả (mã gắn, nhân viên) hoặc báo lỗi."""
    row = AwaiRequest(request_id=rid, key_id=key.id, tool=str(name or '')[:40], status='NHAN')
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise BusinessError('AWAI_REPLAY', 'Mã yêu cầu này đã dùng rồi; không chạy lại.', status=409)
    user = None
    try:
        now = _now()
        since = now - timedelta(seconds=60)
        _rate(session, AwaiRequest.key_id, key.id, get_settings().awai_rate_key_per_min + 1, since, 'khóa AWAI')
        link, user = resolve()
        row.user_id = user.id
        _rate(session, AwaiRequest.user_id, user.id, get_settings().awai_rate_user_per_min + 1, since, 'nhân viên này')
        tool = TOOLS.get(name)
        if tool is None:
            raise BusinessError('AWAI_TOOL_UNKNOWN', 'Công cụ không có trong danh sách được phép.', status=404)
        if tool.mode != 'READ' or not tool.enabled or tool.run is None:
            raise BusinessError('AWAI_TOOL_LOCKED', 'Công cụ ghi đang khóa ở bản R1.', status=403)
        if not tool.allow(user):
            raise BusinessError('FORBIDDEN', 'Nhân viên này không có quyền dùng công cụ này trên app.', status=403)
        clean = check_args(tool, args)
        with session.no_autoflush:
            data = _filter(tool.run(session, user, clean), tool.fields | ALWAYS)
        problem = conform(data, tool.output_schema())
        if problem:  # trả về lệch schema: chặn luôn, không gửi đi
            raise BusinessError('AWAI_OUTPUT_SCHEMA', 'Kết quả không khớp schema đã công bố; đã chặn, không gửi.', status=500,
                                details=dict(path=problem))
        if link.last_used_at is None or now - link.last_used_at > timedelta(minutes=1):
            session.execute(update(AwaiUserLink).where(AwaiUserLink.id == link.id).values(last_used_at=now))
        row.status, row.rows = 'DA_TRA', _count(data)
        _log(session, row, user, clean)
        session.commit()
        # R3: phong bì gửi AWAI (anonymous) không kèm mã số, tên, vai trò người hỏi; chỉ subject ẩn danh ở phong bì.
        who = {} if anonymous else dict(id=user.id, name=user.full_name, roles=list(user.roles))
        return dict(request_id=rid, tool=tool.name, mode=tool.mode, status=result_status(data),
                    untrusted_fields=sorted(_keys(data) & set(UNTRUSTED)), as_of=now.isoformat(), version=VERSION,
                    user=who, data=data, verify=dict(method='read', as_of=now.isoformat()))
    except BusinessError as exc:
        row.status, row.error_code = 'TU_CHOI', exc.code[:32]
        _log(session, row, user, args if isinstance(args, dict) else {})
        session.commit()
        raise
    except Exception:
        session.rollback()
        failed = AwaiRequest(request_id=rid, key_id=key.id, user_id=user.id if user else None, tool=str(name or '')[:40],
                             status='LOI', error_code='INTERNAL')
        session.add(failed)
        session.flush()
        _log(session, failed, None, {})
        session.commit()
        raise BusinessError('AWAI_TOOL_ERROR', 'Công cụ gặp lỗi khi đọc dữ liệu; đã ghi nhật ký.', status=500)


def health(session: Session, key: AiKey) -> dict:
    session.execute(select(1))
    return dict(status='ok', version=VERSION, server_time=_now().isoformat(), key_prefix=key.prefix,
                key_expires_at=key_expires_at(key).isoformat(),
                tools_read=sum(1 for t in TOOLS.values() if t.mode == 'READ' and t.enabled),
                tools_write_locked=sum(1 for t in TOOLS.values() if t.mode == 'WRITE'))


# ---------- Quản trị (giám đốc) ----------

def create_link(session: Session, director: User, user_id: int) -> str:
    """Mã gắn một nhân viên với AWAI (mã cũ của người đó bị thu hồi). Trả chuỗi đầy đủ, chỉ hiện một lần."""
    ai_agent._director(director)
    user = session.get(User, int(user_id))
    if user is None or not _staff(user):
        raise BusinessError('VALIDATION', 'Chọn một nhân viên đang làm việc.', status=422)
    now = _now()
    old = session.scalar(select(AwaiUserLink).where(AwaiUserLink.user_id == user.id, AwaiUserLink.revoked_at.is_(None)).with_for_update())
    if old is not None:
        old.revoked_at, old.revoked_by = now, director.id
        session.flush()
    raw = USER_PREFIX + secrets.token_urlsafe(32)
    link = AwaiUserLink(user_id=user.id, prefix=raw[:len(USER_PREFIX) + 4], token_hash=_hash(raw), subject='tds-' + secrets.token_hex(16),
                        expires_at=now + timedelta(days=get_settings().awai_link_days), created_by=director.id)
    session.add(link)
    session.flush()
    audit.record(session, director, 'ai.awai_link_create', 'awai_user_link', str(link.id), None,
                 dict(title=f'Gắn {user.full_name} với AWAI (mã {link.prefix}…)', user_id=user.id, prefix=link.prefix,
                      expires_at=link.expires_at.isoformat()))
    session.commit()
    return raw


def revoke_link(session: Session, director: User, link_id: int):
    ai_agent._director(director)
    link = session.get(AwaiUserLink, int(link_id), with_for_update=True)
    if link is None or link.revoked_at is not None:
        raise BusinessError('NOT_FOUND', 'Mã gắn này không còn hiệu lực.', status=404)
    link.revoked_at, link.revoked_by = _now(), director.id
    user = session.get(User, link.user_id)
    audit.record(session, director, 'ai.awai_link_revoke', 'awai_user_link', str(link.id), dict(prefix=link.prefix),
                 dict(title=f'Thu hồi mã AWAI của {user.full_name if user else link.user_id}'))
    session.commit()


def overview(session: Session) -> dict:
    names = {u.id: u.full_name for u in session.scalars(select(User))}
    links = list(session.scalars(select(AwaiUserLink).where(AwaiUserLink.revoked_at.is_(None)).order_by(AwaiUserLink.id)))
    linked = {l.user_id for l in links}
    staff = [u for u in session.scalars(select(User).where(User.active.is_(True)).order_by(User.full_name)) if _staff(u)]
    recent = list(session.scalars(select(AwaiRequest).order_by(AwaiRequest.id.desc()).limit(50)))
    day = ai_agent._day_start()
    today = dict(session.execute(select(AwaiRequest.status, func.count()).where(AwaiRequest.created_at >= day)
                                 .group_by(AwaiRequest.status)).all())
    return dict(enabled=get_settings().awai_enabled, key=ai_agent.active_key(session, AGENT), links=links, names=names,
                unlinked=[u for u in staff if u.id not in linked], recent=recent, today=today, tools=list(TOOLS.values()),
                status_labels=STATUS_LABELS, now=_now(), key_days=get_settings().awai_key_days)
