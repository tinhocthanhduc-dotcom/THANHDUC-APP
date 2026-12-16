"""Zalo OA + tin ZNS (TUẤN 11/12/2026, lộ trình kênh T3): hỏi thăm sau sửa và nhắc kiểm tra mực, gửi theo đợt có duyệt.

Luồng: kinh doanh bấm "Lập đợt" → app gom danh sách (chỉ đọc dữ liệu có sẵn) → bỏ bớt khách nếu cần →
giám đốc "Duyệt và gửi" → app gửi từng tin qua ZBS Template Message API, ghi kết quả từng tin. Tin gửi khách luôn duyệt tay
(trần M2 của lộ trình). Không bao giờ ghi giá trong tin.

Danh sách lấy từ nguồn có sẵn, không viết lại:
- Hỏi thăm sau sửa: phiếu dịch vụ (không phải Mực định kỳ) hoàn thành cách đây HOI_THAM_MIN..HOI_THAM_MAX ngày,
  ngày hoàn thành theo service_warranty.completion (như tin Hỏi thăm của Tin gửi khách).
- Nhắc kiểm tra mực: đúng tab "Cần gọi" của màn Khách lâu chưa gọi mực (ink_rhythm.collect), mỗi nhịp lấy mực tối đa 1 tin.

Luật Zalo (11/2026): Tag 2 (chăm sóc) gửi 7h–22h; app chỉ gửi SEND_HOURS. ZNS chỉ gửi khách đã giao dịch, nên chỉ lấy khách
có phiếu/đơn thật. Số trong zns_blocks và khách đã nhắn bot "ngừng nhận" (zalo_chats.opt_out_at) không bao giờ lên danh sách.

Khóa bí mật app Zalo và token mã hóa AES-GCM bằng khóa suy từ TD_SECRET_KEY; đổi TD_SECRET_KEY thì phải kết nối lại.
"""
import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import audit, one_switches
from .config import get_settings
from .errors import BusinessError
from .models import (Customer, CustomerMessage, CustomerPhone, OneOutbox, ServiceTicket, User, ZaloChat, ZaloOaConfig, ZnsBatch, ZnsBlock,
                     ZnsMessage)
from .security import has_role
from .service_sla import TZ

log = logging.getLogger(__name__)

OAUTH_URL = 'https://oauth.zaloapp.com/v4/oa/permission'
TOKEN_URL = 'https://oauth.zaloapp.com/v4/oa/access_token'
API = 'https://business.openapi.zalo.me'
CALLBACK_PATH = '/zalo-oa/callback'

KINDS = {'HOI_THAM': 'Hỏi thăm sau sửa', 'NHAC_MUC': 'Nhắc kiểm tra mực'}
TEMPLATE_FIELD = {'HOI_THAM': 'template_hoi_tham', 'NHAC_MUC': 'template_nhac_muc'}
# Tham số phải khớp đúng mẫu anh đăng ký trên Zalo (hướng dẫn 11/12/2026).
PARAMS = {'HOI_THAM': ('customer_name', 'ma_phieu', 'ten_may', 'ngay_xong'),
          'NHAC_MUC': ('customer_name', 'ma_khach', 'so_ngay', 'ngay_lan_truoc')}
BATCH_STATUS = {'CHO_DUYET': 'Chờ duyệt', 'DANG_GUI': 'Đang gửi', 'TAM_DUNG': 'Tạm dừng', 'XONG': 'Đã gửi xong', 'DA_BO': 'Đã bỏ'}
MESSAGE_STATUS = {'CHO': 'Sẽ gửi', 'BO': 'Không gửi', 'DANG': 'Đang gửi', 'DA_GUI': 'Đã gửi', 'LOI': 'Lỗi'}
MAKERS = ('sales', 'director')
HOI_THAM_MIN, HOI_THAM_MAX = 2, 7
PRICE = {'HOI_THAM': 800}  # 0129: phí Zalo mẫu hỏi thăm 684281; nhắc mực chưa có mẫu duyệt
GAP_DAYS = 7          # một khách tối đa 1 tin ZNS mỗi 7 ngày, mọi loại
BATCH_MAX = 200
SEND_HOURS = (8, 20)  # gửi từ 8:00 tới trước 20:00 giờ Việt Nam
NAME_MAX = 30         # Zalo giới hạn tham số tên khách 30 ký tự
REFRESH_DAYS = 90     # refresh token Zalo sống 3 tháng, dùng một lần
SAMPLE = {'HOI_THAM': dict(customer_name='Anh Tuấn', ma_phieu='DV-26-00001', ten_may='Máy in thử', ngay_xong='10/12/2026'),
          'NHAC_MUC': dict(customer_name='Anh Tuấn', ma_khach='KTD-000001', so_ngay='45', ngay_lan_truoc='25/10/2026')}
# Lỗi dừng cả đợt (token hỏng, hết hạn mức/hết tiền ví, mẫu chưa duyệt): gửi tiếp cũng hỏng y như vậy.
STOP_ERRORS = {-216, -124, -14014, -223, -224, -227, -1}
_VERIFY = re.compile(r'zalo_verifier([A-Za-z0-9_-]{6,100})|content=["\']([A-Za-z0-9_-]{6,100})["\']|^([A-Za-z0-9_-]{6,100})$')


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- mã hóa khóa/token ----------

def _key() -> bytes:
    raw = get_settings().secret_key.encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b'thanhduc-zalo-oa', info=b'zalo-oa-v1').derive(raw)


def seal(value: str) -> str:
    if not value:
        return ''
    nonce = secrets.token_bytes(12)
    return base64.urlsafe_b64encode(nonce + AESGCM(_key()).encrypt(nonce, value.encode(), None)).decode()


def unseal(value: str) -> str:
    if not value:
        return ''
    try:
        raw = base64.urlsafe_b64decode(value.encode())
        return AESGCM(_key()).decrypt(raw[:12], raw[12:], None).decode()
    except Exception:  # noqa: BLE001 - đổi TD_SECRET_KEY: coi như chưa có, phải kết nối lại
        return ''


# ---------- cấu hình ----------

def config(session: Session) -> ZaloOaConfig:
    row = session.get(ZaloOaConfig, 1)
    if row is None:
        row = ZaloOaConfig(id=1)
        session.add(row)
        session.flush()
    return row


def state(cfg: ZaloOaConfig) -> str:
    """CHUA_CAI (chưa có App ID/secret), CHUA_KET_NOI, DA_KET_NOI, MAT (token hỏng/hết hạn, cần bấm Kết nối lại)."""
    if not cfg.app_id or not unseal(cfg.secret_enc):
        return 'CHUA_CAI'
    if not cfg.refresh_enc:
        return 'CHUA_KET_NOI'
    if not unseal(cfg.refresh_enc) or (cfg.refresh_until is not None and cfg.refresh_until <= _now()):
        return 'MAT'
    return 'DA_KET_NOI'


def check_director(user: User) -> None:
    if not (user.active and 'director' in user.roles):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc cài đặt Zalo OA và duyệt gửi tin ZNS.', status=403)


def verify_code(raw: str) -> str:
    """Lấy mã xác thực domain từ thẻ meta, tên file zalo_verifier…html hoặc mã trơn anh dán."""
    raw = (raw or '').strip()
    if not raw:
        return ''
    m = _VERIFY.search(raw)
    if not m:
        raise BusinessError('BAD_VERIFY', 'Không đọc được mã xác thực. Dán nguyên thẻ meta hoặc tên file Zalo đưa.')
    return next(g for g in m.groups() if g)


def _version(row, version) -> None:
    if version is not None and str(row.version) != str(version):
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa, hãy tải lại trang.', {'current': row.version}, status=409)


def save_settings(session: Session, user: User, *, app_id: str, secret: str, verify: str, template_hoi_tham: str,
                  template_nhac_muc: str, version=None, template_don_hang: str | None = None,
                  template_sua_xong: str | None = None) -> ZaloOaConfig:
    check_director(user)
    cfg = config(session)
    _version(cfg, version)
    app_id = (app_id or '').strip()
    if app_id and not app_id.isdigit():
        raise BusinessError('BAD_APP_ID', 'App ID của Zalo chỉ gồm chữ số.')
    templates = {}
    fields = [('template_hoi_tham', template_hoi_tham), ('template_nhac_muc', template_nhac_muc)]
    fields += [(f, v) for f, v in (('template_don_hang', template_don_hang), ('template_sua_xong', template_sua_xong)) if v is not None]
    for field, raw in fields:
        raw = (raw or '').strip()
        if raw and not raw.isdigit():
            raise BusinessError('BAD_TEMPLATE', 'Template ID là dãy số Zalo cấp khi duyệt mẫu.')
        templates[field] = raw[:20]
    before = dict(app_id=cfg.app_id, verify=cfg.verify_code, **{k: getattr(cfg, k) for k in templates})
    code = verify_code(verify) if verify is not None else cfg.verify_code
    if app_id != cfg.app_id:  # đổi app thì kết nối cũ không còn dùng được
        cfg.access_enc = cfg.refresh_enc = ''
        cfg.access_until = cfg.refresh_until = None
    cfg.app_id = app_id
    if secret and secret.strip():
        cfg.secret_enc = seal(secret.strip())
    cfg.verify_code = code
    for k, v in templates.items():
        setattr(cfg, k, v)
    for kind in ('don_hang', 'sua_xong', 'hoi_tham'):  # 0129: xóa Template ID thì tắt luôn tự gửi mẫu đó
        if not getattr(cfg, f'template_{kind}'):
            setattr(cfg, f'auto_{kind}_since', None)
    cfg.version += 1
    after = dict(app_id=cfg.app_id, verify=cfg.verify_code, secret_changed=bool(secret and secret.strip()), **templates)
    audit.record(session, user, 'zalo_oa.settings', 'zalo_oa_config', '1', before, after)
    session.commit()
    return cfg


# ---------- kết nối OA (OAuth v4 + PKCE) ----------

def redirect_uri(base: str) -> str:
    return base.rstrip('/') + CALLBACK_PATH


def start_connect(session: Session, user: User, base: str) -> str:
    check_director(user)
    cfg = config(session)
    if state(cfg) == 'CHUA_CAI':
        raise BusinessError('NO_APP', 'Dán App ID và Secret key của app Zalo trước rồi mới kết nối.')
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    cfg.oauth_state = secrets.token_urlsafe(24)
    cfg.oauth_verifier_enc = seal(verifier)
    session.commit()
    query = urllib.parse.urlencode(dict(app_id=cfg.app_id, redirect_uri=redirect_uri(base), code_challenge=challenge, state=cfg.oauth_state))
    return f'{OAUTH_URL}?{query}'


def _post_form(url: str, data: dict, headers: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method='POST',
                                 headers={'Content-Type': 'application/x-www-form-urlencoded', **headers})
    return _open(req, timeout)


def _post_json(url: str, body: dict, headers: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', **headers})
    return _open(req, timeout)


def _get(url: str, headers: dict, timeout: int = 20) -> dict:
    return _open(urllib.request.Request(url, headers=headers), timeout)


def _open(req, timeout) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or '{}')
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode() or '{}')
        except ValueError:
            return dict(error=-1, message=f'HTTP {exc.code}')
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return dict(error=-1, message=f'Không gọi được Zalo: {exc}')


def _store_tokens(cfg: ZaloOaConfig, data: dict) -> bool:
    access, refresh = data.get('access_token'), data.get('refresh_token')
    if not access or not refresh:
        cfg.last_error = str(data.get('error_description') or data.get('message') or data.get('error_name') or data)[:500]
        return False
    now = _now()
    try:
        life = int(data.get('expires_in') or 90000)
    except (TypeError, ValueError):
        life = 90000
    cfg.access_enc, cfg.refresh_enc = seal(access), seal(refresh)
    cfg.access_until = now + timedelta(seconds=max(60, life - 300))
    cfg.refresh_until = now + timedelta(days=REFRESH_DAYS)
    cfg.last_error = ''
    return True


def finish_connect(session: Session, user: User, base: str, code: str, got_state: str, oa_id: str = '') -> ZaloOaConfig:
    check_director(user)
    cfg = config(session)
    if not cfg.oauth_state or not secrets.compare_digest(cfg.oauth_state, got_state or ''):
        raise BusinessError('BAD_STATE', 'Lượt kết nối đã cũ hoặc không khớp. Bấm Kết nối Zalo OA lại.')
    verifier = unseal(cfg.oauth_verifier_enc)
    cfg.oauth_state, cfg.oauth_verifier_enc = '', ''
    data = _post_form(TOKEN_URL, dict(code=code or '', app_id=cfg.app_id, grant_type='authorization_code', code_verifier=verifier),
                      {'secret_key': unseal(cfg.secret_enc)})
    if not _store_tokens(cfg, data):
        session.commit()
        raise BusinessError('CONNECT_FAILED', f'Zalo không cho kết nối: {cfg.last_error}')
    cfg.oa_id = (oa_id or '')[:40]
    cfg.connected_at, cfg.connected_by = _now(), user.id
    cfg.auto_paused = ''  # kết nối lại xong thì tin tự gửi chạy tiếp
    cfg.version += 1
    audit.record(session, user, 'zalo_oa.connect', 'zalo_oa_config', '1', None, dict(oa_id=cfg.oa_id))
    session.commit()
    return cfg


def access_token(session: Session) -> str:
    """Token còn hạn thì dùng; sắp hết thì đổi bằng refresh token (dùng một lần, lưu ngay token mới)."""
    cfg = config(session)
    token = unseal(cfg.access_enc)
    if token and cfg.access_until and cfg.access_until > _now():
        return token
    refresh = unseal(cfg.refresh_enc)
    if not refresh:
        raise BusinessError('NOT_CONNECTED', 'Zalo OA chưa kết nối hoặc đã mất kết nối. Giám đốc vào trang Zalo OA bấm Kết nối.')
    data = _post_form(TOKEN_URL, dict(refresh_token=refresh, app_id=cfg.app_id, grant_type='refresh_token'),
                      {'secret_key': unseal(cfg.secret_enc)})
    if not _store_tokens(cfg, data):
        if data.get('error') != -1:  # Zalo từ chối refresh token (hết hạn/đã dùng); lỗi mạng thì giữ để thử lại
            cfg.refresh_enc, cfg.refresh_until = '', None
        session.commit()
        raise BusinessError('NOT_CONNECTED', f'Zalo OA mất kết nối ({cfg.last_error}). Giám đốc vào trang Zalo OA bấm Kết nối lại.')
    session.commit()
    return unseal(cfg.access_enc)


def template_info(session: Session, template_id: str) -> dict:
    """Trạng thái mẫu và tên tham số Zalo trả về (để báo lệch tham số trước khi gửi thật)."""
    data = _get(f'{API}/template/info/v2?template_id={urllib.parse.quote(template_id)}', {'access_token': access_token(session)})
    if data.get('error') not in (0, None):
        return dict(ok=False, message=str(data.get('message') or data.get('error')))
    info = data.get('data') or {}
    return dict(ok=True, status=str(info.get('status') or ''), name=str(info.get('templateName') or ''),
                params=[str(p.get('name')) for p in info.get('listParams') or [] if isinstance(p, dict)])


# ---------- số điện thoại ----------

def zalo_phone(phone: str) -> str | None:
    """0912345678 → 84912345678; chỉ nhận di động Việt Nam 10 số (03/05/07/08/09)."""
    digits = re.sub(r'\D', '', phone or '')
    if digits.startswith('84') and len(digits) == 11:
        digits = '0' + digits[2:]
    if not re.fullmatch(r'0[35789]\d{8}', digits):
        return None
    return '84' + digits[1:]


def _phones(session: Session, codes: list[str]) -> dict:
    """Số di động đầu tiên của khách: số chính của khách trước, số người liên hệ sau."""
    out = {}
    rows = session.execute(select(CustomerPhone.customer_code, CustomerPhone.phone).where(CustomerPhone.customer_code.in_(codes))
                           .order_by(CustomerPhone.customer_code, CustomerPhone.is_contact, CustomerPhone.phone))
    for code, phone in rows:
        if code not in out and zalo_phone(phone):
            out[code] = phone
    return out


def _blocked(session: Session, codes: list[str]) -> tuple[set, set]:
    phones = set(session.scalars(select(ZnsBlock.phone)))
    opted = set(session.scalars(select(ZaloChat.customer_code).where(ZaloChat.customer_code.in_(codes), ZaloChat.opt_out_at.is_not(None))))
    return phones, opted


def _recent(session: Session, codes: list[str], now: datetime) -> set:
    """Khách đã có tin ZNS (sắp gửi / đã gửi) hoặc tin ONE trong GAP_DAYS ngày, hoặc đang nằm trong một đợt chưa xong."""
    since = now - timedelta(days=GAP_DAYS)
    stmt = select(ZnsMessage.customer_code).join(ZnsBatch).where(ZnsMessage.customer_code.in_(codes), ZnsMessage.status.in_(('CHO', 'DANG', 'DA_GUI')),
                                                                  (ZnsMessage.created_at >= since) | ZnsBatch.status.in_(('CHO_DUYET', 'DANG_GUI', 'TAM_DUNG')))
    # 0129: tin Hỏi thăm tự gửi (không đợt) cũng tính; tin giao dịch (đơn hàng, sửa xong) không tính.
    auto = select(ZnsMessage.customer_code).where(ZnsMessage.batch_id.is_(None), ZnsMessage.kind == 'HOI_THAM', ZnsMessage.customer_code.in_(codes),
                                                  ZnsMessage.status.in_(('CHO', 'DANG', 'DA_GUI')), ZnsMessage.created_at >= since)
    return set(session.scalars(stmt)) | set(session.scalars(auto)) | _one_recent(session, codes, now)


def _one_recent(session: Session, codes: list[str], now: datetime) -> set:
    """Khách đã nhận (hoặc đang được gửi) tin ONE qua Zalo Bot trong GAP_DAYS ngày (TUẤN 14/12/2026): không nhận thêm ZNS."""
    return set(session.scalars(select(OneOutbox.customer_code).where(
        OneOutbox.customer_code.in_(codes), OneOutbox.result.in_(('', 'sent')), OneOutbox.created_at >= now - timedelta(days=GAP_DAYS))))


def _name(customer: Customer) -> str:
    name = ' '.join((customer.name or '').split())
    return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1].rstrip() + '…'


def _d(day: date) -> str:
    return day.strftime('%d/%m/%Y')


# ---------- gom danh sách ----------

def candidates_hoi_tham(session: Session, today: date, now: datetime) -> list[dict]:
    from . import service_warranty
    from .tin_gui_khach import _machine
    start = datetime.combine(today - timedelta(days=HOI_THAM_MAX + 30), datetime.min.time(), TZ)
    real = select(Customer.code).where(Customer.is_test.is_(False), Customer.status == 'DANG_DUNG')
    tickets = list(session.scalars(select(ServiceTicket).where(
        ServiceTicket.status.in_(('HOAN_THANH', 'DA_DONG')), ServiceTicket.kind.is_distinct_from('MUC_DINH_KY'),
        ServiceTicket.customer_code.in_(real), func.coalesce(ServiceTicket.done_at, ServiceTicket.priced_at, ServiceTicket.created_at) >= start)
        .order_by(ServiceTicket.id)))
    if not tickets:
        return []
    # Tin Báo sửa xong (0129) cùng phiếu không tính là đã hỏi thăm.
    done_ids = set(session.scalars(select(ZnsMessage.ticket_id).where(ZnsMessage.ticket_id.in_([t.id for t in tickets]), ZnsMessage.status != 'BO',
                                                                     ZnsMessage.kind.is_(None) | (ZnsMessage.kind == 'HOI_THAM'))))
    asked = set(session.scalars(select(CustomerMessage.ref_id).where(CustomerMessage.kind == 'HOI_THAM', CustomerMessage.ref_type == 'service_ticket',
                                                                      CustomerMessage.status == 'DA_GUI', CustomerMessage.ref_id.in_([t.id for t in tickets]))))
    codes = sorted({t.customer_code for t in tickets})
    customers = {c.code: c for c in session.scalars(select(Customer).where(Customer.code.in_(codes)))}
    phones = _phones(session, codes)
    blocked, opted = _blocked(session, codes)
    recent = _recent(session, codes, now)
    out, seen = [], set()
    for t in tickets:
        if t.id in done_ids or t.id in asked or t.customer_code in seen:
            continue
        stamp, _ = service_warranty.completion(session, t)
        if stamp is None:
            continue
        day = stamp.astimezone(TZ).date()
        if not HOI_THAM_MIN <= (today - day).days <= HOI_THAM_MAX:
            continue
        code = t.customer_code
        phone = phones.get(code)
        if not phone or zalo_phone(phone) in blocked or phone in blocked or code in opted or code in recent:
            continue
        seen.add(code)
        machine = _machine(session, t) or 'Máy in'
        out.append(dict(customer_code=code, ticket_id=t.id, phone=phone, done=day,
                        params=dict(customer_name=_name(customers[code]), ma_phieu=t.number, ten_may=machine[:80], ngay_xong=_d(day))))
    return out


def candidates_nhac_muc(session: Session, today: date, now: datetime) -> list[dict]:
    from . import ink_rhythm
    items = ink_rhythm.collect(session, today)['goi']
    if not items:
        return []
    codes = [i['code'] for i in items]
    customers = {c.code: c for c in session.scalars(select(Customer).where(Customer.code.in_(codes), Customer.is_test.is_(False)))}
    phones = _phones(session, codes)
    blocked, opted = _blocked(session, codes)
    recent = _recent(session, codes, now)
    # Mỗi nhịp lấy mực tối đa một tin: đã có tin nhắc sau lần lấy mực cuối thì thôi.
    last_sent = dict(session.execute(select(ZnsMessage.customer_code, func.max(ZnsMessage.created_at)).join(ZnsBatch).where(
        ZnsBatch.kind == 'NHAC_MUC', ZnsMessage.customer_code.in_(codes), ZnsMessage.status.in_(('CHO', 'DANG', 'DA_GUI')))
        .group_by(ZnsMessage.customer_code)).all())
    out = []
    for item in items:
        code = item['code']
        phone = phones.get(code)
        if code not in customers or not phone or zalo_phone(phone) in blocked or phone in blocked or code in opted or code in recent:
            continue
        sent = last_sent.get(code)
        if sent is not None and sent.astimezone(TZ).date() >= item['last']:
            continue
        out.append(dict(customer_code=code, ticket_id=None, phone=phone,
                        params=dict(customer_name=_name(customers[code]), ma_khach=code, so_ngay=str(item['since']), ngay_lan_truoc=_d(item['last']))))
    return out


def create_batch(session: Session, user: User, kind: str, today: date | None = None, now: datetime | None = None) -> ZnsBatch:
    if not (user.active and has_role(user, *MAKERS)):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh hoặc giám đốc lập đợt tin ZNS.', status=403)
    if kind not in KINDS:
        raise BusinessError('BAD_KIND', 'Chọn loại tin.')
    check_kind_allowed(kind)
    cfg = config(session)
    template = getattr(cfg, TEMPLATE_FIELD[kind])
    if not template:
        raise BusinessError('NO_TEMPLATE', f'Chưa có Template ID mẫu "{KINDS[kind]}". Giám đốc dán ở trang Zalo OA sau khi Zalo duyệt mẫu.')
    if session.scalar(select(ZnsBatch.id).where(ZnsBatch.kind == kind, ZnsBatch.status.in_(('CHO_DUYET', 'DANG_GUI', 'TAM_DUNG')))):
        raise BusinessError('OPEN_BATCH', f'Đang có một đợt "{KINDS[kind]}" chưa xong. Duyệt hoặc bỏ đợt đó trước.', status=409)
    now = now or _now()
    today = today or now.astimezone(TZ).date()
    if kind == 'HOI_THAM':
        pick = candidates_hoi_tham_one if one_picks_followups() else candidates_hoi_tham
    else:
        pick = candidates_nhac_muc
    rows = pick(session, today, now)[:BATCH_MAX]
    if not rows:
        raise BusinessError('EMPTY', f'Hôm nay không có khách nào cần tin "{KINDS[kind]}".')
    batch = ZnsBatch(kind=kind, template_id=template, created_by=user.id)
    session.add(batch)
    session.flush()
    for r in rows:
        session.add(ZnsMessage(batch_id=batch.id, customer_code=r['customer_code'], ticket_id=r['ticket_id'], phone=r['phone'],
                               params=r['params'], tracking_id=f'td-{batch.id}-{secrets.token_hex(8)}', one_ref=r.get('one_ref')))
    audit.record(session, user, 'zns.batch_create', 'zns_batch', str(batch.id), None, dict(kind=kind, count=len(rows), template_id=template))
    session.commit()
    return batch


def one_owned(kind: str) -> bool:
    """Loại tin do ONE quyết danh sách (TUẤN 14/12/2026): nhắc mực. Hỏi thăm sau sửa ONE chưa làm nên app giữ."""
    from . import one_outbox
    return kind == 'NHAC_MUC' and one_outbox.one_decides()


ONE_NOTE = 'Office AI ONE quyết nhắc mực, đợt này không gửi tiếp.'


# Loại tin ZNS của app → loại tin ở công tắc Tin gửi đi của ONE. Nhắc mực do ONE quyết (one_owned) nên không có ở đây.
# DON_HANG/SUA_XONG là tin tự gửi (zns_tu_gui, 0129); ONE có sẵn công tắc zns_order_confirm (ONE-164) và zns_repair_done.
ONE_KIND = {'HOI_THAM': 'zns_followup', 'DON_HANG': 'zns_order_confirm', 'SUA_XONG': 'zns_repair_done'}

# ---------- hỏi thăm do Office AI ONE chọn khách (0130, TUẤN 16/12/2026) ----------
# ONE (review_asks ONE-164) giữ luật ai được hỏi thăm + mời đánh giá Google: không hỏi trùng khách vừa được nhân viên xin
# đánh giá, mỗi khách tối đa 1 lần/90 ngày, ≤30/ngày. App lấy danh sách qua POST /ext/v1/followups/take, gửi ZNS, rồi báo
# kết quả từng lượt (POST /ext/v1/followups/{id}/result). Chưa nối ONE thì app tự chọn như cũ (candidates_hoi_tham).
ONE_REF = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
BLOCKED_ERRORS = ('Khách đã báo không nhận tin.', 'Khách đã nhắn ngừng nhận.', 'Khách vừa nhận tin Office AI ONE trong 7 ngày.',
                  'Khách đã có tin chăm sóc trong 7 ngày.')
NO_PHONE_ERRORS = ('Không có số di động.',)


def one_picks_followups() -> bool:
    from . import one_outbox
    return one_outbox.one_decides()


def _one_report(ref: str, result: str) -> bool:
    """Báo ONE kết quả một lượt hỏi thăm. True khi ONE đã ghi (kể cả ONE không còn chờ lượt này)."""
    from . import one_outbox
    try:
        one_outbox._request('POST', f'/ext/v1/followups/{ref}/result', {'result': result}, timeout=10)
    except one_outbox.OneError as exc:
        if exc.status in (404, 409):
            return True  # ONE đã đóng / hết hạn lượt này: không báo lại nữa
        log.warning('ONE báo hỏi thăm: %s', exc)
        return False
    return True


def candidates_hoi_tham_one(session: Session, today: date, now: datetime, *, raise_paused: bool = True) -> list[dict]:
    """Khách Office AI ONE chọn để hỏi thăm + mời đánh giá. Khách app không gửi được thì báo ONE ngay.
    ONE tạm dừng: raise_paused → lỗi cho người lập đợt; không thì trả [] (vòng tự gửi)."""
    from . import one_outbox, service_warranty
    from .tin_gui_khach import _machine
    try:
        data = one_outbox._request('POST', '/ext/v1/followups/take', {}, timeout=15)
    except one_outbox.OneError as exc:
        if not raise_paused:
            log.warning('ONE lấy khách hỏi thăm: %s', exc)
            return []
        raise BusinessError('ONE_ERROR', f'Không lấy được danh sách khách từ Office AI ONE ({exc}). Thử lại sau.', status=503) from None
    if not isinstance(data, dict) or data.get('paused'):
        if not raise_paused:
            return []
        raise BusinessError('ONE_PAUSED', 'Anh đang tạm dừng "Hỏi thăm + mời đánh giá" ở Office AI ONE (Khách hàng › Tin gửi đi).',
                            status=409)
    items = [i for i in data.get('items') or [] if isinstance(i, dict) and ONE_REF.match(str(i.get('id', '')))]
    ticket_ids = {int(i['ticket_external_id']) for i in items if str(i.get('ticket_external_id', '')).isdigit()}
    tickets = {t.id: t for t in session.scalars(select(ServiceTicket).where(ServiceTicket.id.in_(ticket_ids)))} if ticket_ids else {}
    codes = sorted({t.customer_code for t in tickets.values()})
    customers = {c.code: c for c in session.scalars(select(Customer).where(Customer.code.in_(codes), Customer.is_test.is_(False),
                                                                            Customer.status == 'DANG_DUNG'))}
    phones = _phones(session, codes)
    blocked, opted = _blocked(session, codes)
    recent = _recent(session, codes, now)
    taken = set(session.scalars(select(ZnsMessage.one_ref).where(ZnsMessage.one_ref.in_([str(i['id']) for i in items])))) if items else set()
    out, seen = [], set()
    for item in items:
        ref = str(item['id'])
        if ref in taken:
            continue  # ONE giao lại lượt app đã xếp (báo kết quả chưa tới): giữ tin cũ, không gửi lần hai
        raw = str(item.get('ticket_external_id', ''))
        t = tickets.get(int(raw)) if raw.isdigit() else None
        if t is None or t.customer_code != item.get('customer_code') or t.customer_code not in customers or t.customer_code in seen:
            _one_report(ref, 'dropped')
            continue
        code = t.customer_code
        phone = phones.get(code)
        if not phone:
            _one_report(ref, 'no_phone')
            continue
        if zalo_phone(phone) in blocked or phone in blocked or code in opted or code in recent:
            _one_report(ref, 'blocked')
            continue
        stamp, _ = service_warranty.completion(session, t)
        day = stamp.astimezone(TZ).date() if stamp is not None else today
        seen.add(code)
        machine = _machine(session, t) or 'Máy in'
        out.append(dict(customer_code=code, ticket_id=t.id, phone=phone, one_ref=ref, done=day,
                        params=dict(customer_name=_name(customers[code]), ma_phieu=t.number, ten_may=machine[:80], ngay_xong=_d(day))))
    return out


def report_one(session: Session, limit: int = 200) -> int:
    """Báo ONE kết quả các tin hỏi thăm ONE chọn đã xong: đã gửi / lỗi / bị chặn / bỏ. Tin trong đợt còn mở (có thể gửi tiếp)
    chưa báo. Lỗi mạng thì để lượt sau. Trả số tin đã báo."""
    from . import one_outbox
    if not one_outbox.configured():
        return 0
    finished = ZnsMessage.status.in_(('DA_GUI', 'LOI')) | (
        ZnsMessage.status == 'BO') & (ZnsMessage.batch_id.is_(None) | ZnsBatch.status.in_(('XONG', 'DA_BO'))) | (
        ZnsMessage.status == 'CHO') & ZnsBatch.status.in_(('XONG', 'DA_BO'))
    rows = list(session.scalars(select(ZnsMessage).outerjoin(ZnsBatch, ZnsMessage.batch_id == ZnsBatch.id).where(
        ZnsMessage.one_ref.is_not(None), ZnsMessage.one_reported_at.is_(None), finished).order_by(ZnsMessage.id).limit(limit)))
    done = 0
    for msg in rows:
        if msg.status == 'DA_GUI':
            result = 'sent'
        elif msg.status == 'LOI':
            result = 'failed'
        elif msg.error in BLOCKED_ERRORS or session.get(ZnsBlock, msg.phone) is not None:
            result = 'blocked'
        elif msg.error in NO_PHONE_ERRORS:
            result = 'no_phone'
        else:
            result = 'dropped'
        if not _one_report(msg.one_ref, result):
            break
        msg.one_reported_at = _now()
        session.commit()
        done += 1
    return done


def _log(logged: list, one_kind: str | None, msg: ZnsMessage, status: str, reason: str | None = None) -> None:
    if one_kind:
        logged.append(one_switches.item(f'zns-{msg.id}', one_kind, 'zns', status, customer_code=msg.customer_code,
                                        reason=reason))


def check_kind_allowed(kind: str) -> None:
    if one_owned(kind):
        raise BusinessError('ONE_DECIDES', 'Nhắc mực do Office AI ONE quyết khách và gửi qua Zalo, app không lập đợt riêng '
                            'để khách không nhận 2 tin. Tắt TD_ONE_QUYET_NHAC nếu muốn app tự lập lại.', status=409)


def _open_batch(session: Session, batch_id: int) -> ZnsBatch:
    batch = session.get(ZnsBatch, batch_id)
    if batch is None:
        raise BusinessError('NOT_FOUND', 'Không có đợt tin này.', status=404)
    return batch


def toggle(session: Session, user: User, message_id: int, send: bool) -> ZnsMessage:
    if not (user.active and has_role(user, *MAKERS)):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh hoặc giám đốc sửa danh sách gửi.', status=403)
    msg = session.get(ZnsMessage, message_id)
    if msg is None or msg.batch is None:
        raise BusinessError('NOT_FOUND', 'Không có tin này.', status=404)
    if msg.batch.status != 'CHO_DUYET' or msg.status not in ('CHO', 'BO'):
        raise BusinessError('BAD_STATUS', 'Đợt đã duyệt, không sửa danh sách được nữa.', status=409)
    new = 'CHO' if send else 'BO'
    if new != msg.status:
        audit.record(session, user, 'zns.toggle', 'zns_message', str(msg.id), dict(status=msg.status), dict(status=new))
        msg.status = new
        msg.batch.version += 1
    session.commit()
    return msg


def block(session: Session, user: User, message_id: int, note: str = '') -> ZnsBlock:
    """Khách không muốn nhận tin: chặn số này mãi về sau và bỏ tin trong đợt đang chờ."""
    if not (user.active and has_role(user, *MAKERS)):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh hoặc giám đốc ghi khách không nhận tin.', status=403)
    msg = session.get(ZnsMessage, message_id)
    if msg is None or msg.batch is None:
        raise BusinessError('NOT_FOUND', 'Không có tin này.', status=404)
    row = session.get(ZnsBlock, msg.phone)
    if row is None:
        row = ZnsBlock(phone=msg.phone, customer_code=msg.customer_code, note=(note or '').strip()[:500], created_by=user.id)
        session.add(row)
        audit.record(session, user, 'zns.block', 'zns_block', msg.phone, None, dict(customer_code=msg.customer_code, note=row.note))
    if msg.batch.status == 'CHO_DUYET' and msg.status == 'CHO':
        msg.status = 'BO'
        msg.batch.version += 1
    session.commit()
    return row


def drop_batch(session: Session, user: User, batch_id: int, version=None) -> ZnsBatch:
    if not (user.active and has_role(user, *MAKERS)):
        raise BusinessError('FORBIDDEN', 'Chỉ kinh doanh hoặc giám đốc bỏ đợt tin.', status=403)
    batch = _open_batch(session, batch_id)
    _version(batch, version)
    # Đợt nhắc mực tạm dừng không gửi tiếp được khi ONE quyết (approve chặn) nên cho đóng, khỏi treo khách trong luật 7 ngày.
    stop_paused = batch.status == 'TAM_DUNG' and one_owned(batch.kind)
    if batch.status != 'CHO_DUYET' and not stop_paused:
        raise BusinessError('BAD_STATUS', 'Chỉ bỏ được đợt đang chờ duyệt.', status=409)
    if stop_paused:  # đợt đã duyệt: đóng XONG, tin chưa gửi thành Không gửi (DA_BO chỉ cho đợt chưa duyệt)
        batch.status, batch.done_at, batch.note = 'XONG', _now(), ONE_NOTE
    else:
        batch.status = 'DA_BO'
    batch.version += 1
    session.execute(update(ZnsMessage).where(ZnsMessage.batch_id == batch.id, ZnsMessage.status == 'CHO')
                    .values(status='BO', error=ONE_NOTE if stop_paused else ''))
    audit.record(session, user, 'zns.batch_drop', 'zns_batch', str(batch.id), None, None)
    session.commit()
    return batch


def in_hours(now: datetime) -> bool:
    hour = now.astimezone(TZ).hour
    return SEND_HOURS[0] <= hour < SEND_HOURS[1]


def approve(session: Session, user: User, batch_id: int, version=None, now: datetime | None = None) -> ZnsBatch:
    check_director(user)
    batch = _open_batch(session, batch_id)
    _version(batch, version)
    if batch.status not in ('CHO_DUYET', 'TAM_DUNG'):
        raise BusinessError('BAD_STATUS', 'Đợt này không ở bước chờ duyệt.', status=409)
    check_kind_allowed(batch.kind)  # đợt nhắc mực lập trước khi bật ONE quyết: không gửi nữa, bỏ đợt
    if not in_hours(now or _now()):
        raise BusinessError('OUT_OF_HOURS', f'Chỉ gửi tin khách từ {SEND_HOURS[0]}:00 tới trước {SEND_HOURS[1]}:00. Anh duyệt lại trong giờ.', status=409)
    if not any(m.status == 'CHO' for m in batch.messages):
        raise BusinessError('EMPTY', 'Đợt không còn tin nào để gửi.', status=409)
    access_token(session)  # báo mất kết nối ngay, trước khi đổi trạng thái
    first = batch.status == 'CHO_DUYET'
    if first:
        batch.approved_by, batch.approved_at = user.id, _now()
    batch.status, batch.note = 'DANG_GUI', ''
    batch.version += 1
    audit.record(session, user, 'zns.batch_approve' if first else 'zns.batch_resume', 'zns_batch', str(batch.id), None,
                 dict(count=sum(m.status == 'CHO' for m in batch.messages)))
    session.commit()
    return batch


def send_one(token: str, msg: ZnsMessage, template_id: str) -> tuple[bool, str, int]:
    data = _post_json(f'{API}/message/template', dict(phone=zalo_phone(msg.phone), template_id=template_id,
                                                         template_data={k: v if isinstance(v, int) and not isinstance(v, bool) else str(v) for k, v in msg.params.items()}, tracking_id=msg.tracking_id),
                      {'access_token': token})
    code = data.get('error')
    if code == 0:
        return True, str((data.get('data') or {}).get('msg_id') or ''), 0
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = -1
    return False, f'{code}: {data.get("message") or "Zalo không gửi được"}'[:500], code


def send_batch(session: Session, batch_id: int, sender=None, now_fn=None) -> ZnsBatch:
    """Gửi các tin CHO của một đợt DANG_GUI. Mỗi tin "giành" bằng UPDATE CHO→DANG để hai luồng không gửi trùng."""
    sender = sender or send_one
    now_fn = now_fn or _now
    batch = _open_batch(session, batch_id)
    session.refresh(batch)
    if batch.status != 'DANG_GUI':
        return batch
    if one_owned(batch.kind):  # review #524 M1: đợt nhắc mực duyệt trước khi bật ONE quyết thì không gửi tiếp
        session.execute(update(ZnsMessage).where(ZnsMessage.batch_id == batch.id, ZnsMessage.status == 'CHO')
                        .values(status='BO', error=ONE_NOTE))
        session.commit()
    ids = list(session.scalars(select(ZnsMessage.id).where(ZnsMessage.batch_id == batch.id, ZnsMessage.status == 'CHO').order_by(ZnsMessage.id)))
    stop = ''
    one_kind = ONE_KIND.get(batch.kind)
    logged = []
    if one_kind and ids and not one_switches.allowed(one_kind, now_fn()):
        # Công tắc Tin gửi đi ở ONE đang tắt (hoặc không hỏi được ONE): tạm dừng đợt, tin giữ nguyên chờ Gửi tiếp.
        ids, stop = [], one_switches.reason_off(one_kind)
    for mid in ids:
        if not in_hours(now_fn()):
            stop = f'Hết giờ gửi ({SEND_HOURS[1]}:00). Giám đốc bấm Gửi tiếp trong giờ.'
            break
        claimed = session.execute(update(ZnsMessage).where(ZnsMessage.id == mid, ZnsMessage.status == 'CHO').values(status='DANG')).rowcount
        session.commit()
        if not claimed:
            continue
        msg = session.get(ZnsMessage, mid)
        session.refresh(msg)
        if session.get(ZnsBlock, msg.phone) is not None:
            msg.status, msg.error = 'BO', 'Khách đã báo không nhận tin.'
            session.commit()
            _log(logged, one_kind, msg, 'blocked', 'opt_out')
            continue
        if _one_recent(session, [msg.customer_code], now_fn()):  # khách vừa nhận tin ONE sau khi lập đợt
            msg.status, msg.error = 'BO', 'Khách vừa nhận tin Office AI ONE trong 7 ngày.'
            session.commit()
            _log(logged, one_kind, msg, 'blocked', 'rule_7d')
            continue
        try:
            token = access_token(session)
        except BusinessError as exc:
            msg.status = 'CHO'
            session.commit()
            stop = exc.message
            break
        ok, info, code = sender(token, msg, batch.template_id)
        if ok:
            msg.status, msg.msg_id, msg.sent_at, msg.error = 'DA_GUI', info[:64], _now(), ''
            msg.price = PRICE.get(batch.kind, 0)
            _log(logged, one_kind, msg, 'sent')
        elif code in STOP_ERRORS:
            msg.status, msg.error = 'CHO', info  # gửi lại được sau khi sửa
            session.commit()
            stop = f'Zalo báo lỗi {info}. Đã dừng đợt; sửa xong giám đốc bấm Gửi tiếp.'
            break
        else:
            msg.status, msg.error = 'LOI', info
            _log(logged, one_kind, msg, 'failed', 'zalo_error')
        session.commit()
    one_switches.report(logged)
    session.refresh(batch)
    if stop:
        batch.status, batch.note = 'TAM_DUNG', stop[:500]
    elif not session.scalar(select(func.count()).select_from(ZnsMessage).where(ZnsMessage.batch_id == batch.id, ZnsMessage.status.in_(('CHO', 'DANG')))):
        batch.status, batch.done_at = 'XONG', _now()
    batch.version += 1
    session.commit()
    report_one(session)
    return batch


def _run(batch_id: int) -> None:
    from .db import get_session
    gen = get_session()
    session = next(gen)
    try:
        send_batch(session, batch_id)
    except Exception:  # noqa: BLE001 - luồng nền: ghi log, tin còn CHO/DANG giám đốc bấm Gửi tiếp
        log.exception('zns send batch %s', batch_id)
        session.rollback()
        batch = session.get(ZnsBatch, batch_id)
        if batch is not None and batch.status == 'DANG_GUI':
            session.execute(update(ZnsMessage).where(ZnsMessage.batch_id == batch_id, ZnsMessage.status == 'DANG').values(status='CHO'))
            batch.status, batch.note = 'TAM_DUNG', 'Gửi bị ngắt giữa chừng. Giám đốc bấm Gửi tiếp.'
            batch.version += 1
            session.commit()
    finally:
        session.close()


def start_send(batch_id: int) -> None:
    threading.Thread(target=_run, args=(batch_id,), name=f'zns-{batch_id}', daemon=True).start()


def send_test(session: Session, user: User, kind: str, phone: str) -> str:
    """Giám đốc gửi 1 tin mẫu tới số của mình (dữ liệu mẫu, không phải khách). Trả msg_id."""
    check_director(user)
    if kind not in KINDS:
        raise BusinessError('BAD_KIND', 'Chọn mẫu gửi thử.')
    if not zalo_phone(phone):
        raise BusinessError('BAD_PHONE', 'Số di động Việt Nam 10 số, ví dụ 0912345678.')
    template = getattr(config(session), TEMPLATE_FIELD[kind])
    if not template:
        raise BusinessError('NO_TEMPLATE', 'Chưa có Template ID cho mẫu này.')
    fake = ZnsMessage(phone=re.sub(r'\D', '', phone), params=SAMPLE[kind], tracking_id=f'td-thu-{secrets.token_hex(8)}')
    ok, info, _ = send_one(access_token(session), fake, template)
    audit.record(session, user, 'zns.test', 'zalo_oa_config', '1', None, dict(kind=kind, ok=ok, info=info))
    session.commit()
    if not ok:
        raise BusinessError('SEND_FAILED', f'Zalo không gửi được: {info}')
    return info


def preview(kind: str, params: dict) -> str:
    """Bản xem trước gần đúng theo mẫu đã hướng dẫn anh đăng ký (bản thật do Zalo dựng từ mẫu đã duyệt)."""
    p = {k: params.get(k, '') for k in PARAMS[kind]}
    if kind == 'HOI_THAM':
        return (f"Chào {p['customer_name']}, Tin Học Thành Đức đã hoàn thành phiếu dịch vụ của Quý khách. Máy in hiện chạy có ổn không? "
                f"… · Mã phiếu {p['ma_phieu']} · {p['ten_may']} · xong {p['ngay_xong']}")
    return (f"Chào {p['customer_name']}, lần lấy mực gần nhất của Quý khách cách đây khoảng {p['so_ngay']} ngày. "
            f"Quý khách kiểm tra giúp máy in còn đủ mực không… · {p['ma_khach']} · lần gần nhất {p['ngay_lan_truoc']}")


def counts(batch: ZnsBatch) -> dict:
    out = {k: 0 for k in MESSAGE_STATUS}
    for m in batch.messages:
        out[m.status] += 1
    return out
