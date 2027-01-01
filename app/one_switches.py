"""Báo Office AI ONE các tin app đã gửi khách (POST /ext/v1/sent-log): đã gửi / lỗi / bị chặn kèm mã lý do.

TUẤN 29/12/2026: "2 app chạy độc lập tất cả chức năng". App KHÔNG hỏi công tắc "Tin gửi đi" của ONE nữa; bật/tắt từng loại tin
nằm ở app (Zalo OA › Tin tự gửi). ONE chỉ nhận số để phân tích.

- Có hiệu lực khi đã nối ONE (one_outbox.configured). Không gửi nội dung tin, chỉ mã khách.
- Báo là việc phụ: lỗi thì ghi log rồi thôi, không làm hỏng việc gửi.
"""
import logging
import re
from datetime import datetime, timezone

from . import one_outbox

log = logging.getLogger(__name__)
REF = re.compile(r'[^A-Za-z0-9_.:-]')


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
    if not items or not one_outbox.configured():
        return False
    try:
        for start in range(0, len(items), 200):
            one_outbox._request('POST', '/ext/v1/sent-log', {'items': items[start:start + 200]}, timeout=10)
    except Exception as exc:  # noqa: BLE001 - báo ONE là việc phụ, không làm hỏng việc gửi
        log.warning('ONE báo tin đã gửi: %s', type(exc).__name__ if not isinstance(exc, one_outbox.OneError) else exc)
        return False
    return True
