"""Khách gửi form trên website: app tự đọc và giao nhân viên (TUẤN 30/12/2026: "2 app chạy độc lập tất cả chức năng").

Trước đây chỉ ONE đọc cổng khách hỏi của web, ONE tắt quá 48 giờ là mất khách. Giờ mỗi phút app tự gọi
GET <địa chỉ cổng>?since=<UTC>, cùng địa chỉ và khóa ở wp-admin › WooCommerce › Cổng ONE (plugin thanhduc-tools).
Cổng chỉ đọc nên ONE và app cùng đọc được.

- Mỗi mã của web lưu một lần (web_requests.ext_id). Yêu cầu mới giao cho nhân viên bán hàng đang ít việc khách chờ nhất, hạn
  5 phút trong giờ làm, hiện ở Việc của tôi và nhắn Zalo người đó (ngoài giờ thì nhắn đầu ca sau). Quá hạn thì Trưởng nhóm AI
  nhắc và báo giám đốc như tin Zalo.
- Yêu cầu gửi trước lúc nối chỉ lưu để xem, không giao việc: lúc đó web đã báo nhóm và ONE đã giao.
- Web hỏng quá 30 phút trong giờ làm: nhắn giám đốc, mỗi ngày tối đa một tin.
- ONE đang nối thì app báo mã và giờ đã trả lời (không gửi tên, SĐT, nội dung) để ONE khỏi mở Việc trùng. ONE tắt thì bỏ qua.
"""
import http.client
import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from . import audit, one_outbox, zalo_doc_tin
from .errors import BusinessError
from .models import Customer, CustomerPhone, User, WebFormConfig, WebRequest, ZaloTriage
from .service_sla import TZ
from .zalo_oa import seal, unseal

log = logging.getLogger(__name__)
LOOKBACK = timedelta(hours=48)   # cổng web chỉ trả 48 giờ gần nhất
FUTURE_SLACK = timedelta(minutes=5)
REPLY_IN = timedelta(minutes=5)  # TUẤN 12/12/2026: khách form web phải được trả lời trong 5 phút giờ làm
SILENT = timedelta(minutes=30)
ONE_DAYS = timedelta(days=7)     # ONE nhận "đã trả lời" trong 7 ngày
TIMEOUT = 15
MAX_BYTES, MAX_ITEMS, ONE_MAX = 1_000_000, 200, 100
KEY = re.compile(r'[A-Za-z0-9_.~+/=-]{24,200}')
EXT_ID = re.compile(r'[a-z0-9][a-z0-9:_-]{0,59}')
CAMPAIGN = re.compile(r'[A-Z0-9][A-Z0-9_-]{0,39}')
KINDS = {'quote': 'Xin báo giá', 'order': 'Đặt hàng'}
RESULTS = {'': 'Chờ trả lời', 'DA_TRA_LOI': 'Đã trả lời', 'BO': 'Đã bỏ', 'TRUOC_NOI': 'Có trước khi nối'}
ERRORS = {'khoa': 'Web từ chối khóa. Chép lại khóa ở wp-admin › WooCommerce › Cổng ONE.', 'dia_chi': 'Địa chỉ cổng không đúng (web trả 404).',
          'web': 'Web đang lỗi.', 'mang': 'Không gọi được web.', 'du_lieu': 'Web trả dữ liệu không đọc được.',
          'giai_ma': 'Không mở được khóa đã lưu. Dán lại khóa cổng web.'}
_one = dict(next_at=None)


class FeedError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- cài đặt ----------

def config(session) -> WebFormConfig:
    row = session.get(WebFormConfig, 1)
    if row is None:
        session.execute(insert(WebFormConfig).values(id=1).on_conflict_do_nothing())
        row = session.get(WebFormConfig, 1)
    return row


def check_url(raw: str) -> str:
    """Chỉ nhận https tên miền thật: khóa đi kèm trong lời gọi, không được trỏ vào mạng nội bộ."""
    bad = BusinessError('BAD_URL', 'Địa chỉ cổng chưa đúng. Chép nguyên dòng "Địa chỉ cổng" ở wp-admin › WooCommerce › Cổng ONE (bắt đầu bằng https://).')
    try:
        parts = urllib.parse.urlsplit((raw or '').strip())
        port = parts.port
    except ValueError:
        raise bad from None
    host = (parts.hostname or '').lower().rstrip('.')
    if (parts.scheme != 'https' or port not in (None, 443) or parts.username or parts.password or parts.query or parts.fragment
            or not re.fullmatch(r'(?=.*[a-z])[a-z0-9-]+(\.[a-z0-9-]+)+', host) or not re.fullmatch(r'(/[A-Za-z0-9._~%-]+)+/?', parts.path)):
        raise bad
    url = f'https://{host}{parts.path}'
    if len(url) > 300:
        raise bad
    return url


def save_settings(session, user, *, feed_url: str, key: str, enabled: bool, version) -> WebFormConfig:
    if not (user.active and 'director' in user.roles):
        raise BusinessError('FORBIDDEN', 'Chỉ giám đốc nối website.', status=403)
    config(session)
    cfg = session.scalar(select(WebFormConfig).where(WebFormConfig.id == 1).with_for_update().execution_options(populate_existing=True))
    if str(cfg.version) != str(version):
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa, hãy tải lại trang.', {'current': cfg.version}, status=409)
    url, key = check_url(feed_url), (key or '').strip()
    if key and not KEY.fullmatch(key):
        raise BusinessError('BAD_KEY', 'Khóa chưa đúng. Chép nguyên ô "Khóa" ở wp-admin › WooCommerce › Cổng ONE.')
    if not key and not unseal(cfg.key_enc):
        raise BusinessError('NO_KEY', 'Dán khóa của cổng web.')
    if not key and url != cfg.feed_url:
        raise BusinessError('NO_KEY', 'Đổi địa chỉ thì dán lại khóa của cổng web.')
    before = dict(feed_url=cfg.feed_url, enabled=cfg.enabled)
    if key:
        cfg.key_enc = seal(key)
    if enabled and cfg.connected_at is None:
        cfg.connected_at = _now()  # chỉ lần đầu: tắt rồi bật lại thì khách gửi lúc tắt vẫn được giao
    cfg.feed_url, cfg.enabled, cfg.error, cfg.failing_since = url, enabled, '', None
    cfg.version += 1
    audit.record(session, user, 'web_form.settings', 'web_form_config', '1', before,
                 dict(feed_url=url, enabled=enabled, key_changed=bool(key)))
    session.commit()
    return cfg


# ---------- đọc web ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # không mang khóa sang địa chỉ khác
        return None


def _public(host: str) -> bool:
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        return False
    return bool(found) and all(ipaddress.ip_address(ip.split('%')[0]).is_global for ip in found)


def fetch(url: str, key: str, now) -> list:
    if not _public(urllib.parse.urlsplit(url).hostname or ''):
        raise FeedError('mang')
    since = (now - LOOKBACK).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    req = urllib.request.Request(url + '?' + urllib.parse.urlencode(dict(since=since)), headers={
        'Authorization': f'Bearer {key}', 'X-ONE-Key': key, 'Accept': 'application/json', 'User-Agent': 'app-thanhduc-web/1'})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as resp:
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise FeedError('khoa' if exc.code in (401, 403) else 'dia_chi' if exc.code == 404 else 'web') from None
    except (OSError, http.client.HTTPException):  # gồm URLError, hết giờ chờ, web ngắt giữa chừng (IncompleteRead)
        raise FeedError('mang') from None
    try:
        data = json.loads(raw) if len(raw) <= MAX_BYTES else None
    except ValueError:
        data = None
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise FeedError('du_lieu')
    return items[:MAX_ITEMS]


def _text(item, field, limit) -> str:
    value = item.get(field)
    return ' '.join(value.replace('\0', '').split())[:limit] if isinstance(value, str) else ''


def values(item, now) -> dict | None:
    """Một mục của web đã làm sạch; None khi sai dạng (bỏ mục đó, không chặn mục khác)."""
    if not isinstance(item, dict) or item.get('kind') not in KINDS or not isinstance(item.get('id'), str) or not EXT_ID.fullmatch(item['id']):
        return None
    try:
        at = datetime.fromisoformat(item.get('received_at'))
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None or at > now + FUTURE_SLACK:
        return None
    digits = re.sub(r'\D', '', _text(item, 'phone', 40))
    if digits.startswith('84') and len(digits) in (11, 12):
        digits = '0' + digits[2:]
    qty, total = item.get('quantity'), item.get('order_total')
    campaign, page = _text(item, 'campaign_code', 40).upper(), _text(item, 'page', 300)
    return dict(ext_id=item['id'], kind=item['kind'], received_at=min(at, now), name=_text(item, 'name', 200), phone=digits[:20],
                tax_code=_text(item, 'tax_code', 20), product=_text(item, 'product', 200), area=_text(item, 'area', 100),
                note=_text(item, 'note', 1000), utm_source=_text(item, 'utm_source', 30),
                quantity=qty if type(qty) is int and 0 < qty < 100_000 else None,
                order_number=_text(item, 'order_number', 40),
                order_total=total if type(total) is int and 0 <= total < 10**13 else None,
                campaign_code=campaign if CAMPAIGN.fullmatch(campaign) else '',
                page=page if page.startswith('https://') else '')


def _customer(session, phone: str) -> str | None:
    """Khách cũ khi đúng một khách đang dùng có số này."""
    if len(phone) < 9:
        return None
    codes = list(session.scalars(select(CustomerPhone.customer_code).join(Customer, Customer.code == CustomerPhone.customer_code).where(
        CustomerPhone.phone == phone, Customer.status == 'DANG_DUNG').distinct().limit(2)))
    return codes[0] if len(codes) == 1 else None


def _load(session) -> dict:
    """Việc khách đang chờ của từng người: tin Zalo và form web."""
    out = dict(session.execute(select(ZaloTriage.owner_id, func.count()).where(
        ZaloTriage.done_at.is_(None), ZaloTriage.owner_id.is_not(None)).group_by(ZaloTriage.owner_id)).all())
    for uid, n in session.execute(select(WebRequest.owner_id, func.count()).where(
            WebRequest.done_at.is_(None), WebRequest.owner_id.is_not(None)).group_by(WebRequest.owner_id)):
        out[uid] = out.get(uid, 0) + n
    return out


def record(session, items, now) -> int:
    """Lưu yêu cầu chưa có. Trả số yêu cầu mới phải trả lời."""
    cfg = config(session)
    ready = [v for v in (values(i, now) for i in items) if v is not None]
    known = set(session.scalars(select(WebRequest.ext_id).where(WebRequest.ext_id.in_([v['ext_id'] for v in ready])))) if ready else set()
    new = 0
    for v in sorted(ready, key=lambda v: v['received_at']):
        if v['ext_id'] in known:
            continue
        known.add(v['ext_id'])
        row = WebRequest(**v, customer_code=_customer(session, v['phone']))
        if cfg.connected_at is not None and v['received_at'] < cfg.connected_at:
            row.result, row.done_at = 'TRUOC_NOI', now
        else:
            row.due_at = zalo_doc_tin.work_start_after(session, now) + REPLY_IN
            new += 1
        session.add(row)
        session.flush()
        audit.record(session, None, 'web_request.create', 'web_request', str(row.id), None, dict(ext_id=row.ext_id, kind=row.kind, result=row.result))
    session.commit()
    return new


def assign(session) -> int:
    """Giao yêu cầu chưa có người, hoặc người cũ đã nghỉ, cho nhân viên bán hàng ít việc khách chờ nhất."""
    active = set(session.scalars(select(User.id).where(User.active.is_(True))))
    count = 0
    for row in list(session.scalars(select(WebRequest).where(WebRequest.done_at.is_(None)).order_by(WebRequest.received_at, WebRequest.id))):
        if row.owner_id in active:
            continue
        owner = zalo_doc_tin._pick(session, 'sales', _load(session)) or zalo_doc_tin._pick(session, 'director', {})
        if owner is None:
            continue
        before = row.owner_id
        row.owner_id, row.notified_at = owner.id, None
        row.version += 1
        session.flush()
        audit.record(session, None, 'web_request.assign', 'web_request', str(row.id), dict(owner_id=before), dict(owner_id=owner.id))
        count += 1
    session.commit()
    return count


def need(row: WebRequest) -> str:
    """Khách cần gì, một dòng."""
    parts = [f'{row.product}{f" × {row.quantity}" if row.quantity else ""}' if row.product else '',
             f'đơn web #{row.order_number}' if row.order_number else '',
             f'{row.order_total:,}đ'.replace(',', '.') if row.order_total is not None else '', row.area, row.note]
    return ' · '.join(p for p in parts if p)


# ---------- báo Zalo ----------

def notify(session, now, sender=None) -> int:
    """Nhắn người được giao, mỗi yêu cầu một lần, trong giờ làm. Không ghi SĐT khách vào tin: mở app để xem."""
    from . import nhan_vien_ao as nva
    if (sender is None and not nva._zalo_ready()) or not nva._working(session, now):
        return 0
    chats, sent = nva.chats(session), 0
    for row in list(session.scalars(select(WebRequest).where(WebRequest.done_at.is_(None), WebRequest.notified_at.is_(None),
                                                             WebRequest.owner_id.is_not(None)).order_by(WebRequest.id).limit(20))):
        row.notified_at = now
        session.commit()
        if row.owner_id not in chats:
            continue
        body = (f'Khách web cần trả lời trong 5 phút: {KINDS[row.kind].lower()}\n{row.name or "Khách web"} · {need(row)[:300]}\n'
                f'Mở để gọi khách: {nva._base()}/khach-web#kw-{row.id}')
        sent += nva._send(session, chats[row.owner_id], row.owner_id, f'kw:{row.id}', body, nva._sender(sender))
    return sent


def _alert(session, cfg, now, sender=None) -> None:
    """Web hỏng quá SILENT trong giờ làm: nhắn giám đốc, mỗi ngày một tin."""
    from . import nhan_vien_ao as nva
    from .zns_tu_gui import notify_director
    since = cfg.failing_since
    if now - since < SILENT or not nva._working(session, now):
        return
    notify_director(session, f'App chưa đọc được khách gửi form trên website từ {since.astimezone(TZ):%H:%M %d/%m}. {ERRORS.get(cfg.error, "")}\n'
                    f'Trong lúc này anh cho người xem WooCommerce › Yêu cầu báo giá trên web. Cài đặt: {nva._base()}/khach-web',
                    f'kw-loi:{now.astimezone(TZ):%Y-%m-%d}', sender)


# ---------- báo ONE (nếu có) ----------

def report_one(session, now) -> int:
    """Báo ONE mã yêu cầu app đang giữ và giờ trả lời. Lỗi hay ONE tắt thì thôi: phần app không phụ thuộc."""
    if not one_outbox.configured() or (_one['next_at'] and now < _one['next_at']):
        return 0
    _one['next_at'] = now + timedelta(minutes=2) - timedelta(seconds=5)
    # Mới nhất trước: yêu cầu vừa tới phải báo sớm để ONE khỏi mở Việc trùng.
    rows = list(session.scalars(select(WebRequest).where(WebRequest.one_done_at.is_(None), WebRequest.result.in_(('', 'DA_TRA_LOI')),
                                                         WebRequest.received_at >= now - ONE_DAYS)
                                .order_by(WebRequest.received_at.desc(), WebRequest.id.desc()).limit(ONE_MAX)))
    items = [dict(id=r.ext_id, source='website', received_at=r.received_at.isoformat(),
                  **(dict(replied_at=r.done_at.isoformat()) if r.done_at else {})) for r in rows]
    done = {r.ext_id: r.id for r in rows if r.done_at}
    session.rollback()  # chỉ đọc: không giữ giao dịch trong lúc gọi ONE
    if not items:
        return 0
    try:
        data = one_outbox._request('POST', '/ext/v1/inquiries', dict(items=items))
    except one_outbox.OneError as exc:
        log.info('khach web bao ONE: %s', exc)
        if exc.status is not None:
            _one['next_at'] = now + timedelta(hours=1)
        return 0
    known = data.get('website') if isinstance(data, dict) else None  # ONE bản cũ không trả danh sách này
    ids = [done[i] for i in known if isinstance(i, str) and i in done] if isinstance(known, list) else []
    for row in session.scalars(select(WebRequest).where(WebRequest.id.in_(ids))) if ids else []:
        row.one_done_at = now
    session.commit()
    return len(ids)


# ---------- vòng nền ----------

def run_once(session, now=None, sender=None) -> int:
    """Gọi mỗi phút từ luồng riêng (dispatch_alerts). Trả số yêu cầu mới."""
    cfg = config(session)
    session.commit()
    now, new = now or _now(), 0
    if cfg.enabled and cfg.feed_url:
        key = unseal(cfg.key_enc)
        try:
            if not key:
                raise FeedError('giai_ma')
            items = fetch(cfg.feed_url, key, now)
        except FeedError as exc:
            log.warning('khach web: %s', exc.code)
            cfg.checked_at, cfg.error, cfg.failing_since = now, exc.code, cfg.failing_since or now
            session.commit()
            _alert(session, cfg, now, sender)
        else:
            new = record(session, items, now)
            cfg.checked_at = cfg.ok_at = now
            cfg.error, cfg.failing_since = '', None
            session.commit()
    assign(session)
    notify(session, now, sender)
    return new


# ---------- màn hình ----------

def can_all(user) -> bool:
    return 'director' in user.roles


def listing(session, user, tab: str = ''):
    """Tab '' = chờ trả lời, 'xong' = đã xử lý. Nhân viên chỉ thấy việc giao mình."""
    stmt = select(WebRequest).where(WebRequest.done_at.is_not(None) if tab == 'xong' else WebRequest.done_at.is_(None))
    if not can_all(user):
        stmt = stmt.where(WebRequest.owner_id == user.id)
    return stmt


def finish(session, user, request_id: int, result: str, version) -> WebRequest:
    if result not in ('DA_TRA_LOI', 'BO'):
        raise BusinessError('BAD_RESULT', 'Chọn Đã trả lời hoặc Bỏ.')
    row = session.get(WebRequest, request_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không có yêu cầu này.', status=404)
    if row.owner_id != user.id and not can_all(user):
        raise BusinessError('FORBIDDEN', 'Khách này giao người khác.', status=403)
    if str(row.version) != str(version):
        raise BusinessError('VERSION_CONFLICT', 'Yêu cầu này vừa có người xử lý, hãy tải lại trang.', {'current': row.version}, status=409)
    if row.done_at is None:
        row.result, row.done_at, row.done_by = result, _now(), user.id
        row.version += 1
        audit.record(session, user, 'web_request.done', 'web_request', str(row.id), dict(result=''), dict(result=result))
    session.commit()
    return row
