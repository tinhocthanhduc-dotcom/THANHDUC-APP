"""Chỉ tiêu doanh thu từng nhân viên bán hàng do Office AI ONE chia (TUẤN 20/12/2026 chọn "ONE chia, app QL nhận",
ADR-0009 của ONE, chỗ chồng 1).

ONE đặt mục tiêu phòng Bán hàng rồi chia đến từng người (theo năng lực và doanh số 3 tháng). Mỗi 30 phút app hỏi ONE
(GET /ext/v1/staff-targets?month=YYYY-MM, cùng khóa TD_ONE_OUTBOX_KEY, cần quyền "Đọc chỉ tiêu ONE chia cho từng nhân
viên bán hàng") cho tháng này và tháng sau, rồi ghi vào ô "Doanh thu chưa VAT" (kd_doanh_thu) của từng người trong
Mục tiêu KPI, đứng tên tài khoản hệ thống "Nhân viên AI".
- Ghép người theo mã người bán: ONE nhận mã nhân viên của app (id tài khoản người tạo đơn) qua /one/v1/orders và
  dùng chính mã đó làm seller_code. Mã không khớp nhân viên kinh doanh đang làm trong tháng thì bỏ qua (ghi log).
- Số ONE chỉ là đề xuất (TUẤN 29/12/2026): ô giám đốc đã nhập thì ONE không ghi đè; ô mang số ONE vẫn sửa được trong app
  (nhãn "ONE đề xuất", kpi.one_suggested), sửa rồi thì ONE thôi cập nhật ô đó. Hoa hồng, lương vẫn tính ở app từ số thực của app.
- Số giống số đang có thì không ghi lại (không tăng phiên bản, không ghi nhật ký).
- Tắt: công tắc ở trang Việc ONE giao (viec_one_giao), thiếu TD_ONE_URL / TD_ONE_OUTBOX_KEY, hoặc TD_ONE_CHI_TIEU=false.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from . import audit, kpi, one_outbox, viec_one_giao
from .config import get_settings
from .models import KpiTarget

log = logging.getLogger(__name__)
METRIC = 'kd_doanh_thu'
ONE_KPI = 'sales.revenue'
EVERY = timedelta(minutes=30)
REFUSED_WAIT = timedelta(hours=1)  # khóa chưa có quyền: thử lại sau 1 giờ
SELLER = re.compile(r'^[0-9]{1,18}$')
MAX_TARGET = 10**15
_state = dict(next_at=None)


def enabled() -> bool:
    return one_outbox.configured() and bool(get_settings().one_chi_tieu)


def _months(now):
    this = now.astimezone(kpi.TZ).date().replace(day=1)
    return [this, (this.replace(day=28) + timedelta(days=4)).replace(day=1)]


def fetch(month) -> list[dict]:
    data = one_outbox._request('GET', '/ext/v1/staff-targets?month=' + month.strftime('%Y-%m'))
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise one_outbox.OneError('ONE trả danh sách chỉ tiêu không đọc được')
    return items


def apply(session, month, items, now=None) -> int:
    """Ghi chỉ tiêu doanh thu ONE chia vào kpi_targets của `month`. Trả số ô đã đổi."""
    from .nhan_vien_ao import system_user  # nhan_vien_ao kéo nhiều module nghiệp vụ: import muộn
    now = now or datetime.now(timezone.utc)
    sales = {p['id'] for p in kpi.people(session, month) if 'sales' in p['roles']}
    wanted = {}
    for item in items:
        if not isinstance(item, dict) or item.get('kpi') != ONE_KPI:
            continue
        code, target = str(item.get('seller_code') or ''), item.get('target')
        if not SELLER.fullmatch(code) or isinstance(target, bool) or not isinstance(target, int) \
                or not 0 <= target < MAX_TARGET:
            log.warning('one chi tieu: bỏ một dòng sai dạng')
            continue
        if int(code) not in sales:
            log.info('one chi tieu: mã người bán không khớp nhân viên kinh doanh tháng %s', month.strftime('%m/%Y'))
            continue
        wanted[int(code)] = Decimal(target)
    if not wanted:
        return 0
    actor = system_user(session)
    rows = {r.user_id: r for r in session.scalars(select(KpiTarget).where(
        KpiTarget.month == month, KpiTarget.metric_key == METRIC, KpiTarget.user_id.in_(list(wanted))))}
    changed = 0
    for uid, value in sorted(wanted.items()):
        row = rows.get(uid)
        if row is None and value == 0:
            continue  # ONE rút người chưa từng có ô: không tạo ô 0
        if row is not None and (row.set_by != actor.id or row.target == value):
            continue  # ô người nhập: không ghi đè; ô ONE cùng số: không ghi lại
        before = {'target': str(row.target), 'version': row.version} if row else None
        if row is None:
            row = KpiTarget(month=month, user_id=uid, metric_key=METRIC)
            session.add(row)
        row.target, row.set_by, row.set_at = value, actor.id, now
        session.flush()
        audit.record(session, actor, 'kpi.target', 'kpi_target', str(row.id), before,
                     dict(month=month.isoformat(), user_id=uid, metric_key=METRIC, target=str(value),
                          version=row.version, source='ONE'))
        changed += 1
    session.commit()
    return changed


def run_once(session, now=None) -> int:
    """Gọi mỗi phút từ vòng nền; chạy mỗi 30 phút. Trả số ô đã đổi."""
    if not enabled():
        return 0
    now = now or datetime.now(timezone.utc)
    if _state['next_at'] and now < _state['next_at']:
        return 0
    _state['next_at'] = now + EVERY - timedelta(seconds=5)
    if not viec_one_giao.takes(viec_one_giao.config(session), 'targets'):
        session.commit()
        return 0
    changed = 0
    for month in _months(now):
        try:
            items = fetch(month)
        except one_outbox.OneError as exc:
            log.warning('one chi tieu: %s', exc)
            if exc.status in (401, 403):  # khóa chưa có quyền "Đọc chỉ tiêu ONE chia" (ONE › App kết nối › Đổi quyền)
                _state['next_at'] = now + REFUSED_WAIT
            return changed
        session.rollback()
        changed += apply(session, month, items, now)
    return changed
