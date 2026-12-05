#!/usr/bin/env python3
"""Công cụ dòng lệnh cho trợ lý Dot gọi cửa /dot/v1 của app (TUẤN 05/12/2026). Hướng dẫn: docs/dot-cli.md.

Dot chạy bên ngoài, đi qua kết nối Windows → Z2 sẵn có (SSH) rồi chạy công cụ này trên Z2. Công cụ chỉ có các lệnh làm việc
cố định (danh sách WORK_COMMANDS, mỗi lệnh gọi đúng một đường /dot/v1), tự ký từng yêu cầu theo docs/dot-api.md và gọi app ở http://127.0.0.1:8010 (cổng nội bộ, không mở cổng public):

    dot_cli.py cau-hinh                  nhập ẩn khóa Dot + khóa ký, lưu ngoài repo, chỉ chủ tài khoản đọc được (chỉ người gõ tay)
    dot_cli.py quyen                     xem Dot đang được bật thao tác nào
    dot_cli.py tao-phieu-muc ...         tạo trọn phiếu Mực định kỳ (chống trùng bằng mã yêu cầu)
    dot_cli.py <lệnh khác> -h            dịch vụ, lịch, phân công, khách, bán hàng, kho, báo cáo, chấm công (xem docs/dot-cli.md)
    dot_cli.py ssh                       dùng trong authorized_keys (command="…"): chỉ nhận các lệnh làm việc, JSON chỉ qua stdin

Không đọc database, không đọc deploy/.env, không chạy lệnh nào khác. Không in khóa ra màn hình hay log.
Chỉ dùng thư viện có sẵn của Python.
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import shlex
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = 'TD-DOT-1'
DEFAULT_URL = 'http://127.0.0.1:8010'
KEY_PREFIX = 'tdai_'
RETRY_STATUS = (502, 503, 504)
WORK_COMMANDS = ('quyen', 'tao-phieu-muc', 'phieu-dich-vu', 'xem-phieu', 'tho', 'nhan-don', 'doi-hen', 'giao-tho',
                 'tim-khach', 'xem-khach', 'tao-khach', 'sua-khach', 'don-ban', 'xem-don', 'lap-don', 'bao-gia', 'xem-bao-gia',
                 'lap-bao-gia', 'phat-hanh-bao-gia', 'pdf-bao-gia', 'tu-chot-don', 'tu-giao-don', 'tu-giao-phieu', 'ton-kho', 'lap-phieu-kho', 'bao-cao', 'cham-cong')


class CliError(Exception):
    def __init__(self, message, code=1, payload=None):
        super().__init__(message)
        self.code, self.payload = code, payload


# ---------- Cấu hình ----------

def config_path() -> Path:
    base = os.environ.get('TD_DOT_CONFIG_DIR') or (Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'thanhduc-dot')
    return Path(base) / 'config.json'


def save_config(key: str, secret: str, url: str) -> Path:
    key, secret, url = key.strip(), secret.strip(), url.strip().rstrip('/')
    if not key.startswith(KEY_PREFIX) or len(key) < 20:
        raise CliError('Khóa Dot phải bắt đầu bằng tdai_ (chép ở màn Trợ lý AI).')
    if len(secret) != 64 or any(c not in '0123456789abcdef' for c in secret.lower()):
        raise CliError('Khóa ký phải đúng 64 ký tự 0-9 a-f (chép ở màn Trợ lý AI, cùng lần với khóa).')
    if not url.startswith(('http://127.0.0.1', 'http://localhost', 'https://')):
        raise CliError('Địa chỉ app phải là http://127.0.0.1:… trên Z2 hoặc https://…')
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(dict(url=url, key=key, signing_secret=secret.lower()), f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def load_config() -> dict:
    path = config_path()
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        raise CliError(f'Chưa cấu hình. Chạy: python3 scripts/dot_cli.py cau-hinh (lưu ở {path}).', code=2)
    if mode & 0o077:
        raise CliError(f'Tệp cấu hình {path} đang cho người khác đọc. Chạy: chmod 600 {path}', code=2)
    try:
        cfg = json.loads(path.read_text())
        return dict(url=os.environ.get('TD_DOT_URL', cfg.get('url') or DEFAULT_URL).rstrip('/'), key=cfg['key'], secret=cfg['signing_secret'])
    except (ValueError, KeyError):
        raise CliError(f'Tệp cấu hình {path} hỏng. Chạy lại cau-hinh.', code=2)


# ---------- Ký và gửi ----------

def sign(secret: str, ts: str, method: str, path: str, request_id: str, body: bytes) -> str:
    msg = '\n'.join((VERSION, ts, method.upper(), path, request_id, hashlib.sha256(body).hexdigest())).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def _urllib_send(method, url, headers, body):
    req = urllib.request.Request(url, data=body if method != 'GET' else None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


SEND = _urllib_send  # test thay bằng client của app


def call(cfg, method, path, payload=None, request_id='', retries=3, sleep=time.sleep, query=None, binary=False):
    """Gửi một yêu cầu đã ký. Lỗi mạng / 502-504 thì thử lại với CÙNG mã yêu cầu (ký lại giờ mới)."""
    body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode() if payload is not None else b''
    last = None
    for attempt in range(retries):
        ts = str(int(time.time()))
        headers = {'Authorization': 'Bearer ' + cfg['key'], 'X-Dot-Timestamp': ts, 'Accept': 'application/json',
                   'X-Dot-Signature': sign(cfg['secret'], ts, method, path, request_id, body), 'User-Agent': 'thanhduc-dot-cli/1'}
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        if request_id:
            headers['Idempotency-Key'] = request_id
        try:
            qs = ('?' + urllib.parse.urlencode({k: v for k, v in (query or {}).items() if v not in (None, '', False)})) if query else ''
            status, raw = SEND(method, cfg['url'] + path + (qs if qs != '?' else ''), headers, body)
        except (urllib.error.URLError, OSError) as exc:
            last = CliError(f'Không kết nối được app ở {cfg["url"]}: {getattr(exc, "reason", exc)}', code=3)
        else:
            if binary and status < 400:
                return status, raw
            try:
                data = json.loads(raw or b'null')
            except ValueError:
                data = {'error': 'NOT_JSON', 'message': 'App trả về không phải JSON (có thể bị chặn trước khi tới app).'}
            if status < 400:
                return status, data
            last = CliError(f'Lỗi {status}: {data.get("message") if isinstance(data, dict) else data}', code=4, payload=data)
            if status not in RETRY_STATUS:
                raise last
        if attempt + 1 < retries:
            sleep(2 ** attempt)
    raise last


# ---------- Lệnh làm việc ----------

def parse_line(text: str) -> dict:
    """MA:SO_LUONG:DON_GIA_CHUA_VAT[:VAT], ví dụ TD-0002:5:120000 hoặc TD-0002:5:120000:10."""
    parts = text.split(':')
    if len(parts) not in (3, 4):
        raise argparse.ArgumentTypeError(f'"{text}" phải dạng MA:SO_LUONG:DON_GIA[:VAT], ví dụ TD-0002:5:120000')
    try:
        line = dict(ma_hang=parts[0].strip(), so_luong=int(parts[1]), don_gia_chua_vat=int(parts[2].replace('.', '')))
        if len(parts) == 4:
            line['vat'] = int(parts[3])
    except ValueError:
        raise argparse.ArgumentTypeError(f'"{text}": số lượng, đơn giá, VAT phải là số nguyên (đơn giá chưa VAT, không dấu phẩy).')
    return line


def ink_body(args) -> dict:
    body = dict(ma_khach=args.khach, ngay_giao=args.ngay, ca_giao=args.ca, dong=args.dong, ghi_chu=args.ghi_chu or '')
    if args.dia_diem:
        body['dia_diem_id'] = args.dia_diem
    if args.serial:
        body['serial'] = args.serial
    return body


def request_id_for(body: dict, given: str | None, scope: str = '') -> str:
    """Mã chống trùng. Không đưa --ma-yeu-cau thì suy ra từ lệnh + nội dung: chạy lại đúng lệnh cũ (thử lại) giữ nguyên mã,
    nên app trả kết quả đã có thay vì làm lần hai. Cố ý làm thêm một lần giống hệt: đưa --ma-yeu-cau mới."""
    if given:
        return given
    canon = json.dumps(dict(body, _lenh=scope) if scope else body, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return 'dot-cli-' + hashlib.sha256(canon).hexdigest()[:40]


def _json_arg(value: str) -> dict:
    """--json: đường dẫn tệp JSON, hoặc - để đọc từ stdin (qua SSH: ssh ... lenh --json - < tep.json)."""
    try:
        raw = sys.stdin.read() if value == '-' else Path(value).read_text(encoding='utf-8')
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise CliError(f'Không đọc được JSON: {exc}', code=2)
    if not isinstance(data, dict):
        raise CliError('JSON phải là một object {...}.', code=2)
    return data


def _write(cfg, args, path, body):
    rid = request_id_for(body, args.ma_yeu_cau, path if path != '/dot/v1/muc-dinh-ky' else '')
    _, data = call(cfg, 'POST', path, body, request_id=rid)
    return dict(ok=True, ma_yeu_cau=rid, **data)


def _read(cfg, path, **query):
    _, data = call(cfg, 'GET', path, query=query)
    return dict(ok=True, **data)


def _seg(value: str) -> str:
    return urllib.parse.quote(str(value).strip(), safe='')


def run_work(cfg, args) -> dict:
    c = args.cmd
    if c == 'quyen':
        _, data = call(cfg, 'GET', '/dot/v1/quyen')
        return dict(ok=True, quyen=data['quyen'], dang_bat=[q['ten'] for q in data['quyen'] if q['bat']])
    if c == 'tao-phieu-muc':
        return _write(cfg, args, '/dot/v1/muc-dinh-ky', ink_body(args))
    if c == 'phieu-dich-vu':
        return _read(cfg, '/dot/v1/phieu-dich-vu', trang_thai=args.trang_thai, q=args.q, qua_han=str(args.qua_han).lower() if args.qua_han else None,
                     chua_giao=str(args.chua_giao).lower() if args.chua_giao else None, trang=args.trang)
    if c == 'xem-phieu':
        return _read(cfg, '/dot/v1/phieu-dich-vu/' + _seg(args.so))
    if c == 'tho':
        return _read(cfg, '/dot/v1/tho')
    if c == 'nhan-don':
        body = dict(ma_khach=args.khach, loai=args.loai, mo_ta=args.mo_ta, uu_tien=args.uu_tien)
        for k, v in (('dia_diem_id', args.dia_diem), ('serial', args.serial), ('ngay_hen', args.ngay_hen), ('ca_hen', args.ca_hen)):
            if v:
                body[k] = v
        return _write(cfg, args, '/dot/v1/phieu-dich-vu', body)
    if c == 'doi-hen':
        return _write(cfg, args, f'/dot/v1/phieu-dich-vu/{_seg(args.so)}/hen', dict(ngay=args.ngay, ca=args.ca, phien_ban=args.phien_ban, ghi_chu=args.ghi_chu))
    if c == 'giao-tho':
        return _write(cfg, args, f'/dot/v1/phieu-dich-vu/{_seg(args.so)}/giao-tho', dict(tho_id=args.tho_id, phien_ban=args.phien_ban, ghi_chu=args.ghi_chu))
    if c == 'tim-khach':
        return _read(cfg, '/dot/v1/khach-hang', q=args.q)
    if c == 'xem-khach':
        return _read(cfg, '/dot/v1/khach-hang/' + _seg(args.ma))
    if c == 'tao-khach':
        return _write(cfg, args, '/dot/v1/khach-hang', _json_arg(args.json))
    if c == 'sua-khach':
        return _write(cfg, args, f'/dot/v1/khach-hang/{_seg(args.ma)}/sua', _json_arg(args.json))
    if c == 'don-ban':
        return _read(cfg, '/dot/v1/don-ban', q=args.q, trang_thai=args.trang_thai)
    if c == 'xem-don':
        return _read(cfg, f'/dot/v1/don-ban/{args.id}')
    if c == 'lap-don':
        return _write(cfg, args, '/dot/v1/don-ban', _json_arg(args.json))
    if c == 'bao-gia':
        return _read(cfg, '/dot/v1/bao-gia', q=args.q, trang_thai=args.trang_thai)
    if c == 'xem-bao-gia':
        return _read(cfg, f'/dot/v1/bao-gia/{args.id}')
    if c == 'lap-bao-gia':
        return _write(cfg, args, '/dot/v1/bao-gia', _json_arg(args.json))
    if c == 'phat-hanh-bao-gia':
        return _write(cfg, args, f'/dot/v1/bao-gia/{args.id}/phat-hanh', dict(phien_ban=args.phien_ban))
    if c == 'pdf-bao-gia':
        _, data = call(cfg, 'GET', f'/dot/v1/bao-gia/{args.id}/pdf', binary=True)
        if not data.startswith(b'%PDF'):
            raise CliError('App không trả về tệp PDF.', code=4)
        info = dict(ok=True, kich_thuoc=len(data), sha256=hashlib.sha256(data).hexdigest())
        if args.ra:
            out = Path(args.ra).expanduser()
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'wb') as fh:
                fh.write(data)
            return dict(info, tep=str(out))
        return dict(info, ten_tep=f'BaoGia-{args.id}.pdf', pdf_base64=base64.b64encode(data).decode())
    if c == 'tu-chot-don':
        return _write(cfg, args, f'/dot/v1/don-ban/{_seg(args.id)}/tu-chot', _json_arg(args.json))
    if c == 'tu-giao-don':
        return _write(cfg, args, f'/dot/v1/don-ban/{args.id}/tu-giao', {})
    if c == 'tu-giao-phieu':
        return _write(cfg, args, f'/dot/v1/phieu-dich-vu/{_seg(args.so)}/tu-giao', {})
    if c == 'ton-kho':
        return _read(cfg, '/dot/v1/ton-kho', q=args.q, kho=args.kho)
    if c == 'lap-phieu-kho':
        return _write(cfg, args, '/dot/v1/phieu-kho', _json_arg(args.json))
    if c == 'bao-cao':
        return _read(cfg, '/dot/v1/bao-cao/van-hanh')
    if c == 'cham-cong':
        return _read(cfg, '/dot/v1/cham-cong', thang=args.thang)
    raise CliError('Lệnh không có.', code=2)


def build_parser(work_only=False):
    ap = argparse.ArgumentParser(prog='dot_cli.py', description='Công cụ cho trợ lý Dot gọi app Thành Đức (các lệnh cố định).')
    sub = ap.add_subparsers(dest='cmd', required=True)
    if not work_only:
        p = sub.add_parser('cau-hinh', help='Nhập ẩn khóa Dot + khóa ký (chỉ người gõ tay trên Z2)')
        p.add_argument('--url', default=DEFAULT_URL, help=f'Địa chỉ app (mặc định {DEFAULT_URL})')
        sub.add_parser('ssh', help='Dùng trong authorized_keys: đọc lệnh từ SSH_ORIGINAL_COMMAND, chỉ nhận các lệnh làm việc')

    def write(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument('--ma-yeu-cau', help='Mã chống trùng tự đặt (8–64 ký tự). Bỏ trống: suy ra từ lệnh + nội dung')
        return p

    def json_write(name, help_, *pos):
        p = write(name, help_)
        for a in pos:
            p.add_argument(a)
        p.add_argument('--json', required=True, help='Tệp JSON nội dung, hoặc - để đọc từ stdin')
        return p

    sub.add_parser('quyen', help='Xem Dot đang được bật thao tác nào')
    p = write('tao-phieu-muc', 'Tạo trọn phiếu Mực định kỳ (không giao thợ)')
    p.add_argument('--khach', required=True, help='Mã khách, ví dụ KTD-000123')
    p.add_argument('--ngay', required=True, help='Ngày giao YYYY-MM-DD')
    p.add_argument('--ca', required=True, choices=('SANG', 'CHIEU'))
    p.add_argument('--dong', required=True, action='append', type=parse_line, metavar='MA:SL:DON_GIA[:VAT]',
                   help='Mỗi mã một --dong; đơn giá chưa VAT; VAT bỏ trống = mặc định của app')
    p.add_argument('--ghi-chu', default='')
    p.add_argument('--dia-diem', type=int)
    p.add_argument('--serial')
    # Dịch vụ, lịch, phân công
    p = sub.add_parser('phieu-dich-vu', help='Danh sách phiếu dịch vụ')
    p.add_argument('--trang-thai'); p.add_argument('--q'); p.add_argument('--qua-han', action='store_true')
    p.add_argument('--chua-giao', action='store_true'); p.add_argument('--trang', type=int)
    sub.add_parser('xem-phieu', help='Xem một phiếu dịch vụ').add_argument('so')
    sub.add_parser('tho', help='Danh sách thợ và số phiếu đang mở')
    p = write('nhan-don', 'Nhận đơn dịch vụ (không giao thợ)')
    p.add_argument('--khach', required=True); p.add_argument('--loai', required=True, choices=('SUA_TAI_CHO', 'MANG_VE', 'BAO_HANH'))
    p.add_argument('--mo-ta', required=True); p.add_argument('--uu-tien', default='THUONG')
    p.add_argument('--dia-diem', type=int); p.add_argument('--serial'); p.add_argument('--ngay-hen'); p.add_argument('--ca-hen', choices=('SANG', 'CHIEU'))
    p = write('doi-hen', 'Dời giờ hẹn phiếu dịch vụ (trước khi thợ bắt đầu làm)')
    p.add_argument('so'); p.add_argument('--ngay', required=True); p.add_argument('--ca', required=True, choices=('SANG', 'CHIEU'))
    p.add_argument('--phien-ban', required=True, type=int); p.add_argument('--ghi-chu', default='')
    p = write('giao-tho', 'Giao / đổi thợ cho phiếu dịch vụ')
    p.add_argument('so'); p.add_argument('--tho-id', required=True, type=int); p.add_argument('--phien-ban', required=True, type=int)
    p.add_argument('--ghi-chu', default='')
    # Khách hàng
    sub.add_parser('tim-khach', help='Tìm khách theo tên, SĐT, MST, mã').add_argument('q')
    sub.add_parser('xem-khach', help='Xem một khách').add_argument('ma')
    json_write('tao-khach', 'Tạo khách (JSON: {"customer": {...}})')
    json_write('sua-khach', 'Sửa khách (JSON có "version")', 'ma')
    # Bán hàng
    p = sub.add_parser('don-ban', help='Danh sách đơn bán'); p.add_argument('--q', default=''); p.add_argument('--trang-thai', default='')
    sub.add_parser('xem-don', help='Xem một đơn bán').add_argument('id', type=int)
    json_write('lap-don', 'Lập đơn bán NHÁP (JSON như POST /sales-orders)')
    p = sub.add_parser('bao-gia', help='Danh sách báo giá'); p.add_argument('--q', default=''); p.add_argument('--trang-thai', default='')
    sub.add_parser('xem-bao-gia', help='Xem một báo giá').add_argument('id', type=int)
    json_write('lap-bao-gia', 'Lập báo giá NHÁP (JSON như POST /quotes)')
    p = write('phat-hanh-bao-gia', 'Phát hành báo giá nháp → Đã gửi (không nhắn khách, không tạo đơn)')
    p.add_argument('id', type=int); p.add_argument('--phien-ban', required=True, type=int)
    json_write('tu-chot-don', 'Tự chốt đơn bán khi khách đồng ý rõ (JSON: phien_ban, ma_tin_zalo, mat_hang, tong_cong_gom_vat, cach_nhan)', 'id')
    write('tu-giao-don', 'Tự giao người giao hàng cho đơn đã chốt').add_argument('id', type=int)
    write('tu-giao-phieu', 'Tự giao thợ cho phiếu dịch vụ mới').add_argument('so')
    p = sub.add_parser('pdf-bao-gia', help='PDF báo giá đã phát hành (mặc định in base64 trong JSON)')
    p.add_argument('id', type=int); p.add_argument('--ra', help='Lưu ra tệp (chỉ khi chạy tay trên Z2, không qua SSH)')
    # Kho
    p = sub.add_parser('ton-kho', help='Tồn kho (không giá vốn)'); p.add_argument('--q', default=''); p.add_argument('--kho', default='')
    json_write('lap-phieu-kho', 'Lập phiếu kho NHÁP (JSON như POST /stock-docs)')
    # Báo cáo, chấm công
    sub.add_parser('bao-cao', help='Báo cáo vận hành (không số tiền)')
    sub.add_parser('cham-cong', help='Tổng chấm công tháng').add_argument('--thang', help='YYYY-MM, bỏ trống = tháng này')
    return ap


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def configure(args):
    if not sys.stdin.isatty():
        raise CliError('Lệnh cau-hinh chỉ chạy khi người gõ tay trên Z2 (không nhận khóa qua đường ống hay SSH tự động).')
    key = getpass.getpass('Khóa Dot (tdai_…, gõ sẽ không hiện): ')
    secret = getpass.getpass('Khóa ký yêu cầu (64 ký tự, gõ sẽ không hiện): ')
    path = save_config(key, secret, args.url)
    print(f'Đã lưu ở {path} (chỉ tài khoản {getpass.getuser()} đọc được). Thử: python3 scripts/dot_cli.py quyen')


def main(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ['ssh']:
            # Khóa SSH của Dot bị ép chạy "dot_cli.py ssh": lệnh Dot gửi chỉ được là một trong các lệnh làm việc cố định.
            words = shlex.split(environ.get('SSH_ORIGINAL_COMMAND', ''))
            if not words or words[0] not in WORK_COMMANDS:
                raise CliError('Chỉ nhận các lệnh làm việc: ' + ', '.join(WORK_COMMANDS), code=2)
            args = build_parser(work_only=True).parse_args(words)
            if getattr(args, 'ra', None):
                raise CliError('Qua SSH không lưu tệp trên Z2: bỏ --ra, PDF trả về trong JSON (pdf_base64).', code=2)
            if getattr(args, 'json', '-') != '-':
                # Qua SSH không cho đọc tệp trên Z2 (tránh lộ tệp cấu hình/khóa): nội dung JSON chỉ đi qua stdin.
                raise CliError('Qua SSH chỉ dùng --json - (gửi nội dung qua stdin).', code=2)
        else:
            args = build_parser().parse_args(argv)
        if args.cmd == 'cau-hinh':
            configure(args)
            return 0
        _out(run_work(load_config(), args))
        return 0
    except CliError as exc:
        _out(dict(ok=False, error=(exc.payload or {}).get('error') if isinstance(exc.payload, dict) else None, message=str(exc)))
        return exc.code
    except SystemExit as exc:  # argparse báo sai tham số (chi tiết đã in ở stderr)
        code = exc.code if isinstance(exc.code, int) else 2
        if code:
            _out(dict(ok=False, error='BAD_ARGS', message='Sai lệnh hoặc thiếu tham số. Xem: dot_cli.py tao-phieu-muc -h'))
        return code


if __name__ == '__main__':
    sys.exit(main())
