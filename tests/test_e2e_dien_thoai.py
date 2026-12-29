"""B6 (kế hoạch rà soát 08/12/2026): test trình duyệt thật trên màn điện thoại (390×844, cảm ứng).

Các lỗi lặp lại nhiều lần trước đây (nút vuốt màn thợ, báo thu, trang tràn ngang) chỉ thấy được khi bấm bằng trình duyệt,
test HTML thường không bắt được. Mỗi test đi trọn một luồng như người dùng, vuốt bằng sự kiện cảm ứng thật.
Chạy trong job CI "e2e" (cài playwright + Chromium); máy không có playwright thì tự bỏ qua.
"""
from pathlib import Path

import pytest

from e2e_helpers import live_server, login, no_side_scroll, phone, swipe  # noqa: F401
from test_my_work import people, purchase_people, ticket  # noqa: F401
from conftest import PASSWORD
from app.models import SalesReceipt, ServiceTicket


@pytest.fixture
def photo(tmp_path) -> Path:
    from PIL import Image
    path = tmp_path / 'nghiem-thu.jpg'
    Image.new('RGB', (64, 48), (200, 60, 60)).save(path)
    return path


def tap(page, text):
    page.get_by_text(text, exact=True).locator('visible=true').first.click()


def button(page, name):
    page.get_by_role('button', name=name).locator('visible=true').first.click()
    page.wait_for_load_state()


def test_tho_sua_xong_vuot_hoan_thanh_roi_ke_toan_xac_nhan(db, people, configured_finance, phone, photo):  # noqa: F811
    p = people
    t = ticket(db, p, 'DA_GIAO')

    # Thợ: nhận việc → hẹn chiều nay → đã đến khách.
    login(phone, p['technician'], PASSWORD, '/tho')
    assert phone.url.endswith('/tho')
    no_side_scroll(phone)
    tap(phone, 'Nhận việc')
    phone.wait_for_load_state()
    phone.goto(f'/tho/phieu/{t.id}')
    tap(phone, 'Chiều nay')
    button(phone, 'Hẹn khách')
    button(phone, 'Đã đến khách')
    no_side_scroll(phone)

    # Báo cáo + ảnh + tiền; chưa đủ thì danh sách "Trước khi hoàn thành" còn dấu ✗.
    assert '✗ Có ảnh nghiệm thu' in phone.inner_text('main')
    tap(phone, '✓ Đã sửa xong')
    phone.locator('input[type=file][data-tech-camera]').first.set_input_files(str(photo))
    phone.get_by_text('✕ Xóa').locator('visible=true').first.wait_for()
    phone.fill('input[name=customer_amount]', '350000')
    assert phone.input_value('input[name=customer_amount]') == '350.000'
    tap(phone, 'Thu đủ')
    tap(phone, 'Tiền mặt')
    tap(phone, '1 tháng')
    assert '✗' not in phone.locator('main').inner_text().split('Trước khi hoàn thành')[-1].split('Lịch sử')[0]
    swipe(phone, '[data-swipe]')
    phone.wait_for_url('**/tho*', wait_until='load')
    phone.get_by_text('Bạn không có việc đang mở.').wait_for()

    db.expire_all()
    done = db.get(ServiceTicket, t.id)
    assert done.status in ('HOAN_THANH', 'DA_DONG') and done.warranty_months == 1
    receipt = db.query(SalesReceipt).one()
    assert (receipt.status, receipt.amount, receipt.method) == ('CHO_XAC_NHAN', 350000, 'TIEN_MAT')

    # Kế toán trên điện thoại: chọn người đang giữ tiền → đếm → xác nhận.
    phone.context.clear_cookies()
    login(phone, p['finance'], PASSWORD, '/bao-thu')
    no_side_scroll(phone)
    tap(phone, p['technician'].full_name)
    ok = phone.get_by_role('button', name='Xác nhận').locator('visible=true').first
    phone.locator('input[name=counted_amount]').locator('visible=true').first.fill('340000')
    assert ok.is_disabled(), 'Đếm thiếu tiền mà nút Xác nhận vẫn bấm được'
    phone.locator('input[name=counted_amount]').locator('visible=true').first.fill('350000')
    phone.get_by_role('button', name='Xác nhận').locator('visible=true').first.click()
    phone.wait_for_load_state()
    db.expire_all()
    assert db.query(SalesReceipt).one().status == 'DA_XAC_NHAN'
    no_side_scroll(phone)


def test_vuot_nua_chung_khong_hoan_thanh(db, people, phone, photo):  # noqa: F811
    """Vuốt chưa tới cuối rồi buông tay thì không gửi (chống bấm nhầm)."""
    p = people
    t = ticket(db, p, 'DANG_LAM')
    login(phone, p['technician'], PASSWORD, f'/tho/phieu/{t.id}')
    tap(phone, '✓ Đã sửa xong')
    phone.locator('input[type=file][data-tech-camera]').first.set_input_files(str(photo))
    phone.get_by_text('✕ Xóa').locator('visible=true').first.wait_for()
    phone.fill('input[name=customer_amount]', '200000')
    tap(phone, 'Thu đủ')
    tap(phone, 'Tiền mặt')
    swipe(phone, '[data-swipe]', until=0.4)
    phone.wait_for_timeout(1200)
    db.expire_all()
    assert db.get(ServiceTicket, t.id).status == 'DANG_LAM'
    assert phone.url.endswith(f'/tho/phieu/{t.id}')


PAGES = {
    'technician': ['/tho', '/hang-toi-giu', '/tien-toi-giu', '/thiet-bi', '/tra-gia', '/viec-cua-toi'],
    'dispatcher': ['/viec-cua-toi', '/dieu-phoi', '/dich-vu', '/dich-vu/moi', '/kiem-tra-may', '/khach-hang'],
    'warehouse': ['/ton-kho', '/hang-hoa'],
    'finance': ['/bao-thu', '/cong-no-khach-hang', '/thu-chi', '/chot-so'],
    'sales': ['/don-ban', '/cac-bao-gia', '/khach-hang/don-dep'],
    'director': ['/', '/cho-anh-duyet'],
}


@pytest.mark.parametrize('role', list(PAGES))
def test_man_chinh_khong_tran_ngang_tren_dien_thoai(db, people, phone, role):  # noqa: F811
    p = people
    ticket(db, p, 'DA_HEN')
    ticket(db, p, 'MOI', priority='KHAN')
    login(phone, p[role], PASSWORD, '/')
    for path in PAGES[role]:
        r = phone.goto(path)
        assert r.status == 200, f'{path}: {r.status}'
        no_side_scroll(phone)


def test_mua_lai_roi_chot_va_giao_luon_tren_dien_thoai(db, people, phone):  # noqa: F811
    """Đợt 1 bán nhanh cho khách quen (TUẤN duyệt 29/12/2026): Mua lại từ đơn cũ, bấm chip sửa giá và đổi kho, rồi Chốt và giao luôn."""
    from app import sales_orders
    from app.models import Product, SalesDelivery, SalesOrder, StockBalance
    from app.schemas import SalesDeliverNow
    from test_counter_sales import credit, draft
    from test_stock_reservations import stock
    p = people
    stock(db, p, 2)
    stock(db, p, 6, warehouse='K145')
    credit(db, p)
    old = draft(db, p, payment_term='CONG_NO', due_days=15)
    sales_orders.deliver_now(db, p['sales'], old.id, SalesDeliverNow(version=old.version))
    db.get(Product, 'TD-0001').sale_price = 300000
    db.commit()

    login(phone, p['sales'], PASSWORD, f'/don-ban/{old.id}')
    no_side_scroll(phone)
    button(phone, 'Mua lại')
    assert phone.locator('[data-reorder-box]').is_visible()
    assert phone.locator('[data-reorder-price]').count() == 1 and phone.locator('[data-reorder-stock]').count() == 1
    no_side_scroll(phone)
    # Khung công nợ: đang nợ 500.000 + đơn này 500.000.
    assert phone.locator('[data-debt-after]').inner_text().startswith('1.000.000')
    tap(phone, 'Dùng 300.000')
    tap(phone, 'Đổi sang K145')
    assert phone.locator('[data-reorder-stock]').count() == 0
    assert phone.locator('[data-debt-after]').inner_text().startswith('1.100.000')
    no_side_scroll(phone)
    # Đợt 2: bấm chốt hiện bảng soát trước; sửa số lượng lệch nhiều thì bảng tô điểm khác thường.
    phone.get_by_role('button', name='Chốt và giao luôn').locator('visible=true').first.click()
    sheet = phone.locator('[data-review]')
    assert sheet.is_visible() and 'K145' in sheet.inner_text() and '600.000' in sheet.inner_text()
    assert phone.locator('[data-review-flags]').is_hidden()
    no_side_scroll(phone)
    tap(phone, 'Quay lại sửa')
    assert not sheet.is_visible() and 'deliver-now' not in phone.url
    phone.locator('[data-order-lines] [name=qty]').first.fill('6')
    phone.locator('[data-order-lines] [name=qty]').first.blur()
    phone.wait_for_timeout(700)  # chờ kiểm tra điều kiện chạy lại rồi nút chính bật lên
    phone.wait_for_selector('[data-next-primary]:not([disabled])')
    phone.get_by_role('button', name='Chốt và giao luôn').locator('visible=true').first.click()
    assert 'lần trước mua 2' in sheet.inner_text() and phone.locator('[data-review-flags]').is_visible()
    tap(phone, 'Quay lại sửa')
    phone.locator('[data-order-lines] [name=qty]').first.fill('2')
    phone.locator('[data-order-lines] [name=qty]').first.blur()
    phone.wait_for_timeout(700)  # chờ kiểm tra điều kiện chạy lại rồi nút chính bật lên
    phone.wait_for_selector('[data-next-primary]:not([disabled])')
    phone.get_by_role('button', name='Chốt và giao luôn').locator('visible=true').first.click()
    phone.locator('[data-review-ok]').click()
    phone.wait_for_load_state()
    assert 'xong=deliver-now' in phone.url
    assert phone.locator('[data-print-first]').is_visible()
    no_side_scroll(phone)
    db.expire_all()
    new = db.query(SalesOrder).order_by(SalesOrder.id.desc()).first()
    assert new.status == 'DA_GIAO' and new.total == 600000 and new.receivable == 600000
    assert db.query(SalesDelivery).count() == 2 and db.query(SalesReceipt).count() == 0
    assert db.get(StockBalance, ('K145', 'TD-0001')).qty == 4 and db.get(StockBalance, ('K58', 'TD-0001')).qty == 0
