"""Nhắn Zalo cho giám đốc ngay khi ONE hỏng (TUẤN 25/12/2026 chọn "Ổn định, giảm duyệt, đo tiền trước"; ONE-220).

22–24/12 nguồn dữ liệu của ONE bị từ chối khóa hai ngày mà không ai biết. Mỗi 10 phút app hỏi ONE có gì hỏng
(GET /ext/v1/health-alert, cùng khóa TD_ONE_OUTBOX_KEY, quyền "Đọc bản tin sáng") rồi nhắn giám đốc đã gắn Zalo.
- Chỉ nhắn điều thấy ở hai lần hỏi liền nhau; ONE không trả lời thì đợi ba lần (khoảng 20 phút, đủ cho một lần cập nhật).
- Mỗi loại hỏng nhắn nhiều nhất một lần một ngày cho mỗi người (mốc ở dispatch_zalo_sent). Chỉ nhắn 6:00–22:00.
- ONE bản cũ chưa có cổng này (404) thì thôi, không nhắn.
- Tắt: thiếu TD_ONE_URL / TD_ONE_OUTBOX_KEY, hoặc TD_ONE_BAO_HONG=false. Không gửi gì cho khách.
"""
import logging
import re
from datetime import datetime, time, timedelta, timezone

from . import one_outbox
from .config import get_settings
from .models import DispatchZaloSent

log = logging.getLogger(__name__)
EVERY = timedelta(minutes=10)
FROM, UNTIL = time(6, 0), time(22, 0)
KEY = re.compile(r'^[a-z][a-z_]{0,39}$')
MAX_PROBLEMS, MAX_LINE = 10, 300
DOWN, REFUSED = 'one_khong_tra_loi', 'one_tu_choi_khoa'
NEED = {DOWN: 3}  # số lần thấy liền nhau trước khi nhắn; loại khác là 2
TEXTS = {DOWN: 'ONE không trả lời app khoảng 20 phút nay: tin và Việc ONE giao đang đứng, app vẫn chạy bình thường. '
               'Kiểm tra máy chạy ONE',
         REFUSED: 'ONE từ chối khóa của app: app không lấy được tin ONE giao. '
                  'Xem lại khóa và quyền ở ONE › App kết nối'}
_state = dict(next_at=None, seen={})


def enabled() -> bool:
    cfg = get_settings()
    return one_outbox.configured() and bool(cfg.one_bao_hong and cfg.zalo_bot_token.strip())


def fetch() -> dict[str, str]:
    """{loại: câu} đang hỏng. Rỗng khi ONE ổn hoặc ONE chưa có cổng này."""
    try:
        data = one_outbox._request('GET', '/ext/v1/health-alert')
    except one_outbox.OneError as exc:
        if exc.status in (401, 403):
            return {REFUSED: TEXTS[REFUSED]}
        if exc.status is not None and exc.status < 500:
            return {}  # 404 bản ONE cũ, 429 hỏi quá nhanh: ONE vẫn sống
        return {DOWN: TEXTS[DOWN]}
    items = data.get('problems') if isinstance(data, dict) else None
    if not isinstance(items, list):
        log.warning('one bao hong: ONE trả dữ liệu sai dạng')
        return {}
    out = {}
    for item in items[:MAX_PROBLEMS]:
        key, line = (item.get('key'), item.get('text')) if isinstance(item, dict) else (None, None)
        if isinstance(key, str) and KEY.fullmatch(key) and isinstance(line, str) and line.strip():
            out[key] = ' '.join(line.split())[:MAX_LINE]
    return out


def render(lines: list[str]) -> str:
    return '\n'.join(['⚠️ ONE đang có trục trặc', '', *[f'· {line}' for line in lines], '',
                      'Xem ở ONE › Thiết lập › Sức khỏe hệ thống. Hôm nay app không nhắn lại các mục này.'])


def run_once(session, now=None, sender=None) -> int:
    """Gọi mỗi phút từ vòng nền; tự giãn 10 phút. Trả số tin đã gửi."""
    from . import zalo_bot
    from .morning_report import TZ, recipients
    if not enabled():
        return 0
    now = now or datetime.now(timezone.utc)
    if _state['next_at'] and now < _state['next_at']:
        return 0
    _state['next_at'] = now + EVERY - timedelta(seconds=5)
    problems = fetch()
    _state['seen'] = {key: _state['seen'].get(key, 0) + 1 for key in problems}
    local = now.astimezone(TZ)
    sure = [key for key in problems if _state['seen'][key] >= NEED.get(key, 2)]
    if not sure or not FROM <= local.time() < UNTIL:
        return 0
    send, count = sender or zalo_bot.send_text, 0
    for user, chat in recipients(session):
        marks = {key: f'one-hong:{key}:{local.date().isoformat()}' for key in sure}
        new = [key for key in sure if session.get(DispatchZaloSent, (marks[key], user.id)) is None]
        if not new:
            continue
        # Ghi mốc trước rồi mới gửi: gửi lỗi cũng không gửi lại trong ngày, lỗi hiện ở Tin nhắn Zalo.
        rows = [DispatchZaloSent(mark=marks[key], user_id=user.id) for key in new]
        session.add_all(rows)
        session.commit()
        msg = send(session, chat, render([problems[key] for key in new])[:zalo_bot.MAX_TEXT], None, 'one_hong')
        for row in rows:
            row.message_id = getattr(msg, 'id', None)
        session.commit()
        count += 1
    return count
