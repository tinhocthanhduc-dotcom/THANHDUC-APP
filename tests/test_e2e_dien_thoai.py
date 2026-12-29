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


def test_ban_khach_le_va_hoi_nguon_khach_tren_dien_thoai(db, people, phone):  # noqa: F811
    """Đợt 3 (TUẤN duyệt 29/12/2026): bấm Khách lẻ trên đơn mới, chỉ còn Tại quầy + Trả ngay; bảng soát hỏi nguồn khách một chạm."""
    from sqlalchemy import text
    from app import walk_in
    from app.models import SalesOrder
    from test_stock_reservations import stock
    p = people
    stock(db, p, 5)
    db.execute(text("select setval('ktd_seq', 100)"))
    db.commit()

    login(phone, p['sales'], PASSWORD, '/don-ban/moi')
    no_side_scroll(phone)
    phone.locator('[data-walk-in-pick]').click()
    phone.wait_for_selector('[data-walk-in-note]')
    code = walk_in.code(db)
    assert code and phone.locator('[name=customer_code]').input_value() == code
    # Chỉ còn Tại quầy và Trả ngay bấm được.
    assert phone.locator('label:has(> input[name=fulfillment]):visible').count() == 1
    assert phone.locator('label:has(> input[name=payment_term]):visible').count() == 1
    no_side_scroll(phone)
    phone.screenshot(path='/tmp/kl1.png', full_page=True)
    # Bấm nguồn khách ngay trên form: nút sáng và ô ẩn nhận mã.
    phone.locator('[data-lead-pick] [data-lead-set=GOOGLE_MAPS]').click()
    assert phone.locator('[data-lead-pick] [name=lead_source]').input_value() == 'GOOGLE_MAPS'
    phone.locator('[data-lead-pick] [data-lead-set=GOOGLE_MAPS]').click()
    assert phone.locator('[data-lead-pick] [name=lead_source]').input_value() == ''
    # Thêm một dòng hàng rồi lưu nháp.
    find = phone.locator('[data-browse-q]')
    find.fill('TD-0001')
    phone.wait_for_selector('[data-browse-list] [data-browse-add]')
    phone.locator('[data-browse-list] [data-browse-add]').first.click()
    phone.wait_for_selector('[data-order-lines] [data-order-line]')
    phone.locator('[data-order-wh-all] [data-pick=K58]').click()
    phone.wait_for_timeout(700)
    phone.wait_for_selector('[data-next-primary]:not([disabled])')
    phone.locator('[data-next-primary]').locator('visible=true').first.click()
    sheet = phone.locator('[data-review]')
    assert sheet.is_visible() and 'Khách lẻ' in sheet.inner_text()
    # Khách lẻ: bán nhanh, bảng soát không hỏi nguồn khách.
    assert phone.locator('[data-review-lead]').is_hidden()
    no_side_scroll(phone)
    phone.screenshot(path='/tmp/kl2.png')
    tap(phone, 'Quay lại sửa')
    assert not sheet.is_visible() and db.query(SalesOrder).count() == 0

    # Khách có tên, đơn đầu tiên: bảng soát hỏi nguồn khách, bấm một nút là ghi vào đơn.
    phone.goto('/don-ban/moi?customer_code=KTD-000001')
    assert phone.locator('form[data-order-form]').get_attribute('data-returning') == '0'
    find = phone.locator('[data-browse-q]')
    find.fill('TD-0001')
    phone.wait_for_selector('[data-browse-list] [data-browse-add]')
    phone.locator('[data-browse-list] [data-browse-add]').first.click()
    phone.wait_for_selector('[data-order-lines] [data-order-line]')
    phone.locator('[data-order-wh-all] [data-pick=K58]').click()
    phone.wait_for_timeout(700)
    phone.wait_for_selector('[data-next-primary]:not([disabled])')
    phone.locator('[data-next-primary]').locator('visible=true').first.click()
    assert sheet.is_visible() and phone.locator('[data-review-lead]').is_visible()
    phone.locator('[data-review-lead] [data-lead-set=CUA_HANG]').click()
    assert phone.locator('[data-lead-pick] [name=lead_source]').input_value() == 'CUA_HANG'
    no_side_scroll(phone)
    phone.screenshot(path='/tmp/kl3.png')
    phone.locator('[data-review-ok]').click()
    phone.wait_for_url('**/don-ban/*da_luu=1*')
    db.expire_all()
    order = db.query(SalesOrder).one()
    assert order.customer_code == 'KTD-000001' and order.lead_source == 'CUA_HANG'


def test_khach_si_tu_dien_gia_si_va_chon_nguoi_ban_tren_dien_thoai(db, people, phone):  # noqa: F811
    """Đợt 5 (TUẤN duyệt 29/12/2026): giám đốc lập hộ, bấm tên người bán; khách sỉ thì đơn giá tự lấy giá sỉ của mã hàng."""
    from app import products
    from app.models import Product, SalesOrder
    from app.schemas import ProductPatch
    from test_giam_sua_don_sau_chot import wholesale
    from test_stock_reservations import stock
    p = people
    stock(db, p, 5)
    item = db.get(Product, 'TD-0001')
    products.update(db, p['director'], 'TD-0001', ProductPatch(version=item.version, wholesale_price=150000))
    wholesale(db, p)

    login(phone, p['director'], PASSWORD, '/don-ban/moi?customer_code=KTD-000001')
    no_side_scroll(phone)
    # Ô Người bán: mặc định là người đang lập, bấm tên nhân viên để lập hộ.
    seller = phone.locator(f'[data-seller-pick] label:has(input[value="{p["sales"].id}"])')
    seller.click()
    assert phone.locator('[data-seller-pick] input:checked').input_value() == str(p['sales'].id)
    find = phone.locator('[data-browse-q]')
    find.fill('TD-0001')
    phone.wait_for_selector('[data-browse-list] [data-browse-add][data-wholesale="1"]')
    phone.locator('[data-browse-list] [data-browse-add]').first.click()
    phone.wait_for_selector('[data-order-lines] [data-order-line]')
    line = phone.locator('[data-order-lines] [data-order-line]').first
    assert line.locator('[name=unit_price]').input_value() == '150.000'
    assert 'Giá sỉ' in line.locator('[data-last-price-hint]').inner_text()
    no_side_scroll(phone)
    phone.screenshot(path='/tmp/d5-form.png', full_page=True)
    assert db.query(SalesOrder).count() == 0
