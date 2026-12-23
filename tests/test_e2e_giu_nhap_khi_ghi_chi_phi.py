"""TUẤN 23/12/2026: thợ đang làm phiếu, vào Việc khác ghi Chi phí phát sinh rồi quay lại thì mất số đã nhập và ảnh.

Nguyên nhân: Lưu chi phí tải lại cả trang; nháp báo cáo chỉ tự lưu sau 1,5 giây ngừng gõ (gõ ô chi phí cũng dời giờ lưu),
ảnh đang tải lên bị ngắt, ảnh giao hàng đã chọn ở màn giao đơn mất hẳn.
Nay Lưu/Xóa chi phí gửi ngầm, chỉ thay khung chi phí; các form khác tải lại trang thì lưu nháp + chờ ảnh tải xong trước.
"""
from e2e_helpers import live_server, login, phone  # noqa: F401
from test_e2e_dien_thoai import photo, tap  # noqa: F401
from test_my_work import people, purchase_people, ticket  # noqa: F401
from conftest import PASSWORD
from app.models import ServiceDraft, ServiceExpense


def _expense(page, form, description, amount):
    page.fill(f'{form} input[name=description]', description)
    page.fill(f'{form} input[name=amount]', amount)
    page.locator(f'{form} button').click()  # bấm ngay, không chờ nháp tự lưu


def open_expense(page):
    if not page.evaluate('document.getElementById("viec-khac").open'):
        page.click('a[href="#viec-khac"]')
    if not page.evaluate('document.getElementById("them-chi-phi").open'):
        page.locator('#them-chi-phi summary').click()


def test_ghi_chi_phi_khong_mat_so_va_anh_tren_phieu(db, people, phone, photo):  # noqa: F811
    p = people
    t = ticket(db, p, 'DANG_LAM')
    login(phone, p['technician'], PASSWORD, f'/tho/phieu/{t.id}')
    phone.goto(f'/tho/phieu/{t.id}')
    tap(phone, '✓ Đã sửa xong')
    phone.locator('input[type=file][data-tech-camera]').first.set_input_files(str(photo))
    phone.get_by_text('✕ Xóa').locator('visible=true').first.wait_for()
    phone.fill('input[name=customer_amount]', '350000')
    tap(phone, 'Thu đủ')
    phone.evaluate('window.__chuaTaiLai = 1')

    open_expense(phone)
    _expense(phone, '#service-expense', 'Cảm biến giấy', '50000')
    phone.get_by_text('Đã lưu chi phí').wait_for()

    assert phone.evaluate('window.__chuaTaiLai') == 1, 'Lưu chi phí không được tải lại trang'
    assert phone.input_value('input[name=customer_amount]') == '350.000'
    assert phone.locator('input[name=collection_mode][value=FULL]').is_checked()
    assert phone.locator('[data-saved-photo]').count() == 1
    assert 'Cảm biến giấy' in phone.inner_text('#tho-chi-phi-list')
    # Lưu xong khung Việc khác (phủ kín màn hình) đóng lại, thợ thấy lại phiếu.
    assert not phone.evaluate('document.getElementById("viec-khac").open')
    # Form chi phí làm mới (mã gửi mới, ô trống) để ghi được khoản thứ hai.
    open_expense(phone)
    assert phone.input_value('#service-expense input[name=description]') == ''
    _expense(phone, '#service-expense', 'Gửi xe', '5000')
    phone.locator('#tho-chi-phi-list li', has_text='Gửi xe').wait_for()
    db.expire_all()
    assert sorted(e.description for e in db.query(ServiceExpense).filter_by(ticket_id=t.id)) == ['Cảm biến giấy', 'Gửi xe']

    open_expense(phone)
    # Thiếu số tiền: máy chủ báo lỗi, form giữ chữ vừa gõ, trang vẫn không tải lại.
    phone.fill('#service-expense input[name=description]', 'Dây cáp')
    phone.locator('#service-expense input[name=amount]').evaluate('el => el.removeAttribute("required")')
    phone.locator('#service-expense button').click()
    phone.locator('.toast.bad').wait_for()
    assert phone.input_value('#service-expense input[name=description]') == 'Dây cáp'
    assert phone.evaluate('window.__chuaTaiLai') == 1

    # Xóa khoản chờ duyệt cũng không tải lại trang.
    phone.evaluate('document.getElementById("viec-khac").open = false')
    row = phone.locator('#tho-chi-phi-list li', has_text='Gửi xe')
    row.get_by_role('button', name='Xóa').click()
    phone.get_by_text('Đã xóa khoản chi phí').wait_for()
    assert 'Gửi xe' not in phone.inner_text('#tho-chi-phi-list')
    assert phone.input_value('input[name=customer_amount]') == '350.000'
    assert phone.evaluate('window.__chuaTaiLai') == 1


def test_form_tai_lai_trang_luu_nhap_truoc(db, people, phone):  # noqa: F811
    p = people
    t = ticket(db, p, 'DANG_LAM')
    login(phone, p['technician'], PASSWORD, f'/tho/phieu/{t.id}')
    phone.goto(f'/tho/phieu/{t.id}')
    phone.fill('input[name=customer_amount]', '420000')
    # Gửi ngay Tạm dừng (chưa tới 1,5 giây tự lưu): nháp phải được lưu trước khi trang tải lại.
    phone.click('a[href="#viec-khac"]')
    phone.locator('#viec-khac summary', has_text='Tạm dừng').click()
    phone.locator('#service-TAM_DUNG label.chip').first.click()
    phone.locator('#service-TAM_DUNG button:not([type=button])').click()
    phone.wait_for_url('**da_luu=1**', wait_until='load')
    db.expire_all()
    draft = db.get(ServiceDraft, (t.id, p['technician'].id))
    assert draft and draft.data.get('customer_amount') == '420.000'
    from app.models import ServiceTicket
    assert db.get(ServiceTicket, t.id).status == 'TAM_DUNG'
