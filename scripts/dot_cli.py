#!/usr/bin/env python3
"""Công cụ dòng lệnh cho trợ lý Dot gọi cửa /dot/v1 của app (TUẤN 05/12/2026). Hướng dẫn: docs/dot-cli.md.

Dot chạy bên ngoài, đi qua kết nối Windows → Z2 sẵn có (SSH) rồi chạy công cụ này trên Z2. Công cụ chỉ có 2 lệnh làm việc
cố định, tự ký từng yêu cầu theo docs/dot-api.md và gọi app ở http://127.0.0.1:8010 (cổng nội bộ, không mở cổng public):

    dot_cli.py cau-hinh                  nhập ẩn khóa Dot + khóa ký, lưu ngoài repo, chỉ chủ tài khoản đọc được (chỉ người gõ tay)
    dot_cli.py quyen                     xem Dot đang được bật thao tác nào
    dot_cli.py tao-phieu-muc ...         tạo trọn phiếu Mực định kỳ (chống trùng bằng mã yêu cầu)
    dot_cli.py ssh                       dùng trong authorized_keys (command="…"): chỉ nhận 2 lệnh làm việc ở trên

Không đọc database, không đọc deploy/.env, không chạy lệnh nào khác. Không in khóa ra màn hình hay log.
Chỉ dùng thư viện có sẵn của Python.
"""
import argparse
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
import urllib.request
from pathlib import Path

VERSION = 'TD-DOT-1'
DEFAULT_URL = 'http://127.0.0.1:8010'
KEY_PREFIX = 'tdai_'
RETRY_STATUS = (502, 503, 504)
WORK_COMMANDS = ('quyen', 'tao-phieu-muc')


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


def call(cfg, method, path, payload=None, request_id='', retries=3, sleep=time.sleep):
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
            status, raw = SEND(method, cfg['url'] + path, headers, body)
        except (urllib.error.URLError, OSError) as exc:
            last = CliError(f'Không kết nối được app ở {cfg["url"]}: {getattr(exc, "reason", exc)}', code=3)
        else:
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


def request_id_for(body: dict, given: str | None) -> str:
    """Mã chống trùng. Không đưa --ma-yeu-cau thì suy ra từ nội dung phiếu: chạy lại đúng lệnh cũ (thử lại) giữ nguyên mã,
    nên app trả phiếu đã tạo thay vì tạo phiếu thứ hai. Cố ý tạo thêm một phiếu giống hệt: đưa --ma-yeu-cau mới."""
    if given:
        return given
    canon = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return 'dot-cli-' + hashlib.sha256(canon).hexdigest()[:40]


def run_work(cfg, args) -> dict:
    if args.cmd == 'quyen':
        _, data = call(cfg, 'GET', '/dot/v1/quyen')
        return dict(ok=True, quyen=data['quyen'], dang_bat=[q['ten'] for q in data['quyen'] if q['bat']])
    body = ink_body(args)
    rid = request_id_for(body, args.ma_yeu_cau)
    status, data = call(cfg, 'POST', '/dot/v1/muc-dinh-ky', body, request_id=rid)
    return dict(ok=True, ma_yeu_cau=rid, **data)


def build_parser(work_only=False):
    ap = argparse.ArgumentParser(prog='dot_cli.py', description='Công cụ cho trợ lý Dot gọi app Thành Đức (2 lệnh cố định).')
    sub = ap.add_subparsers(dest='cmd', required=True)
    if not work_only:
        p = sub.add_parser('cau-hinh', help='Nhập ẩn khóa Dot + khóa ký (chỉ người gõ tay trên Z2)')
        p.add_argument('--url', default=DEFAULT_URL, help=f'Địa chỉ app (mặc định {DEFAULT_URL})')
        sub.add_parser('ssh', help='Dùng trong authorized_keys: đọc lệnh từ SSH_ORIGINAL_COMMAND, chỉ nhận quyen / tao-phieu-muc')
    sub.add_parser('quyen', help='Xem Dot đang được bật thao tác nào')
    p = sub.add_parser('tao-phieu-muc', help='Tạo trọn phiếu Mực định kỳ (không giao thợ)')
    p.add_argument('--khach', required=True, help='Mã khách, ví dụ KTD-000123')
    p.add_argument('--ngay', required=True, help='Ngày giao YYYY-MM-DD')
    p.add_argument('--ca', required=True, choices=('SANG', 'CHIEU'))
    p.add_argument('--dong', required=True, action='append', type=parse_line, metavar='MA:SL:DON_GIA[:VAT]',
                   help='Mỗi mã một --dong; đơn giá chưa VAT; VAT bỏ trống = mặc định của app')
    p.add_argument('--ghi-chu', default='')
    p.add_argument('--dia-diem', type=int)
    p.add_argument('--serial')
    p.add_argument('--ma-yeu-cau', help='Mã chống trùng tự đặt (8–64 ký tự). Bỏ trống: suy ra từ nội dung phiếu')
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
            # Khóa SSH của Dot bị ép chạy "dot_cli.py ssh": lệnh Dot gửi chỉ được là một trong 2 lệnh làm việc.
            words = shlex.split(environ.get('SSH_ORIGINAL_COMMAND', ''))
            if not words or words[0] not in WORK_COMMANDS:
                raise CliError('Chỉ nhận lệnh: quyen hoặc tao-phieu-muc …', code=2)
            args = build_parser(work_only=True).parse_args(words)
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
