"""Hỏi giá sửa bản 3 đợt 1 (TUẤN duyệt mẫu 22/12/2026).

Điều kiện xong: sửa từng dòng (tên in, mô tả, bảo hành, thứ tự, bỏ dòng) mọi người lập phiếu làm được; phụ phí/phí kiểm tra
đổi tên, bỏ được, chỉ giám đốc đổi giá; dòng đã bỏ không lưu vào lines, không vào tin, không in; ghi chú in trên báo giá;
mở Sửa phiếu nạp lại đúng lựa chọn; tin Zalo đã sửa tay (Lưu tin) giữ nguyên khi mở Sửa phiếu và lưu lại.
"""
import pytest
from sqlalchemy import select
from starlette.datastructures import FormData

from app import quick_quotes as qq
from app.errors import BusinessError
from app.models import PriceService, QuickQuote
from test_bao_gia_nhanh import setup_book
from test_tk_tai_khoan import web_login
from test_web import service_login, service_people  # noqa: F401


def opts(items):
    return qq.parse_options(FormData(items))


def fee_id(db, word):
    return next(s.id for s in db.scalars(select(PriceService).where(PriceService.kind == 'PHI')) if word in s.name)


@pytest.fixture
def book(db, make_user):
    boss = make_user('hg3.boss', 'director')
    sales = make_user('hg3.sales', 'sales')
    fuser, feed = setup_book(db, boss)
    return boss, sales, fuser, feed


def test_edit_lines_order_hide_and_fees(db, book):
    boss, sales, fuser, feed = book
    # Từ 23/12/2026 giá tận nơi đã gồm đi lại nội thành: phụ phí đi lại còn lại là ngoại thành.
    from app import price_book as pb
    pb.save_service(db, boss, dict(kind='PHI', name='Phụ phí tận nơi ngoại thành', price='70.000', active='1'))
    check, trip = fee_id(db, 'kiểm tra'), fee_id(db, 'ngoại thành')
    kw = dict(model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='TAN_NOI')
    items = [('cap_sid', str(fuser.id)), ('cap_sid', str(feed.id)), ('cap', f'{fuser.id}:2'), ('cap', f'{feed.id}:1'),
             ('ten_%d' % fuser.id, 'Sửa cụm sấy (lô ép, bao film)'), ('mt_%d' % fuser.id, 'Thay bao film + lô ép'),
             ('bh_%d' % fuser.id, '3'), ('phi_id', str(check)), ('phi_id', str(trip)),
             ('pten_%d' % check, 'Phí kiểm tra tại chỗ'), ('pan_%d' % trip, '1')]
    row = qq.create(db, sales, options=opts(items), print_note='Ưu tiên sửa trong ngày.', **kw)
    svc = [ln for ln in row.lines if not ln.get('fee') and not ln.get('custom')]
    # Thứ tự theo màn (sấy trước kéo giấy), tên in + mô tả + BH áp mọi ô; giá không đổi.
    assert [ln['service_id'] for ln in svc] == [fuser.id, feed.id]
    assert (svc[0]['name'], svc[0]['base_name'], svc[0]['desc']) == ('Sửa cụm sấy (lô ép, bao film)', 'Sửa chữa cụm sấy', 'Thay bao film + lô ép')
    assert all(c['warranty'] == 3 for c in svc[0]['cells'].values() if c) and svc[0]['cells']['2']['price'] == 486000
    fees = [ln for ln in row.lines if ln.get('fee')]
    # Phụ phí tận nơi đã bỏ: không lưu, không vào tin; phí kiểm tra đổi tên giữ giá.
    assert [(f['name'], f['price']) for f in fees] == [('Phí kiểm tra tại chỗ', 108000)]
    assert 'tận nơi' not in row.text and 'Phí kiểm tra tại chỗ 108.000đ' in row.text
    assert '• Sửa cụm sấy (lô ép, bao film): khoảng 486.000đ' in row.text and 'Ưu tiên sửa trong ngày.' in row.text
    assert row.print_note == 'Ưu tiên sửa trong ngày.'
    # Đổi thứ tự + bỏ dòng kéo giấy khi sửa phiếu.
    items2 = [('cap_sid', str(feed.id)), ('cap_sid', str(fuser.id)), ('cap', f'{fuser.id}:2'), ('cap', f'{feed.id}:1'),
              ('an_%d' % feed.id, '1'), ('phi_id', str(check)), ('phi_id', str(trip))]
    row = qq.update(db, sales, row.id, options=opts(items2), **kw)
    assert [ln['service_id'] for ln in row.lines if not ln.get('fee')] == [fuser.id]
    assert 'kéo giấy' not in row.text and 'Phụ phí tận nơi ngoại thành: 75.600đ' in row.text and row.print_note == ''
    d = qq.from_row(row)
    assert d['options']['edits']['order'] == [feed.id, fuser.id] and d['options']['edits']['lines'][feed.id]['hidden']
    # Cổng ONE cộng tổng: dòng đã bỏ không tính.
    from app.one_api_more import quick_quote_totals
    assert quick_quote_totals(row.lines) == (486000 + 75600 + 108000, 486000 + 75600 + 108000)


def test_fee_price_director_only_and_bad_warranty(db, book):
    boss, sales, fuser, feed = book
    check = fee_id(db, 'kiểm tra')
    kw = dict(model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='CUA_HANG')
    o = opts([('phi_id', str(check)), ('pgia_%d' % check, '0')])
    with pytest.raises(BusinessError) as e:
        qq.create(db, sales, options=o, **kw)
    assert e.value.code == 'DIRECTOR_ONLY' and e.value.status == 403
    db.rollback()
    row = qq.create(db, boss, options=o, **kw)
    assert [f['price'] for f in row.lines if f.get('fee')] == [0] and 'Phí kiểm tra máy 0đ' in row.text
    with pytest.raises(BusinessError) as e:
        qq.create(db, boss, options=opts([('cap_sid', str(fuser.id)), ('bh_%d' % fuser.id, '48')]), **kw)
    assert e.value.code == 'BAD_ITEM'
    db.rollback()
    with pytest.raises(BusinessError) as e:
        qq.create(db, boss, options=o, print_note='x' * (qq.MAX_PRINT_NOTE + 1), **kw)
    assert e.value.code == 'BAD_NOTE'


def test_web_edit_keeps_hand_text_and_prints_desc(client, db, service_people):  # noqa: F811
    p = service_people
    setup_book(db, p['director'])
    csrf = service_login(client, p['dispatcher'])
    data = dict(csrf=csrf, model='Canon LBP 2900', ht='Kẹt giấy', noi='CUA_HANG', next='', cach='KHOANG',
                hm_ten='Thay hộp mực', hm_gia='650.000', hm_bh='', hm_mt='Hộp mực tương thích', ghi_chu_in='Giá cho 3 máy.')
    assert client.post('/hoi-gia/luu', data=data, follow_redirects=False).status_code == 303
    row = db.scalars(select(QuickQuote)).one()
    assert row.print_note == 'Giá cho 3 máy.' and not qq.text_is_custom(row)
    # Mở Sửa phiếu khi tin chưa sửa tay: app soạn lại theo giá, khung báo "đã sửa tin" ẩn.
    page = client.get(f'/hoi-gia/{row.id}/sua').text
    assert 'name="ghi_chu_in"' in page and 'Giá cho 3 máy.' in page and 'name="text_edited" value=""' in page
    assert "data-hg-edit" in page and 'name="m0_phi_id"' in page and 'value="Hộp mực tương thích"' in page
    # Lưu tin sửa tay rồi mở Sửa phiếu: giữ đúng tin, lưu lại không bị soạn mới.
    hand = 'Dạ anh, bên em báo giá sửa máy Canon LBP 2900 như sau ạ.'
    assert client.post(f'/hoi-gia/{row.id}/luu-tin', data=dict(csrf=csrf, text=hand), follow_redirects=False).status_code == 303
    db.expire_all()
    row = db.get(QuickQuote, row.id)
    assert qq.text_is_custom(row)
    page = client.get(f'/hoi-gia/{row.id}/sua').text
    assert hand in page and 'name="text_edited" value="1"' in page
    r = client.post(f'/hoi-gia/{row.id}/sua', data=dict(data, text=hand, text_edited='1'), follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    row = db.get(QuickQuote, row.id)
    assert row.text.startswith(hand) and qq.link(row) in row.text
    pr = client.get(f'/hoi-gia/{row.id}/in').text
    assert 'Hộp mực tương thích' in pr and 'Giá cho 3 máy.' in pr
    # Điều phối không thấy ô giá phụ phí; giám đốc thấy.
    assert 'name="m0_pgia_' not in client.get(f'/hoi-gia/{row.id}/sua').text
    web_login(client, p['director'])
    assert 'name="m0_pgia_' in client.get(f'/hoi-gia/{row.id}/sua').text
