"""Nút vuốt (ui.js bindSwipe) trên trang mẫu tối giản, cảm ứng thật của Chromium.

Lỗi TUẤN 09/12/2026 "nút vuốt đôi khi bị đứng": vuốt xong (Đang gửi…) rồi tắt màn hình / mở Zalo, quay lại thì
thanh vuốt về đầu, xám, chạm vào chỉ báo "Còn thiếu…" dù không thiếu gì; phải tải lại trang mới vuốt được.
Nguyên nhân: quay lại trang (visibilitychange) xóa trạng thái "Đang gửi…" và cả hẹn giờ mở khóa 60 giây,
nhưng khóa chống bấm lại của base.jinja (form.dataset.submitting + nút disabled) vẫn còn mãi.

Không cần database: trang mẫu dựng bằng page.route, form gửi vào iframe ẩn để trang không chuyển (như mạng mất giữa chừng).
"""
import re
from pathlib import Path

import pytest

from e2e_helpers import PHONE, swipe

ROOT = Path(__file__).resolve().parents[1]
UI = (ROOT / 'app' / 'web' / 'static' / 'ui.js').read_text()
BASE = (ROOT / 'app' / 'web' / 'templates' / 'base.jinja').read_text()
# Khóa chống bấm lại thật của base.jinja (đoạn "Chặn bấm lại ở trình duyệt"), không chép tay để khỏi lệch.
GUARD = re.search(r"(document\.addEventListener\('submit', function\(event\) \{\n  var form = event\.target;.*?\n\}\);)", BASE, re.S).group(1)

PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>.swipe{position:relative}.swipe>button{width:100%;min-height:64px;padding-left:68px}
.swipe-knob{position:absolute;left:6px;top:6px;width:52px;height:52px;transform:translateX(var(--x,0px))}
.swipe.swipe-on{touch-action:pan-y}.swipe.swipe-on>button{pointer-events:none}.swipe.swipe-drag{touch-action:none}</style></head>
<body><div class="toast-stack" data-toast-stack></div><main style="padding:16px">
<iframe name="sink" hidden></iframe>
<form id="f" method="post" action="/gui" target="sink"><input type="hidden" name="form_key" value="k1">
<div class="swipe" data-swipe data-tone="ok"><button type="submit">Vuốt để Hoàn thành</button></div></form></main>
<script>GUARD</script><script src="/ui.js"></script></body></html>""".replace('GUARD', GUARD)


@pytest.fixture
def page(chromium):
    ctx = chromium.new_context(**PHONE)
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    errors, posts = [], []
    pg.on('pageerror', lambda e: errors.append(str(e)))

    def handle(route):
        url = route.request.url
        if url.endswith('/ui.js'):
            route.fulfill(body=UI, content_type='application/javascript; charset=utf-8')
        elif url.endswith('/gui'):
            posts.append(route.request.post_data)
            route.fulfill(body='', content_type='text/html')  # vào iframe: trang chính đứng yên như mất mạng
        else:
            route.fulfill(body=PAGE, content_type='text/html; charset=utf-8')
    pg.route('http://vuot.test/**', handle)
    pg.goto('http://vuot.test/')
    pg.wait_for_selector('.swipe-knob')
    pg.posts = posts
    yield pg
    ctx.close()
    assert not errors, errors


def state(pg):
    return pg.evaluate('''() => { const b = document.querySelector('.swipe'), btn = b.querySelector('button');
      return {busy: b.classList.contains('swipe-busy'), locked: b.classList.contains('swipe-locked'), disabled: btn.disabled,
              submitting: !!btn.form.dataset.submitting, text: btn.textContent.trim()}; }''')


def sent(pg, n):
    for _ in range(50):
        if len(pg.posts) >= n:
            break
        pg.wait_for_timeout(100)
    assert len(pg.posts) == n, pg.posts


def come_back(pg):
    """Tắt màn hình / sang Zalo rồi quay lại trang."""
    pg.evaluate('''() => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
      document.dispatchEvent(new Event('visibilitychange'));
      Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
      document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus')); }''')


def test_vuot_gui_roi_quay_lai_trang_khong_bi_khoa_mai(page):
    swipe(page, '.swipe')
    page.wait_for_function("document.querySelector('.swipe').classList.contains('swipe-busy')")
    sent(page, 1)
    come_back(page)
    # Ngay khi quay lại: vẫn báo đang gửi (có thể trang mới sắp mở), không tự thả về đầu thanh rồi khóa xám.
    s = state(page)
    assert s['busy'] and s['text'] == 'Đang gửi…', s
    # Vài giây sau vẫn ở trang này = lần gửi trước bị mất: mở khóa cho vuốt lại, không phải tải lại trang.
    page.wait_for_function("!document.querySelector('.swipe').classList.contains('swipe-busy')", timeout=12000)
    s = state(page)
    assert not s['locked'] and not s['disabled'] and not s['submitting'] and 'Vuốt để Hoàn thành' in s['text'], s
    assert page.locator('[data-toast-stack]').inner_text().count('Vuốt lại') >= 1
    swipe(page, '.swipe')
    page.wait_for_function("document.querySelector('.swipe').classList.contains('swipe-busy')")
    sent(page, 2)  # máy chủ chặn trùng bằng form_key nếu lần đầu thật ra đã tới


def test_quay_lai_khi_khong_gui_gi_van_vuot_binh_thuong(page):
    swipe(page, '.swipe', until=0.4)
    come_back(page)
    s = state(page)
    assert not s['busy'] and not s['locked'] and not s['disabled'], s
    swipe(page, '.swipe')
    page.wait_for_function("document.querySelector('.swipe').classList.contains('swipe-busy')")
    sent(page, 1)


def test_thanh_bi_khoa_vuot_thi_bao_ly_do_ngay_tren_thanh(page):
    """TUẤN 10/12 "vuốt qua mà nút đứng yên không phản ứng gì": lý do khóa chỉ hiện ở thông báo trên đầu màn hình."""
    page.evaluate('''() => { const b = document.querySelector('.swipe'); b.dataset.why = 'Còn thiếu ảnh sau khi sửa';
      b.querySelector('button').disabled = true; }''')
    page.wait_for_function("document.querySelector('.swipe').classList.contains('swipe-locked')")
    swipe(page, '.swipe')
    s = state(page)
    assert s['text'] == 'Còn thiếu ảnh sau khi sửa' and not s['busy'], s
    assert page.evaluate("document.querySelector('.swipe').classList.contains('swipe-why')")
    sent(page, 0)
    # Vài giây sau thanh trở lại chữ cũ.
    page.wait_for_function("document.querySelector('.swipe button').textContent.trim() === 'Vuốt để Hoàn thành'", timeout=6000)


def test_vuot_khong_thanh_noi_ro_vi_sao_tren_thanh(page):
    """TUẤN 10/12 "nút xanh nhưng vẫn không vuốt sang được": trước đây nút tròn lặng lẽ bật về."""
    swipe(page, '.swipe', until=0.5)
    assert state(page)['text'] == 'Vuốt hết sang phải mới xác nhận'
    # Kéo dọc (cuộn trang) thì nhắc vuốt ngang.
    box = page.locator('.swipe').bounding_box()
    x, y = box['x'] + 30, box['y'] + box['height'] / 2
    cdp = page.context.new_cdp_session(page)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
    for i in range(1, 6):
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x + i, 'y': y - 8 * i}]})
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
    cdp.detach()
    assert state(page)['text'] == 'Vuốt ngang sang phải, đừng kéo lên xuống'
    sent(page, 0)
    page.wait_for_function("document.querySelector('.swipe button').textContent.trim() === 'Vuốt để Hoàn thành'", timeout=6000)
    swipe(page, '.swipe')
    sent(page, 1)


def test_cham_roi_xuong_phan_tu_khac_van_vuot_duoc(page):
    """TUẤN 17/12 (giao DB-26-00418, iPhone): nút tròn xanh, vuốt không qua, thanh không báo gì. Safari iPhone có lúc
    giao chạm ở khung cố định đáy màn hình cho phần trang phía sau. Giả lập: một lớp trong suốt phủ lên thanh vuốt."""
    page.evaluate('''() => { const r = document.querySelector('.swipe').getBoundingClientRect(), d = document.createElement('div');
      d.id = 'phu'; d.style.cssText = `position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;z-index:99`;
      d.addEventListener('click', () => { window.phuClicked = true; }); document.body.appendChild(d); }''')
    assert page.evaluate('''() => { const r = document.querySelector('.swipe').getBoundingClientRect();
      return document.elementFromPoint(r.left + 30, r.top + r.height / 2).id; }''') == 'phu'
    swipe(page, '.swipe')
    page.wait_for_function("document.querySelector('.swipe').classList.contains('swipe-busy')")
    sent(page, 1)
    assert not page.evaluate('window.phuClicked || false')
