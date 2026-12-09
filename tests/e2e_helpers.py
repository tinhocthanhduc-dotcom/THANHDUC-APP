"""B6 (kế hoạch rà soát 08/12/2026): chạy app thật trong một luồng + Chromium giả lập điện thoại, cho test luồng trên màn điện thoại.

Không có gói playwright thì các test dùng file này tự bỏ qua (5 phần test thường không cài trình duyệt);
CI có job "e2e" riêng cài playwright + Chromium rồi chạy tests/test_e2e_*.py.
"""
import os
import socket
import threading
import time

import pytest

sync_api = pytest.importorskip('playwright.sync_api')
uvicorn = pytest.importorskip('uvicorn')

from app.main import app  # noqa: E402

PHONE = dict(viewport={'width': 390, 'height': 844}, device_scale_factor=1, is_mobile=True, has_touch=True,
             user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
             locale='vi-VN')


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@pytest.fixture
def live_server(engine):
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, 'Không khởi động được app để test trình duyệt'
    yield f'http://127.0.0.1:{port}'
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope='session')
def chromium():
    with sync_api.sync_playwright() as pw:
        exe = os.environ.get('TD_E2E_CHROMIUM')
        browser = pw.chromium.launch(**({'executable_path': exe} if exe else {}))
        yield browser
        browser.close()


@pytest.fixture
def phone(chromium, live_server):
    """Trang mới cỡ iPhone (390×844, cảm ứng). Lỗi JavaScript trên trang làm test hỏng."""
    ctx = chromium.new_context(base_url=live_server, **PHONE)
    page = ctx.new_page()
    page.set_default_timeout(8000)
    page.js_errors = []
    page.on('pageerror', lambda e: page.js_errors.append(str(e)))
    yield page
    ctx.close()
    assert not page.js_errors, page.js_errors


def login(page, user, password, next_url='/'):
    page.goto('/dang-nhap?next=' + next_url)
    page.fill('input[name=username]', user.username)
    page.fill('input[name=password]', password)
    page.click('form button.primary')
    page.wait_for_load_state()


def no_side_scroll(page) -> None:
    """Màn điện thoại không được tràn ngang (lỗi hay gặp: bảng, nút dài đẩy trang rộng hơn màn hình)."""
    wide = page.evaluate('''() => {
        const w = document.documentElement.clientWidth;
        if (document.documentElement.scrollWidth <= w + 1) return null;
        const bad = [...document.querySelectorAll('body *')].filter(e => {
            const r = e.getBoundingClientRect(); return r.width && r.right > w + 1 && getComputedStyle(e).position !== 'fixed';
        }).slice(0, 3).map(e => e.tagName.toLowerCase() + (e.className ? '.' + String(e.className).split(' ').join('.') : ''));
        return {scroll: document.documentElement.scrollWidth, width: w, bad};
    }''')
    assert wide is None, f'{page.url} tràn ngang: {wide}'


def swipe(page, selector: str, until: float = 1.0) -> None:
    """Vuốt nút "Vuốt để…" bằng sự kiện cảm ứng thật của Chromium (CDP), như ngón tay trên iPhone. until<1: buông tay giữa chừng."""
    handle = page.locator(selector).locator('visible=true').first
    handle.scroll_into_view_if_needed()
    box = handle.bounding_box()
    assert box, f'Không thấy nút vuốt {selector}'
    y = box['y'] + box['height'] / 2
    x0 = box['x'] + 10
    x1 = x0 + (box['width'] - 14) * until
    cdp = page.context.new_cdp_session(page)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x0, 'y': y}]})
    steps = 12
    for i in range(1, steps + 1):
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x0 + (x1 - x0) * i / steps, 'y': y}]})
        time.sleep(0.02)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
    cdp.detach()
