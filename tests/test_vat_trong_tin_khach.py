"""Tin Zalo báo giá ghi đúng thuế suất của bản chụp, trang sửa gói tính theo Thuế VAT mặc định (chuẩn bị VAT 10% từ 01/01/2027).

Điều kiện xong: báo giá lập lúc 8% vẫn ghi 8% sau khi đổi mặc định; báo giá lập lúc 10% ghi 10%;
nhiều thuế suất trong một báo giá thì không ghi số %; hai trang có ô "gồm VAT" nhận thuế suất từ máy chủ.
"""
from starlette.datastructures import FormData

from app import contract_quotes as cq
from app import quick_quotes as qq
from app import repair_inspection as ri
from app import repair_quote_groups as rg
from app import repair_quotes as rq
from app import vat
from test_bang_gia_chung import fuser_package, group
from test_bao_gia_gop import pair, picks  # noqa: F401
from test_bao_gia_nhanh import setup_book
from test_bao_gia_hop_dong import fd, priced  # noqa: F401
from test_gui_bao_gia_sua import quoted  # noqa: F401
from test_mv1_workshop import onsite, photo  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401
from test_tk_tai_khoan import web_login
from test_xg1_workshop import holding, workshop  # noqa: F401


def test_label_from_snapshot():
    assert vat.text_label({}) == 'VAT 8%'  # bản chụp trước 23/12/2026
    assert vat.text_label({'vat_rate': 10}) == 'VAT 10%'
    assert vat.text_label({'vat_rate': None}) == 'VAT'
    assert vat.text_label([{'vat_rate': 10}, {'vat_rate': 10}]) == 'VAT 10%'
    assert vat.text_label([{'vat_rate': 8}, {'vat_rate': 10}]) == 'VAT'


def test_repair_quote_message(db, quoted):  # noqa: F811
    p, t, fuser, boss = quoted
    disp = p['dispatcher']
    old = rq.create(db, disp, t.id, t.version)
    assert 'VAT 8%: 36.000đ. Tổng cộng: 486.000đ.' in rq.zalo_text(old.snapshot, old)
    vat.save(db, boss, 10)
    db.refresh(old)
    assert 'VAT 8%: 36.000đ. Tổng cộng: 486.000đ.' in rq.zalo_text(old.snapshot, old)
    db.refresh(t)
    ri.apply(db, disp, t.id, t.version, {})
    db.refresh(t)
    new = rq.create(db, disp, t.id, t.version)
    assert 'VAT 10%: 45.000đ. Tổng cộng: 495.000đ.' in rq.zalo_text(new.snapshot, new)


def test_group_quote_message(db, pair, make_user):  # noqa: F811
    p, t1, t2, fuser = pair
    disp = p['dispatcher']
    old = rg.create(db, disp, t1.customer_code, picks(t1, t2))
    assert 'Tổng cộng đã gồm VAT 8%: 972.000đ.' in old.text
    vat.save(db, make_user('vat.tin.boss', 'director'), 10)
    for t in (t1, t2):
        db.refresh(t)
        ri.apply(db, disp, t.id, t.version, {})
        db.refresh(t)
    new = rg.create(db, disp, t1.customer_code, picks(t1, t2))
    assert 'Tổng cộng đã gồm VAT 10%: 990.000đ.' in new.text


def test_contract_quote_message(db, priced):  # noqa: F811
    p, t, fuser, feed, opts, boss = priced
    old = cq.create(db, p['dispatcher'], fd())
    assert 'đã gồm VAT 8%.' in old.text
    vat.save(db, boss, 10)
    new = cq.create(db, p['dispatcher'], fd())
    assert 'đã gồm VAT 10%.' in new.text
    db.refresh(old)
    assert 'đã gồm VAT 8%.' in cq.zalo_text(old, None)


def test_package_pages_carry_default_rate(client, db, make_user):
    boss = make_user('vat.goi', 'director')
    a4 = group(db, 'LASER_A4_DON')
    sid = fuser_package(db, boss).id
    vat.save(db, boss, 10)
    web_login(client, boss)
    for url in (f'/bang-gia/nhom/{a4.id}/goi/{sid}', f'/bang-gia/dich-vu/{sid}'):
        page = client.get(url).text
        assert 'data-vat-rate="10"' in page and 'data-vat-src' in page and 'bang-gia-goi.js' in page


def test_quick_quote_print_note_follows_rate(client, db, make_user):
    boss = make_user('vat.hgnote', 'director')
    fuser, feed = setup_book(db, boss)
    # Mẫu giám đốc đã lưu có chữ 8% cố định.
    qq.save_template(db, boss, FormData([('title', 'BÁO GIÁ SỬA MÁY IN'), ('days', '7'), ('subtitle', 'Giá có vat 8%'),
                                         ('level_1', 'Đã gồm Vat 8%'), ('term', 'Giá gồm VAT 8%, giảm 8% cho khách quen.'),
                                         ('table_note', 'Đơn vị: đồng, đã bao gồm thuế GTGT 8%.')]))
    o = qq.parse_options(FormData([('cap_sid', str(fuser.id)), ('cap', f'{fuser.id}:1')]))
    kw = dict(model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='CUA_HANG', options=o)
    old = qq.create(db, boss, **kw)
    vat.save(db, boss, 10)
    db.refresh(old)
    assert 'thuế GTGT 8%' in qq.row_template(old)['table_note']  # đã gửi: giữ thuế lúc gửi
    new = qq.row_template(qq.create(db, boss, **kw))
    assert new['table_note'] == 'Đơn vị: đồng, đã bao gồm thuế GTGT 10%.'
    assert new['subtitle'] == 'Giá có vat 10%' and new['levels']['1'] == 'Đã gồm Vat 10%'
    assert new['terms'] == ['Giá gồm VAT 10%, giảm 8% cho khách quen.']  # chỉ đổi số đi liền chữ thuế
