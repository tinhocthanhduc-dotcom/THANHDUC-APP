"""PDF báo giá chính thức (TUẤN 05/12/2026): đúng mẫu A4 của app (bao_gia_in.jinja trong khung in_khung.jinja).

Không có mẫu riêng cho PDF: lấy đúng trang in nhân viên đang dùng, rồi cho Chromium chạy chế độ in (giống bấm
"In / Lưu PDF" trên trình duyệt) để ra tệp PDF. Chỉ xuất báo giá đã phát hành (Đã gửi / Chấp nhận), nên không có
dấu "BẢN NHÁP".

An toàn: CSS, logo nhúng thẳng vào trang; Chromium chạy trong thư mục tạm, không mở được địa chỉ nào ngoài font chữ
Google (fonts.googleapis.com, fonts.gstatic.com) như trang in thường. Tệp trả trực tiếp cho người gọi, không lưu, không
tạo link tải.
"""
import base64
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .errors import BusinessError

PUBLISHED = ('DA_GUI', 'CHAP_NHAN')
STATIC = Path(__file__).parent / 'web' / 'static'
BROWSERS = ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable')
TIMEOUT = 45
_ASSET = re.compile(r'(href|src)="/static/([A-Za-z0-9_./-]+?)(?:\?[^"]*)?"')
_STYLESHEET = re.compile(r'<link rel="stylesheet" href="/static/([A-Za-z0-9_./-]+?)(?:\?[^"]*)?">')


def browser() -> str | None:
    """Đường dẫn Chromium: TD_PDF_BROWSER nếu có, không thì tìm trong PATH."""
    path = os.environ.get('TD_PDF_BROWSER', '').strip()
    if path:
        return path if os.path.exists(path) else None
    return next((p for p in (shutil.which(b) for b in BROWSERS) if p), None)


def _static(name: str) -> Path:
    path = (STATIC / name).resolve()
    if STATIC.resolve() not in path.parents or not path.is_file():
        raise BusinessError('PDF_ASSET', 'Mẫu in thiếu tệp ' + name, status=500)
    return path


def inline_assets(html: str) -> str:
    """CSS và ảnh của khung in nhúng thẳng vào trang để Chromium không phải đọc tệp hay gọi mạng."""
    html = _STYLESHEET.sub(lambda m: '<style>' + _static(m.group(1)).read_text(encoding='utf-8') + '</style>', html)

    def data_uri(m):
        path = _static(m.group(2))
        mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        return f'{m.group(1)}="data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"'
    return _ASSET.sub(data_uri, html)


def render_html(session, quote) -> str:
    if quote.status not in PUBLISHED:
        raise BusinessError('QUOTE_NOT_PUBLISHED', 'Chỉ xuất PDF báo giá đã phát hành (Đã gửi hoặc Chấp nhận).', status=409)
    from .web import templates
    from .web.quotes import print_context
    from .config import DEFAULT_VAT_RATE
    ctx = dict(print_context(session, quote), back=None, default_vat_rate=DEFAULT_VAT_RATE)
    if ctx['watermark']:  # phòng xa: báo giá đã phát hành không bao giờ có dấu
        raise BusinessError('QUOTE_NOT_PUBLISHED', 'Báo giá chưa phát hành.', status=409)
    return inline_assets(templates.env.get_template('bao_gia_in.jinja').render(ctx))


def html_to_pdf(html: str) -> bytes:
    exe = browser()
    if not exe:
        raise BusinessError('PDF_UNAVAILABLE', 'Máy chủ chưa cài Chromium để xuất PDF.', status=503)
    with tempfile.TemporaryDirectory(prefix='td-pdf-') as tmp:
        src, out = Path(tmp) / 'bao-gia.html', Path(tmp) / 'bao-gia.pdf'
        src.write_text(html, encoding='utf-8')
        cmd = [exe, '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', '--no-first-run',
               '--disable-extensions', '--disable-background-networking', '--disable-sync', '--mute-audio',
               f'--user-data-dir={tmp}/profile', '--no-pdf-header-footer', '--virtual-time-budget=5000',
               # Chỉ cho phép tải font chữ Google như trang in thường; mọi địa chỉ khác không phân giải được.
               '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE fonts.googleapis.com, EXCLUDE fonts.gstatic.com',
               f'--print-to-pdf={out}', src.as_uri()]
        try:
            subprocess.run(cmd, cwd=tmp, timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, HOME=tmp))
        except subprocess.TimeoutExpired:
            raise BusinessError('PDF_FAILED', 'Xuất PDF quá lâu, thử lại sau.', status=503)
        data = out.read_bytes() if out.exists() else b''
    if not data.startswith(b'%PDF'):
        raise BusinessError('PDF_FAILED', 'Không xuất được PDF, thử lại sau.', status=503)
    return data


def render_pdf(session, quote) -> bytes:
    return html_to_pdf(render_html(session, quote))


def filename(quote) -> str:
    return 'BaoGia-' + re.sub(r'[^A-Za-z0-9_-]+', '-', quote.number) + '.pdf'
