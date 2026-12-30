"""TUẤN 30/12/2026 (DV-26-00297, iPhone): Việc khác › Chi phí phát sinh, ô "Mua gì / chi cho việc gì" chạm vào không gõ được.

Nguyên nhân: thanh "Vuốt để…" ở đáy màn thợ nghe chạm trên cả trang (sửa lỗi Safari 17/12) và chặn mọi cú chạm rơi vào
khung của nó. Khung Việc khác phủ kín màn hình che thanh vuốt; khi bàn phím đang mở, Safari tính khung cố định lệch lên
giữa màn hình, trùng ô Mua gì, nên cú chạm vào ô bị chặn. Nay không giành chạm trong khung phủ hoặc khi đang gõ phím.
"""
from e2e_helpers import live_server, login, phone  # noqa: F401
from test_my_work import people, purchase_people, ticket  # noqa: F401
from conftest import PASSWORD
from test_e2e_giu_nhap_khi_ghi_chi_phi import open_expense

# Giả một cú chạm rơi đúng vào khung thanh vuốt (như Safari lúc bàn phím mở) nhưng trình duyệt giao cho phần tử `sel`.
TOUCH_IN_BAR = '''sel => {
  const bar = [...document.querySelectorAll('[data-swipe]')].find(b => b.offsetParent).getBoundingClientRect();
  const el = document.querySelector(sel);
  const t = new Touch({identifier: 7, target: el, clientX: bar.left + bar.width / 2, clientY: bar.top + bar.height / 2});
  const ev = new TouchEvent('touchstart', {touches: [t], changedTouches: [t], targetTouches: [t], bubbles: true, cancelable: true});
  el.dispatchEvent(ev);
  el.dispatchEvent(new TouchEvent('touchend', {touches: [], changedTouches: [t], bubbles: true, cancelable: true}));
  return ev.defaultPrevented;
}'''


def test_cham_o_mua_gi_trong_viec_khac_khong_bi_thanh_vuot_chan(db, people, phone):  # noqa: F811
    p = people
    t = ticket(db, p, 'DANG_LAM')
    login(phone, p['technician'], PASSWORD, f'/tho/phieu/{t.id}')
    phone.goto(f'/tho/phieu/{t.id}')
    # Khung Việc khác đóng, không gõ phím: chạm lạc xuống trang trong khung thanh vuốt vẫn do thanh vuốt nhận (lỗi 17/12).
    assert phone.evaluate(TOUCH_IN_BAR, 'h1, h2') is True
    open_expense(phone)
    assert phone.evaluate(TOUCH_IN_BAR, '#service-expense input[name=description]') is False
    # Đang gõ Số tiền (bàn phím mở): cú chạm lạc xuống trang phía sau cũng không bị thanh vuốt giành.
    phone.fill('#service-expense input[name=amount]', '350000')
    phone.focus('#service-expense input[name=amount]')
    assert phone.evaluate(TOUCH_IN_BAR, 'h1, h2') is False
    assert phone.evaluate(TOUCH_IN_BAR, '#service-expense input[name=description]') is False
