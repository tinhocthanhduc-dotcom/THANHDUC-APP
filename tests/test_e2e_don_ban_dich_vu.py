"""Màn tạo đơn bán: chọn dịch vụ một giá ở dòng Khác tự điền tên, ĐVT, giá (TUẤN 30/12/2026)."""
from app import price_book
from e2e_helpers import live_server, phone  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401


def test_e2e_chon_dich_vu_dien_ten_gia(db,people,phone):
    from e2e_helpers import login
    from conftest import PASSWORD
    p=people
    price_book.save_service(db,p['director'],dict(kind='PHI',name='Nạp mực máy in',customer_name='Dịch vụ nạp mực máy in',loai='DV',cach='MOT',unit='hộp',price='90.000'))
    login(phone,p['sales'],PASSWORD,'/don-ban/moi')
    phone.goto('/don-ban/moi')
    phone.locator('[data-order-add=KHAC]').click()
    row=phone.locator('[data-order-line]').last
    row.locator('[name=description]').fill('nap')
    row.locator('[data-svc-pick]').first.click()
    assert row.locator('[name=description]').input_value()=='Dịch vụ nạp mực máy in'
    assert row.locator('[name=unit]').input_value()=='hộp'
    assert row.locator('[name=unit_price]').input_value().replace('.','') in ('90000','97200','99000')
    assert row.locator('[data-svc-pick]').count()==0
