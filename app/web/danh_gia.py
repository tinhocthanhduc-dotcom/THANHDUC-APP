"""Trang /danh-gia (TUẤN 17/12/2026 "làm thêm"): khách bấm nút đánh giá trong tin ZNS hỏi thăm.

Viết đánh giá Google Maps bắt buộc đăng nhập Google. Trong trình duyệt riêng của Zalo (nhất là iPhone) khách thường chưa đăng
nhập nên gặp màn hình Đăng nhập. Trang này: mở trong Zalo → hướng dẫn bấm ⋯ › Mở bằng trình duyệt (Safari/Chrome đã đăng nhập
Google sẵn), kèm nút đi tiếp; mở ngoài Zalo → chuyển thẳng tới trang viết đánh giá. Không đăng nhập, không ghi dữ liệu khách.
"""
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from ..config import get_settings
from ..repair_quotes import link_settings
from . import render

public_router = APIRouter(include_in_schema=False)
GOOGLE_HOSTS = ('g.page', 'google.com', 'goo.gl', 'maps.app.goo.gl', 'search.google.com', 'www.google.com', 'maps.google.com')


def review_url() -> str:
    """Link Google đã cài; chỉ nhận https tới tên miền Google (khỏi biến trang thành chỗ chuyển hướng tùy ý)."""
    url = get_settings().google_review_url.strip()
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if parts.scheme != 'https' or not any(host == h or host.endswith('.' + h) for h in GOOGLE_HOSTS):
        return ''
    return url


def in_zalo(request: Request) -> bool:
    return 'zalo' in request.headers.get('user-agent', '').lower()


def _headers(resp):
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


@public_router.get('/danh-gia')
def review(request: Request):
    url = review_url()
    if url and not in_zalo(request):
        return _headers(RedirectResponse(url, status_code=302))
    ua = request.headers.get('user-agent', '').lower()
    ios = any(k in ua for k in ('iphone', 'ipad', 'ipod'))
    return _headers(render(request, 'danh_gia.jinja', url=url, ios=ios, co=link_settings(), status=200 if url else 503))
