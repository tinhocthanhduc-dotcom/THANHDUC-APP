"""Cổng AWAI R2, BẢN THỬ CÁCH LY (TUẤN 02/12/2026): xử lý phong bì 'td-aw-read-r1' ký HMAC-SHA256.

Theo hồ sơ R2 của AWAI. Chưa có endpoint, chưa có kênh mạng: module này chỉ là hàm thuần
`handle(session, envelope, sig) -> (result, result_sig)`, không mở port, không gọi ra ngoài, không tự đoán URL.
Khi AWAI chốt ingress + mTLS, một tiến trình nhỏ trên Z2 sẽ kéo task qua HTTPS outbound rồi gọi hàm này.

- Phong bì có ĐÚNG 8 trường v, tenant, kind, id, subject, iat, exp, body. Ký trên JSON chuẩn hóa
  (sort_keys, separators (',', ':'), ensure_ascii, allow_nan=False), hex chữ thường.
- 2 khóa độc lập: TD_AWAI_TASK_KEY (AWAI ký task, Thành Đức kiểm) và TD_AWAI_RESULT_KEY (Thành Đức ký kết quả).
- subject là mã ẩn danh Thành Đức cấp (tds-…); khóa tdai_/tdu_ không bao giờ rời máy chủ.
- id phong bì = request_id ở awai_requests (ràng buộc duy nhất, bền qua khởi động lại): gửi lại cùng id → AWAI_REPLAY,
  không chạy lại. Không retry mù; muốn hỏi lại thì AWAI tạo task mới với id mới.
- Mọi kiểm tra R1 vẫn chạy (công tắc, tạm dừng, hạn khóa, quyền thật, allowlist, schema kết quả, giới hạn tần suất, nhật ký).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import datetime

from sqlalchemy.orm import Session

from . import ai_agent, audit, awai
from .config import get_settings
from .errors import BusinessError

V = 'td-aw-read-r1'
TENANT = 'thanhduc'
FIELDS = frozenset(('v', 'tenant', 'kind', 'id', 'subject', 'iat', 'exp', 'body'))
TOKEN = re.compile(r'^[A-Za-z0-9._:-]{16,64}$')
HEX = re.compile(r'^[0-9a-f]{64}$')
MAX_BYTES = 64 * 1024
IAT_PAST, IAT_FUTURE, TTL = 60, 10, 60


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def sign(obj, key: bytes) -> str:
    return hmac.new(key, canonical(obj), hashlib.sha256).hexdigest()


def keys() -> tuple[bytes, bytes]:
    s = get_settings()
    task, result = s.awai_task_key.encode(), s.awai_result_key.encode()
    if len(task) < 32 or len(result) < 32 or hmac.compare_digest(task, result):
        raise BusinessError('AWAI_NO_KEYS', 'Chưa cấu hình 2 khóa ký AWAI (mỗi khóa ≥ 32 byte, khác nhau).', status=503)
    return task, result


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_envelope(env, kind: str, now: int) -> dict:
    if not isinstance(env, dict) or set(env) != FIELDS:
        raise BusinessError('AWAI_ENVELOPE', 'Phong bì phải có đúng các trường v, tenant, kind, id, subject, iat, exp, body.', status=400)
    if env['v'] != V or env['kind'] != kind:
        raise BusinessError('AWAI_ENVELOPE', 'Sai phiên bản hoặc loại phong bì.', status=400)
    if env['tenant'] != TENANT:
        raise BusinessError('AWAI_TENANT', 'Phong bì không dành cho Thành Đức.', status=403)
    for f in ('id', 'subject'):
        if not isinstance(env[f], str) or not TOKEN.match(env[f]):
            raise BusinessError('AWAI_ENVELOPE', f'{f} phải 16–64 ký tự chữ, số, . _ : -', status=400)
    iat, exp = env['iat'], env['exp']
    if not (_int(iat) and _int(exp)):
        raise BusinessError('AWAI_ENVELOPE', 'iat/exp phải là số nguyên giây Unix.', status=400)
    if not (now - IAT_PAST <= iat <= now + IAT_FUTURE and now <= exp <= iat + TTL):
        raise BusinessError('AWAI_EXPIRED', 'Phong bì hết hạn hoặc giờ không hợp lệ.', status=401)
    if not isinstance(env['body'], dict):
        raise BusinessError('AWAI_ENVELOPE', 'body phải là object.', status=400)
    return env


def _no_constant(name):
    raise ValueError(name)


def parse(raw: bytes | str) -> dict:
    data = raw.encode('utf-8') if isinstance(raw, str) else bytes(raw)
    if len(data) > MAX_BYTES:
        raise BusinessError('AWAI_TOO_LARGE', 'Phong bì quá 64 KiB.', status=413)
    try:
        return json.loads(data, parse_constant=_no_constant)
    except ValueError:
        raise BusinessError('AWAI_ENVELOPE', 'Phong bì không phải JSON hợp lệ.', status=400)


def verify_task(raw: bytes | str, sig: str, now: int | None = None) -> dict:
    now = int(time.time()) if now is None else now
    task_key, _ = keys()
    env = parse(raw)
    if not isinstance(sig, str) or not HEX.match(sig) or not hmac.compare_digest(sig, sign(env, task_key)):
        raise BusinessError('AWAI_SIGNATURE', 'Chữ ký phong bì không đúng.', status=401)
    check_envelope(env, 'task', now)
    body = env['body']
    if set(body) != {'tool', 'args'} or not isinstance(body['tool'], str) or not isinstance(body['args'], dict):
        raise BusinessError('AWAI_ENVELOPE', 'body task chỉ gồm tool (chuỗi) và args (object).', status=400)
    return env


def _result(task: dict, body: dict, now: int) -> dict:
    return dict(v=V, tenant=TENANT, kind='result', id=task['id'], subject=task['subject'], iat=now, exp=now + TTL, body=body)


def _reject(session: Session, code: str):
    audit.record(session, None, 'ai.awai_reject', 'awai_envelope', code[:64], None,
                 dict(title=f'AWAI R2 · từ chối phong bì ({code})', error_code=code))
    session.commit()


def handle(session: Session, raw: bytes | str, sig: str, now: int | None = None) -> tuple[dict, str]:
    """Một task vào → một result ký ra. Lỗi sau khi đã kiểm chữ ký thì trả result có body.error (cũng ký);
    lỗi trước đó (chữ ký sai, hết hạn, sai tenant...) thì không trả gì để AWAI không dò được, chỉ ghi nhật ký."""
    awai.ensure_enabled()
    now = int(time.time()) if now is None else now
    _, result_key = keys()
    key = ai_agent.active_key(session, awai.AGENT)
    if key is None:
        raise BusinessError('AWAI_NO_KEY', 'Chưa có khóa AWAI hoặc đã bị thu hồi.', status=401)
    if key.paused:
        raise BusinessError('AI_PAUSED', 'Giám đốc đang tạm dừng AWAI.', status=423)
    if awai.key_expires_at(key) <= ai_agent._now():
        raise BusinessError('AWAI_KEY_EXPIRED', 'Khóa AWAI đã hết hạn.', status=401)
    try:
        task = verify_task(raw, sig, now)
    except BusinessError as exc:
        _reject(session, exc.code)
        raise
    digest = hashlib.sha256(canonical(task)).hexdigest()
    body = task['body']
    try:
        response = awai.run_tool(session, key, task['id'], body['tool'], body['args'],
                                 lambda: awai.resolve_subject(session, task['subject']), anonymous=True)
        out = dict(task_sha256=digest, response=response)
    except BusinessError as exc:
        out = dict(task_sha256=digest, error=dict(code=exc.code, message=exc.message))
    result = _result(task, out, now)
    return result, sign(result, result_key)


def verify_result(task: dict, result: dict, sig: str, result_key: bytes, now: int) -> dict:
    """Kiểm phía nhận kết quả (AWAI dùng cùng quy tắc). Ở đây dùng để tự kiểm thử chiều về."""
    if not isinstance(sig, str) or not HEX.match(sig) or not hmac.compare_digest(sig, sign(result, result_key)):
        raise BusinessError('AWAI_SIGNATURE', 'Chữ ký kết quả không đúng.', status=401)
    check_envelope(result, 'result', now)
    if result['id'] != task['id'] or result['subject'] != task['subject']:
        raise BusinessError('AWAI_MISMATCH', 'Kết quả không khớp id/subject của task.', status=409)
    body = result['body']
    if body.get('task_sha256') != hashlib.sha256(canonical(task)).hexdigest():
        raise BusinessError('AWAI_MISMATCH', 'task_sha256 không khớp task.', status=409)
    if 'error' in body:
        return result
    r = body.get('response') or {}
    if r.get('request_id') != task['id'] or r.get('tool') != task['body']['tool'] or r.get('mode') != 'READ' \
            or (r.get('verify') or {}).get('method') != 'read':
        raise BusinessError('AWAI_MISMATCH', 'response không khớp task hoặc không phải READ.', status=409)
    try:
        if datetime.fromisoformat(str(r.get('as_of'))).tzinfo is None:
            raise ValueError
    except ValueError:
        raise BusinessError('AWAI_MISMATCH', 'as_of phải có múi giờ.', status=409)
    return result
