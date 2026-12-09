"""B6 (kế hoạch rà soát 08/12/2026): test trình duyệt thật trên màn điện thoại (390×844, cảm ứng).

Các lỗi lặp lại nhiều lần trước đây (nút vuốt màn thợ, báo thu, trang tràn ngang) chỉ thấy được khi bấm bằng trình duyệt,
test HTML thường không bắt được. Mỗi test đi trọn một luồng như người dùng, vuốt bằng sự kiện cảm ứng thật.
Chạy trong job CI "e2e" (cài playwright + Chromium); máy không có playwright thì tự bỏ qua.
"""
from pathlib import Path

import pytest

from e2e_helpers import chromium, live_server, login, no_side_scroll, phone, swipe  # noqa: F401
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
