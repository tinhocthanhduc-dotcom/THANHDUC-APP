"""Gửi Zalo tin anh duyệt trong ONE (TUẤN 13/12/2026). Đây là làn riêng "ONE giao" (TUẤN 29/12/2026): app vẫn tự nhắc nợ, nhắc
mực, hỏi thăm theo cách của app; ONE tắt thì chỉ làn này đứng.

Office AI ONE soạn tin nhắc nợ, hỏi thăm…; anh bấm "Gửi qua Zalo" ở ONE cho từng tin. Mỗi vài phút app hỏi ONE
(POST /ext/v1/outbox/take, khóa one_app_… quyền messages.send), gửi từng tin qua Zalo Bot công ty cho khách đã gắn Zalo,
rồi báo lại ONE (POST /ext/v1/outbox/{id}/result: sent | no_chat | failed).

- Mỗi id ONE chỉ gửi MỘT lần: ghi dòng one_outbox trước khi gửi; ONE trả lại tin cũ thì chỉ báo lại kết quả đã có.
- Khách chưa gắn chat Zalo riêng với bot, hoặc đã nhắn ngừng nhận tin → không gửi, báo no_chat (tin quay lại anh ở ONE).
- App (hoặc nhân viên) đã gửi khách một tin chăm sóc trong 7 ngày → không gửi: việc của app đi trước, khách không nhận hai tin
  (zalo_oa.care_sent). App tắt nhận loại tin đó, hoặc đã đủ trần tin ONE giao trong ngày (viec_one_giao) → cũng không gửi.
  Ba trường hợp này báo ONE "skipped" kèm mã lý do; ONE bản cũ chưa nhận (422) thì báo no_chat. Đủ trần thì lượt sau không lấy tin
  nữa, tin nằm chờ bên ONE tới hôm sau.
- Zalo lỗi → báo failed, không tự gửi lại (người nhận có thể đã nhận). Anh tự gửi hoặc bấm gửi lại ở ONE.
- Báo ONE lỗi mạng → giữ dòng chưa báo, lượt sau báo lại. Không ghi nội dung tin hay khóa vào log.
- Khách trả lời tin ONE bằng lời phàn nàn hoặc xin ngừng nhận tin → báo ONE (mã tin + loại, không gửi chữ hay tên khách)
  TRƯỚC khi lấy tin mới. Quy tắc tự gửi ở ONE (TUẤN 26/12/2026) tự dừng khi có báo này, và không chạy khi app thôi báo.
- Tắt: để trống TD_ONE_URL hoặc TD_ONE_OUTBOX_KEY.
"""
import json
import logging
import re
import time as clock
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from . import viec_one_giao, zalo_bot, zalo_cong, zalo_oa
from .config import get_settings
from .models import OneOutbox, ZaloChat, ZaloMessage
from .tin_gui_khach import linked_chat

log = logging.getLogger(__name__)
AGENT = 'app-thanhduc-zalo/1'
MAX_ITEMS = 20  # ONE trả tối đa 20 tin một lượt
REACT_DAYS = 7  # khách trả lời sau từng này ngày thì không tính là trả lời tin ONE
MAX_REACTIONS = 50  # ONE nhận tối đa một lần
# Khách nói ONE nhắc sai (không dấu, so theo từ như zalo_cong): cũng là phàn nàn, phải dừng để người xem lại số nợ.
WRONG = ('nhan nham', 'gui nham', 'nham nguoi', 'nham khach', 'sai so tien', 'sai cong no', 'tinh sai', 'khong co no', 'khong con no',
         'tra roi ma', 'thanh toan roi ma', 'chuyen khoan roi ma', 'dung nhac')
ID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
CODE = re.compile(r'^[A-Za-z0-9._-]{1,32}$')
_state = dict(next_at=None)
SLOW = 5                         # giây: chờ lâu hơn mà vẫn hỏng thì coi như ONE treo
REST = timedelta(minutes=3)
_hang = dict(until=None)


class OneError(Exception):
    """Lỗi nói chuyện với ONE (đã bỏ khóa). status = mã HTTP ONE trả, None khi lỗi mạng."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

    @property
    def final(self) -> bool:
        # 404/409/422: ONE đã đóng tin này (anh lấy lại, đã có kết quả khác) hoặc không nhận; báo lại cũng vô ích.
        return self.status in (404, 409, 422)


def configured() -> bool:
    cfg = get_settings()
    return bool(cfg.one_url.strip() and cfg.one_outbox_key.strip())


def _request(method: str, path: str, body: dict | None = None, timeout: int = 15):
    """ONE treo (không trả lời) thì mỗi lời gọi chờ đủ 15 giây: gặp một lần là nghỉ gọi REST phút, việc của app không phải chờ theo."""
    if _hang['until'] and datetime.now(timezone.utc) < _hang['until']:
        raise OneError('ONE đang treo, tạm chưa gọi')
    cfg = get_settings()
    started = clock.monotonic()
    req = urllib.request.Request(cfg.one_url.strip().rstrip('/') + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Authorization': f'Bearer {cfg.one_outbox_key.strip()}',
                                          'Content-Type': 'application/json', 'User-Agent': AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1_000_000)
    except urllib.error.HTTPError as exc:
        raise OneError(f'ONE trả {exc.code}', exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if clock.monotonic() - started >= min(SLOW, timeout):
            _hang['until'] = datetime.now(timezone.utc) + REST
        raise OneError(f'Không gọi được ONE: {type(exc).__name__}') from None
    try:
        return json.loads(raw or b'{}')
    except ValueError:
        raise OneError('ONE trả dữ liệu không đọc được') from None


def fetch(limit: int = MAX_ITEMS) -> list[dict]:
    data = _request('POST', '/ext/v1/outbox/take', {'limit': limit})  # ONE bản cũ bỏ qua limit
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise OneError('ONE trả dữ liệu sai dạng')
    return items[:MAX_ITEMS]


def report(one_id: str, result: str, app_ref: str | None = None, reason: str | None = None) -> None:
    body = {'result': result}
    if reason:
        body['reason'] = reason
    if app_ref:
        body['app_ref'] = app_ref[:60]
    _request('POST', f'/ext/v1/outbox/{one_id}/result', body)


def _report_row(row: OneOutbox) -> None:
    ref = str(row.zalo_message_id) if row.zalo_message_id else None
    if row.reason:
        try:
            report(row.one_id, 'skipped', ref, row.reason)
            return
        except OneError as exc:
            if exc.status != 422:  # 422 = ONE bản cũ chưa biết "skipped"
                raise
    report(row.one_id, row.result, ref)


def reaction_kind(text: str) -> str:
    """'opt_out' | 'complaint' | '' cho một tin khách nhắn sau tin ONE."""
    if zalo_cong.opt_out_said(text):
        return 'opt_out'
    if zalo_cong.handoff_reason(text) == 'Khiếu nại' or zalo_cong._has(zalo_cong._norm(text), WRONG):
        return 'complaint'
    return ''


def reactions(session, now) -> list[dict]:
    """Phản ứng xấu của khách với tin ONE đã gửi trong REACT_DAYS ngày, tính cho tin ONE gần nhất trước câu trả lời.
    Mỗi lượt gửi lại cả danh sách: ONE ghi mỗi (tin, loại) một lần nên lỡ một lượt mạng cũng không mất."""
    # Tin 'failed' vẫn tính: Zalo báo lỗi nhưng khách có thể đã nhận.
    rows = session.scalars(select(OneOutbox).where(OneOutbox.chat_pk.is_not(None), OneOutbox.result.in_(('sent', 'failed')),
                                                   OneOutbox.created_at >= now - timedelta(days=REACT_DAYS))
                           .order_by(OneOutbox.created_at, OneOutbox.one_id)).all()
    by_chat: dict[int, list[OneOutbox]] = {}
    for row in rows:
        by_chat.setdefault(row.chat_pk, []).append(row)
    if not by_chat:
        return []
    said = [(m.chat_pk, m.message_at, reaction_kind(m.text)) for m in session.scalars(
        select(ZaloMessage).where(ZaloMessage.chat_pk.in_(by_chat), ZaloMessage.direction == 'IN', ZaloMessage.text != '',
                                  ZaloMessage.message_at >= rows[0].created_at).order_by(ZaloMessage.message_at, ZaloMessage.id))]
    said += [(c.id, c.opt_out_at, 'opt_out') for c in session.scalars(
        select(ZaloChat).where(ZaloChat.id.in_(by_chat), ZaloChat.opt_out_at.is_not(None)))]
    found: dict[tuple[str, str], None] = {}
    for chat_pk, at, kind in said:
        before = [r for r in by_chat[chat_pk] if r.created_at <= at] if kind else []
        if before:
            found[before[-1].one_id, kind] = None
    return [dict(id=one_id, kind=kind) for one_id, kind in found]


def report_reactions(items: list[dict]) -> None:
    """Báo ONE; danh sách rỗng vẫn báo để ONE biết app đang theo dõi. ONE bản cũ chưa có đường này (404) thì bỏ qua."""
    for i in range(0, max(len(items), 1), MAX_REACTIONS):
        try:
            _request('POST', '/ext/v1/outbox/reactions', dict(items=items[i:i + MAX_REACTIONS]))
        except OneError as exc:
            if exc.status == 404:
                return
            raise


def given_ids(session, message_ids) -> set[int]:
    """Trong các tin Zalo này, tin nào do ONE giao (hộp thư gắn nhãn "ONE giao")."""
    ids = list(message_ids)
    return set(session.scalars(select(OneOutbox.zalo_message_id).where(OneOutbox.zalo_message_id.in_(ids)))) if ids else set()


def _valid(item) -> tuple[str, str, str, str] | None:
    if not isinstance(item, dict):
        return None
    one_id, code, text, kind = item.get('id'), item.get('customer_code'), item.get('text'), item.get('kind') or ''
    if not (isinstance(one_id, str) and ID.match(one_id) and isinstance(code, str) and CODE.match(code)
            and isinstance(text, str) and text.strip() and len(text) <= zalo_bot.MAX_TEXT and isinstance(kind, str)):
        return None
    return one_id, code, text, kind[:40]


def _skip(session, row, reason) -> OneOutbox:
    row.result, row.reason, row.error = 'no_chat', reason, viec_one_giao.WHY[reason]
    session.commit()
    return row


def _send(session, one_id, code, text, kind) -> OneOutbox:
    """Gửi một tin. Dòng one_outbox được ghi (commit) trước khi gọi Zalo."""
    row = OneOutbox(one_id=one_id, customer_code=code, kind=kind)
    session.add(row)
    session.commit()
    if not viec_one_giao.takes(viec_one_giao.config(session), viec_one_giao.group(kind)):
        return _skip(session, row, viec_one_giao.APP_OFF)
    chat: ZaloChat | None = linked_chat(session, code)
    if chat is None or chat.opt_out_at is not None:
        row.result = 'no_chat'
        row.error = 'Khách chưa gắn Zalo công ty' if chat is None else 'Khách đã nhắn ngừng nhận tin'
        session.commit()
        return row
    if zalo_oa.care_sent(session, code, datetime.now(timezone.utc)):
        return _skip(session, row, viec_one_giao.APP_SENT)
    if viec_one_giao.room(session) <= 0:
        return _skip(session, row, viec_one_giao.OVER_CAP)
    row.chat_pk = chat.id
    session.commit()
    try:
        sent = zalo_bot.send_text(session, chat, text, None, 'tin_khach', hold=False)
    except Exception as exc:  # noqa: BLE001 - lỗi lạ khi gửi: coi như lỗi, không gửi lại
        session.rollback()
        row = session.get(OneOutbox, one_id)
        row.result, row.error = 'failed', type(exc).__name__[:300]
        session.commit()
        return row
    row = session.get(OneOutbox, one_id)
    row.zalo_message_id = sent.id
    if sent.status == 'DA_GUI':
        row.result = 'sent'
    else:
        row.result, row.error = 'failed', (sent.error or 'Zalo chưa gửi được')[:300]
    session.commit()
    return row


def _report_pending(session, now) -> int:
    """Báo ONE các tin đã có kết quả mà chưa báo được (lỗi mạng lượt trước). Dòng quá 7 ngày thì thôi."""
    rows = session.scalars(select(OneOutbox).where(OneOutbox.reported_at.is_(None), OneOutbox.result != '',
                                                   OneOutbox.created_at >= now - timedelta(days=7))
                           .order_by(OneOutbox.created_at).limit(50)).all()
    done = 0
    for row in rows:
        try:
            _report_row(row)
        except OneError as exc:
            log.warning('one outbox report %s: %s', row.one_id, exc)
            if not exc.final:
                break
        row.reported_at = now
        session.commit()
        done += 1
    return done


def run_once(session, now=None, sender=None) -> int:
    """Gọi mỗi phút từ vòng nền; tự giãn theo TD_ONE_OUTBOX_EVERY_MINUTES. Trả về số tin đã gửi được."""
    if not configured():
        return 0
    now = now or datetime.now(timezone.utc)
    if _state['next_at'] and now < _state['next_at']:
        return 0
    _state['next_at'] = now + timedelta(minutes=get_settings().one_outbox_every_minutes) - timedelta(seconds=5)
    _report_pending(session, now)
    try:
        # Báo trước, lấy tin sau: báo chưa tới ONE thì không lấy tin mới, kẻo quy tắc tự gửi chạy tiếp sau lời phàn nàn.
        report_reactions(reactions(session, now))
        room = viec_one_giao.room(session)
        session.commit()
        items = fetch(min(room, MAX_ITEMS)) if room else []
    except OneError as exc:
        log.warning('one outbox fetch: %s', exc)
        return 0
    sent = 0
    for item in items:
        ok = _valid(item)
        if ok is None:
            log.warning('one outbox: bỏ một tin sai dạng')
            continue
        one_id, code, text, kind = ok
        row = session.get(OneOutbox, one_id)
        if row is None:
            row = _send(session, one_id, code, text, kind)
            sent += row.result == 'sent'
        elif row.result == '':
            # Dòng ghi xong mà chưa có kết quả: lượt trước dừng giữa chừng, không biết khách đã nhận chưa → không gửi lại.
            row.result, row.error = 'failed', 'Lượt trước dừng giữa chừng, không gửi lại'
            session.commit()
        try:
            _report_row(row)
        except OneError as exc:
            log.warning('one outbox report %s: %s', one_id, exc)
            if not exc.final:
                continue
        row.reported_at = now
        session.commit()
    return sent
