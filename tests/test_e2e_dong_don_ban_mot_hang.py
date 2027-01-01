"""Đơn bán trên máy tính: ô Tặng kèm không đẩy Kho, Tồn, SL, Giá... xuống hàng thứ hai (TUẤN 30/12/2026)."""
import pytest

from e2e_helpers import live_server, login  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401


@pytest.fixture
def desk(chromium, live_server):
    ctx = chromium.new_context(base_url=live_server, viewport={'width': 1920, 'height': 1000})
    page = ctx.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    yield page
    ctx.close()
    assert not errors, errors


def test_dong_hang_nam_mot_hang_tren_may_tinh(db, people, desk):
    from conftest import PASSWORD
    from test_stock_reservations import stock
    p = people
    stock(db, p, 5)
    login(desk, p['sales'], PASSWORD, '/don-ban/moi')
    desk.goto('/don-ban/moi')
    desk.locator('[data-browse-q]').fill('TD-0001')
    desk.wait_for_selector('[data-browse-list] [data-browse-add]')
    desk.locator('[data-browse-list] [data-browse-add]').first.click()
    desk.wait_for_selector('[data-order-lines] [data-order-line]')
    desk.locator('[data-order-wh-all] [data-pick=K58]').click()
    desk.wait_for_timeout(500)
    row = desk.locator('[data-order-lines] [data-order-line]').first
    name = row.locator('[name=description]').bounding_box()
    gift = row.locator('.qline-gift').bounding_box()
    desk.screenshot(path='/tmp/dong-don-ban.png', full_page=True)
    # Tặng kèm nằm ngang hàng với tên, các ô số cùng một hàng với tên.
    assert abs((gift['y'] + gift['height']) - (name['y'] + name['height'])) < 12
    for sel in ('.qline-wh', '[name=qty]', '[name=unit_price]', '.qline-amount'):
        box = row.locator(sel).first.bounding_box()
        assert box['y'] < name['y'] + name['height'], sel
