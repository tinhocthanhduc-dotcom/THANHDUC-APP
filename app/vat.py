"""Thuế VAT mặc định của cả app (TUẤN 23/12/2026): một ô trong Thiết lập tài chính, chỉ giám đốc đổi.

Chỉ áp cho chứng từ MỚI (giá bảng giá gồm VAT, dòng mới của báo giá, đơn bán, phiếu dịch vụ, đơn mua, Hỏi giá...).
Chứng từ đã lưu giữ thuế suất của chính nó (dòng phiếu lưu vat_rate + vat_amount, báo giá gửi khách lưu bản chụp).
Giá trong bảng giá lưu CHƯA VAT nên đổi thuế suất thì giá gồm VAT đổi theo, lãi không đổi (TUẤN chọn 23/12/2026).

Lưu ở pl_settings key VAT_MAC_DINH (không cần migration). Chưa có dòng = config.DEFAULT_VAT_RATE (8).
Nhiều chỗ tính giá không có session (price_book.with_vat, giá trị mặc định của schema) nên đọc qua bộ nhớ đệm ngắn;
lưu xong xóa đệm ở tiến trình này, tiến trình khác nhận số mới sau tối đa CACHE_SECONDS giây.
"""
import time
from datetime import UTC, datetime

from .config import DEFAULT_VAT_RATE
from .errors import BusinessError

KEY = 'VAT_MAC_DINH'
RATES = (0, 5, 8, 10)
CACHE_SECONDS = 15
TERM_NOTE = 'Thuế GTGT áp dụng theo quy định tại thời điểm xuất hóa đơn.'

_cache: tuple[float, int] | None = None


def clear() -> None:
    global _cache
    _cache = None


def _read(session) -> int:
    from .models import PlSetting
    with session.no_autoflush:
        row = session.get(PlSetting, KEY)
    return int(row.amount) if row is not None and int(row.amount) in RATES else DEFAULT_VAT_RATE


def current(session=None) -> int:
    """Thuế suất mặc định đang dùng cho chứng từ mới."""
    global _cache
    if session is not None:
        return _read(session)
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < CACHE_SECONDS:
        return _cache[1]
    try:
        from .db import engine
        from sqlalchemy.orm import Session
        with Session(engine()) as s:
            rate = _read(s)
    except Exception:  # database chưa sẵn sàng (lúc khởi động, script): dùng số mặc định, không đệm
        return _cache[1] if _cache is not None else DEFAULT_VAT_RATE
    _cache = (now, rate)
    return rate


def row(session):
    from .models import PlSetting
    return session.get(PlSetting, KEY)


def save(session, user, rate, version=None) -> int:
    """Giám đốc đổi thuế VAT mặc định. Ghi nhật ký; chứng từ đã lưu không đổi."""
    from . import audit
    from .finance_catalogs import check_version, transaction
    from .models import PlSetting
    if 'director' not in (user.roles or []):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được đổi thuế VAT mặc định.', status=403)
    try:
        rate = int(str(rate).strip().rstrip('%'))
    except (TypeError, ValueError):
        rate = -1
    if rate not in RATES:
        raise BusinessError('BAD_VAT', 'Chọn thuế VAT 0%, 5%, 8% hoặc 10%.')
    with transaction(session):
        r = session.get(PlSetting, KEY, with_for_update=True)
        if r is None:
            r = PlSetting(key=KEY, amount=rate, updated_by=user.id, updated_at=datetime.now(UTC))
            session.add(r)
            before = dict(amount=DEFAULT_VAT_RATE)
        else:
            check_version(r, version)
            before = dict(amount=r.amount)
            r.amount, r.updated_by, r.updated_at = rate, user.id, datetime.now(UTC)
            r.version += 1
        audit.record(session, user, 'vat.default', 'pl_setting', KEY, before, dict(amount=rate))
    clear()
    return rate


def snapshot_rate(snap) -> int | None:
    """Thuế suất ghi trong bản chụp báo giá (dict có key vat_rate). Bản chụp trước 23/12/2026 không có key = 8.
    Có key mà None = nhiều thuế suất. Nhận cả danh sách bản chụp (báo giá gộp): cùng một số thì trả số đó."""
    if isinstance(snap, (list, tuple)):
        rates = {snapshot_rate(x) for x in snap}
        return rates.pop() if len(rates) == 1 else None
    if not isinstance(snap, dict):
        return 8
    if 'vat_rate' not in snap:
        return 8
    value = snap.get('vat_rate')
    return int(value) if value is not None else None


def text_label(snap) -> str:
    """Chữ thuế trong tin gửi khách, theo bản chụp báo giá: "VAT 8%"; bản chụp có nhiều thuế suất thì chỉ "VAT"."""
    rate = snapshot_rate(snap)
    return 'VAT' if rate is None else f'VAT {rate}%'
