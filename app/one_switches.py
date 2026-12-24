"""Công tắc "Tin gửi đi" của Office AI ONE (TUẤN 15/12/2026 duyệt trang: "ONE quyết, app chỉ gửi").

Anh bật/tắt từng loại tin ở ONE (Khách hàng › Tin gửi đi). Trước mỗi lượt gửi, app hỏi ONE loại tin đó có được gửi
không (GET /ext/v1/send-switches, cùng khóa TD_ONE_OUTBOX_KEY, cần quyền "Đọc công tắc Tin gửi đi và báo tin đã gửi"),
gửi xong báo lại (POST /ext/v1/sent-log): đã gửi / lỗi / bị chặn kèm mã lý do. Không gửi nội dung tin, chỉ mã khách.

- Chỉ có hiệu lực khi ONE quyết (TD_ONE_QUYET_NHAC + TD_ONE_URL + khóa, one_outbox.one_decides). Chưa nối ONE thì app
  gửi như cũ.
- Hỏi ONE không được (mạng, khóa thiếu quyền): tin cho KHÁCH không gửi (an toàn hơn gửi sai); tin nội bộ cho giám đốc
  (bản tin sáng) và tin giao dịch (xác nhận đơn, TRANSACTIONAL) vẫn gửi.
- Nhớ câu trả lời 60 giây để một đợt nhiều tin chỉ hỏi một lần.
- Báo tin đã gửi là việc phụ: lỗi thì ghi log rồi thôi, không làm hỏng việc gửi.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from . import one_outbox

log = logging.getLogger(__name__)
CACHE = timedelta(seconds=60)
INTERNAL = ('morning_brief', 'morning_brief_backup')
# Tin giao dịch khách đang chờ (TUẤN 24/12/2026 duyệt): không hỏi được ONE thì vẫn gửi; chỉ giữ khi anh chủ động tắt ở ONE.
TRANSACTIONAL = ('zns_order_confirm',)
KIND = re.compile(r'^[a-z][a-z_]{0,39}$')
REF = re.compile(r'[^A-Za-z0-9_.:-]')
_cache = dict(at=None, value=None, error='')


def active() -> bool:
    return one_outbox.one_decides()


def _fetch(now) -> dict | None:
    if _cache['at'] and now - _cache['at'] < CACHE:
        return _cache['value']
    try:
        data = one_outbox._request('GET', '/ext/v1/send-switches', timeout=8)
        raw = data.get('switches') if isinstance(data, dict) else None
        value = {k: v for k, v in raw.items() if isinstance(k, str) and KIND.match(k) and isinstance(v, bool)} \
            if isinstance(raw, dict) else None
        error = ''
    except Exception as exc:  # noqa: BLE001 - hỏi ONE lỗi gì cũng coi như không hỏi được
        error = str(exc) if isinstance(exc, one_outbox.OneError) else type(exc).__name__
        log.warning('ONE công tắc tin: %s', error)
        value = None
    _cache['at'], _cache['value'], _cache['error'] = now, value, error[:120]
    return value


def allowed(kind: str, now: datetime | None = None) -> bool:
    """Loại tin này được gửi bây giờ không. Chưa nối ONE → True (như cũ)."""
    if not active():
        return True
    switches = _fetch(now or datetime.now(timezone.utc))
    if switches is None:
        return kind in INTERNAL or kind in TRANSACTIONAL  # không hỏi được ONE: chỉ tin nội bộ + tin giao dịch được gửi
    return switches.get(kind, False) is True  # loại ONE không biết: coi như tắt


def reason_off(kind: str) -> str:
    """Câu ngắn cho người dùng app khi loại tin không được gửi."""
    if _cache['value'] is None:
        why = f' ({_cache["error"]})' if _cache.get('error') else ''
        return f'Không hỏi được Office AI ONE công tắc Tin gửi đi{why}, tạm chưa gửi tin cho khách.'
    return 'Anh đang tạm dừng loại tin này ở Office AI ONE (Khách hàng › Tin gửi đi).'


def item(ref: str, kind: str, channel: str, status: str, *, at: datetime | None = None, customer_code: str | None = None,
         reason: str | None = None, recipients: int | None = None) -> dict:
    """Một dòng báo ONE. ref: mã riêng của app cho lần gửi này (cùng ref gửi lại ONE bỏ qua)."""
    out = dict(id=REF.sub('-', ref)[:80], kind=kind, channel=channel, status=status,
               at=(at or datetime.now(timezone.utc)).isoformat())
    if customer_code:
        out['customer_code'] = customer_code[:200]
    if reason:
        out['reason'] = reason
    if recipients is not None:
        out['recipients'] = recipients
    return out


def report(items: list[dict]) -> bool:
    """Báo ONE các tin đã gửi (tối đa 200 một lần). Lỗi thì ghi log, trả False."""
    if not active() or not items:
        return False
    try:
        for start in range(0, len(items), 200):
            one_outbox._request('POST', '/ext/v1/sent-log', {'items': items[start:start + 200]}, timeout=10)
    except Exception as exc:  # noqa: BLE001 - báo ONE là việc phụ, không làm hỏng việc gửi
        log.warning('ONE báo tin đã gửi: %s', type(exc).__name__ if not isinstance(exc, one_outbox.OneError) else exc)
        return False
    return True
