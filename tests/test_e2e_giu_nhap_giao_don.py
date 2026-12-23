"""TUẤN 23/12/2026: màn thợ giao đơn — ghi Chi phí phát sinh không làm mất số giao, tiền thu, ảnh giao hàng đã chọn."""
from e2e_helpers import live_server, login, phone  # noqa: F401
from test_e2e_dien_thoai import photo  # noqa: F401
from test_technician_deliveries import setup, assigned, move  # noqa: F401
from test_stock_reservations import people, purchase_people  # noqa: F401
from conftest import PASSWORD
from app.models import ServiceExpense


def test_ghi_chi_phi_giao_don_giu_anh_va_so(db, setup, phone, photo):  # noqa: F811
    p = setup
    o = assigned(db, p)
    move(db, p, o, 4)
    login(phone, p['technician'], PASSWORD, f'/giao-don/{o.id}?return_to=tho')
    phone.goto(f'/giao-don/{o.id}?return_to=tho')
    phone.fill('input[name=receiver_name]', 'Chị Lan')
    phone.locator('#giao-xong input[type=file]').first.set_input_files(str(photo))
    phone.evaluate('window.__chuaTaiLai = 1')
    files_before = phone.locator('#giao-xong input[type=file]').first.evaluate('el => el.files.length')
    assert files_before >= 1
    phone.locator('#chi-phi-phat-sinh summary').click()
    phone.fill('#delivery-expense input[name=description]', 'Phí gửi xe')
    phone.fill('#delivery-expense input[name=amount]', '10000')
    phone.locator('#delivery-expense button').click()
    phone.get_by_text('Đã lưu chi phí').wait_for()
    assert phone.evaluate('window.__chuaTaiLai') == 1
    assert phone.input_value('input[name=receiver_name]') == 'Chị Lan'
    assert phone.locator('#giao-xong input[type=file]').first.evaluate('el => el.files.length') == files_before
    assert phone.evaluate('document.getElementById("chi-phi-phat-sinh").open')
    assert 'Phí gửi xe' in phone.inner_text('#chi-phi-phat-sinh')
    db.expire_all()
    assert [e.description for e in db.query(ServiceExpense).filter_by(order_id=o.id)] == ['Phí gửi xe']
