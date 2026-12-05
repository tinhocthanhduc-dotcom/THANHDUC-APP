"""Chữ ký yêu cầu của Dot (05/12/2026). Cùng cách AWAI (HMAC-SHA256 trên chuỗi chuẩn hóa + cửa sổ thời gian),
nhưng khóa ký riêng của Dot, không dùng chung với AWAI.

Dot gửi mỗi yêu cầu:
  Authorization: Bearer tdai_…           (khóa Dot, chỉ lưu mã băm trong app)
  X-Dot-Timestamp: <giây Unix>           (lệch giờ máy chủ tối đa TD_DOT_CLOCK_SKEW_SECONDS)
  X-Dot-Signature: <hex HMAC-SHA256>     trên chuỗi:
      "TD-DOT-1\\n<timestamp>\\n<METHOD>\\n<path>\\n<Idempotency-Key hoặc rỗng>\\n<sha256 hex của thân yêu cầu>"

Khóa ký = HMAC(TD_SECRET_KEY, "dot-sign:" + mã băm khóa Dot). App không lưu khóa ký ở đâu cả; giám đốc thấy một lần lúc
tạo khóa. Tạo khóa mới thì khóa ký cũng đổi theo. Đổi TD_SECRET_KEY cũng làm khóa ký đổi (phải chép lại cho Dot).
"""
import hashlib
import hmac
import time

from .config import get_settings
from .errors import BusinessError

VERSION = 'TD-DOT-1'


def signing_secret_for_hash(key_hash: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), ('dot-sign:' + key_hash).encode(), hashlib.sha256).hexdigest()


def signing_secret(raw_key: str) -> str:
    return signing_secret_for_hash(hashlib.sha256(raw_key.encode()).hexdigest())


def message(ts: str, method: str, path: str, idempotency_key: str, body: bytes) -> bytes:
    return '\n'.join((VERSION, ts, method.upper(), path, idempotency_key, hashlib.sha256(body).hexdigest())).encode()


def sign(secret: str, ts: str, method: str, path: str, idempotency_key: str, body: bytes) -> str:
    return hmac.new(secret.encode(), message(ts, method, path, idempotency_key, body), hashlib.sha256).hexdigest()


def verify(key_hash: str, headers, method: str, path: str, body: bytes, now: float | None = None):
    ts = (headers.get('x-dot-timestamp') or '').strip()
    sig = (headers.get('x-dot-signature') or '').strip().lower()
    if not ts.isdigit() or len(sig) != 64:
        raise BusinessError('DOT_SIGNATURE', 'Thiếu X-Dot-Timestamp hoặc X-Dot-Signature.', status=401)
    if abs((now if now is not None else time.time()) - int(ts)) > get_settings().dot_clock_skew_seconds:
        raise BusinessError('DOT_TIMESTAMP', 'X-Dot-Timestamp lệch quá xa giờ máy chủ; yêu cầu cũ bị từ chối.', status=401)
    expected = sign(signing_secret_for_hash(key_hash), ts, method, path, (headers.get('idempotency-key') or '').strip(), body)
    if not hmac.compare_digest(expected, sig):
        raise BusinessError('DOT_SIGNATURE', 'Chữ ký yêu cầu không đúng.', status=401)
