"""Nhắn Zalo giám đốc khi ONE có kế hoạch chờ duyệt (TUẤN 29/12/2026: "ONE đưa ra kế hoạch, tôi xem và nhấn duyệt sau đó mới
triển khai cho 2 app"). Kế hoạch không ai duyệt thì hết hạn và không giao việc nào, nên phải có lời nhắc.

Mỗi 10 phút app hỏi ONE (GET /ext/v1/plan-alert, cùng khóa TD_ONE_OUTBOX_KEY, quyền "Đọc bản tin sáng"). ONE trả từng lời nhắc kèm
mã `key`; ONE quyết khi nào nhắc (kế hoạch mới, ngày cuối), app chỉ bảo đảm mỗi mã nhắn một lần cho mỗi người (mốc ở
dispatch_zalo_sent). Chỉ nhắn 7:00–21:00. App không duyệt thay: nút duyệt chỉ có bên ONE.
ONE bản cũ chưa có cổng này (404), hoặc ONE tắt: thôi, one_bao_hong lo phần báo hỏng. Tắt: TD_ONE_KE_HOACH=false.
"""
import logging
import re
from datetime import datetime, time, timedelta, timezone

from . import one_outbox
from .config import get_settings
from .models import DispatchZaloSent

log = logging.getLogger(__name__)
EVERY = timedelta(minutes=10)
FROM, UNTIL = time(7, 0), time(21, 0)
KEY = re.compile(r'^[a-z0-9][a-z0-9:-]{0,79}$')
MAX_PLANS, MAX_LINE = 5, 300
_state = dict(next_at=None)


def enabled() -> bool:
    cfg = get_settings()
    return one_outbox.configured() and bool(cfg.one_ke_hoach and cfg.zalo_bot_token.strip())


def fetch() -> dict[str, str]:
    """{mã nhắc: câu}. Rỗng khi không có kế hoạch chờ, ONE bản cũ hoặc ONE không trả lời."""
    try:
        data = one_outbox._request('GET', '/ext/v1/plan-alert')
    except one_outbox.OneError as exc:
        if exc.status != 404:
            log.warning('one ke hoach: %s', exc)
        return {}
    items = data.get('plans') if isinstance(data, dict) else None
    if not isinstance(items, list):
        log.warning('one ke hoach: ONE trả dữ liệu sai dạng')
        return {}
    out = {}
    for item in items[:MAX_PLANS]:
        key, line = (item.get('key'), item.get('text')) if isinstance(item, dict) else (None, None)
        if isinstance(key, str) and KEY.fullmatch(key) and isinstance(line, str) and line.strip():
            out[key] = ' '.join(line.split())[:MAX_LINE]
    return out


def render(lines: list[str]) -> str:
    return '\n'.join(['📋 ONE có kế hoạch chờ anh duyệt', '', *[f'· {line}' for line in lines], '',
                      'Xem và duyệt ở ONE › Kế hoạch chờ duyệt. Chưa duyệt thì ONE không giao việc nào, app vẫn tự chạy như thường.'])


def run_once(session, now=None, sender=None) -> int:
    """Gọi mỗi phút từ vòng nền; tự giãn 10 phút. Trả số tin đã gửi."""
    from . import zalo_bot
    from .morning_report import TZ, recipients
    if not enabled():
        return 0
    now = now or datetime.now(timezone.utc)
    if not FROM <= now.astimezone(TZ).time() < UNTIL or (_state['next_at'] and now < _state['next_at']):
        return 0
    _state['next_at'] = now + EVERY - timedelta(seconds=5)
    plans = fetch()
    if not plans:
        return 0
    send, count = sender or zalo_bot.send_text, 0
    for user, chat in recipients(session):
        new = [key for key in plans if session.get(DispatchZaloSent, (f'one-ke-hoach:{key}', user.id)) is None]
        if not new:
            continue
        # Ghi mốc trước rồi mới gửi: gửi lỗi cũng không gửi lại, lỗi hiện ở Tin nhắn Zalo.
        rows = [DispatchZaloSent(mark=f'one-ke-hoach:{key}', user_id=user.id) for key in new]
        session.add_all(rows)
        session.commit()
        msg = send(session, chat, render([plans[key] for key in new])[:zalo_bot.MAX_TEXT], None, 'one_ke_hoach')
        for row in rows:
            row.message_id = getattr(msg, 'id', None)
        session.commit()
        count += 1
    return count
