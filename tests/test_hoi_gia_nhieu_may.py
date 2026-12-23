"""Hỏi giá sửa bản 3 đợt 2 (TUẤN duyệt mẫu 22/12/2026): nhiều máy một báo giá + mẫu báo giá chung.

Điều kiện xong: một phiếu nhiều máy (model, số lượng, hiện tượng riêng), phí kiểm tra theo máy × số lượng, phụ phí tận nơi
một lần cho cả phiếu; tin Zalo chia theo máy; Sửa phiếu nạp lại từng máy; bản in chia theo máy; phiếu một máy giữ như cũ;
mẫu chung (tiêu đề, cấp, điều khoản, hiệu lực) chỉ giám đốc sửa, phiếu đã lưu giữ mẫu lúc lưu.
"""
import pytest
from sqlalchemy import select
from starlette.datastructures import FormData

from app import price_book as pb
from app import quick_quotes as qq
from app.errors import BusinessError
from app.models import AuditLog, QuickQuote
from test_bao_gia_nhanh import setup_book
from test_tk_tai_khoan import web_login
from test_web import service_login, service_people  # noqa: F401


@pytest.fixture
def book(db, make_user):
    boss = make_user('hgm.boss', 'director')
    sales = make_user('hgm.sales', 'sales')
    setup_book(db, boss)
    return boss, sales


def two_machines(qty=3):
    return [{'model': 'Canon LBP 2900', 'symptoms': ['Kẹt giấy'], 'qty': qty, 'options': None},
            {'model': 'Canon LBP 6230dn', 'symptoms': ['In mờ'], 'qty': 1, 'options': None}]


def test_multi_machine_quote_lines_fees_text_and_reload(db, book):
    boss, sales = book
    # Từ 23/12/2026 giá tận nơi đã gồm đi lại nội thành: chỉ phụ phí ngoại thành còn tính (một lần cho cả phiếu).
    pb.save_service(db, boss, dict(kind='PHI', name='Phụ phí tận nơi ngoại thành', price='70.000', active='1'))
    row = qq.create(db, sales, machines=two_machines(), place='TAN_NOI', options=qq.parse_options(FormData([])))
    assert len(row.machines) == 2 and row.machines[0]['qty'] == 3 and 'Canon LBP 2900 ×3' in row.model_name
    m0 = [ln for ln in row.lines if ln.get('may') == 0]
    m1 = [ln for ln in row.lines if ln.get('may') == 1]
    trip = qq.trip_lines(row)
    assert m0 and m1 and all(ln['qty'] == 3 for ln in m0) and all(ln['qty'] == 1 for ln in m1)
    # Phí kiểm tra theo từng máy; phụ phí tận nơi một lần, không gắn máy.
    assert any(ln.get('fee') for ln in m0) and any(ln.get('fee') for ln in m1)
    assert [ln['name'] for ln in trip] == ['Phụ phí tận nơi ngoại thành'] and all(ln.get('may') is None for ln in trip)
    assert 'báo giá tham khảo 4 máy' in row.text and 'Máy 1. Canon LBP 2900 × 3' in row.text and 'Máy 2. Canon LBP 6230dn' in row.text
    assert not qq.text_is_custom(row)
    groups = qq.machine_groups(row)
    assert [g['qty'] for g in groups] == [3, 1] and groups[0]['title'].startswith('Máy 1 · Canon LBP 2900 × 3 máy')
    d = qq.from_row(row)
    assert [(m['model'], m['sl'], m['ht']) for m in d['machines']] == [('Canon LBP 2900', 3, ['Kẹt giấy']), ('Canon LBP 6230dn', 1, ['In mờ'])]
    # Sửa phiếu còn một máy: về dạng một máy như bản 2.
    row = qq.update(db, sales, row.id, machines=two_machines()[1:], place='CUA_HANG', options=qq.parse_options(FormData([])))
    assert row.machines == [] and row.model_name == 'Canon LBP 6230dn' and all(ln.get('may') is None for ln in row.lines)
    log = db.scalars(select(AuditLog).where(AuditLog.entity_id == str(row.id))).all()
    assert log


def test_bad_qty_and_bad_model_per_machine(db, book):
    boss, sales = book
    with pytest.raises(BusinessError) as e:
        qq.create(db, sales, machines=two_machines(qty=qq.MAX_QTY + 1), place='CUA_HANG')
    assert e.value.code == 'BAD_QTY'
    db.rollback()
    bad = two_machines()
    bad[1]['model'] = ''
    with pytest.raises(BusinessError) as e:
        qq.create(db, sales, machines=bad, place='CUA_HANG')
    assert e.value.code == 'BAD_MODEL' and 'Máy 2' in e.value.message
    db.rollback()


def test_template_director_only_snapshot_and_days(db, book):
    boss, sales = book
    form = FormData([('title', 'BÁO GIÁ SỬA MÁY IN'), ('subtitle', 'Thành Đức'), ('days', '10'), ('show_levels', '1'),
                     ('level_1', 'Vệ sinh'), ('term', 'Điều khoản A'), ('term', 'Hết hạn {hạn}'), ('term', ''), ('table_note', 'Ghi chú bảng')])
    with pytest.raises(BusinessError) as e:
        qq.save_template(db, sales, form)
    assert e.value.status == 403
    db.rollback()
    with pytest.raises(BusinessError) as e:
        qq.save_template(db, boss, FormData([('title', 'BÁO GIÁ'), ('days', '90')]))
    assert e.value.code == 'BAD_DAYS'
    db.rollback()
    t = qq.save_template(db, boss, form)
    assert t['title'] == 'BÁO GIÁ SỬA MÁY IN' and t['days'] == 10 and t['terms'] == ['Điều khoản A', 'Hết hạn {hạn}']
    assert t['levels']['1'] == 'Vệ sinh' and t['levels']['2'] == qq.DEFAULT_TEMPLATE['levels']['2']
    row = qq.create(db, sales, model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='CUA_HANG')
    assert row.template['days'] == 10
    assert (qq.valid_until(row) - (row.updated_at or row.created_at).astimezone(qq.TZ).date()).days == 10
    # Đổi mẫu sau: phiếu đã lưu giữ mẫu cũ; Về mẫu gốc.
    qq.save_template(db, boss, FormData([('reset', '1')]))
    db.refresh(row)
    assert qq.row_template(row)['title'] == 'BÁO GIÁ SỬA MÁY IN' and qq.template(db)['title'] == qq.DEFAULT_TEMPLATE['title']
    assert db.scalars(select(AuditLog).where(AuditLog.action == 'quick_quote.template')).all()


def test_web_multi_form_print_and_template_page(client, db, service_people):  # noqa: F811
    p = service_people
    setup_book(db, p['director'])
    csrf = service_login(client, p['dispatcher'])
    data = {'csrf': csrf, 'noi': 'TAN_NOI', 'next': '', 'cach': 'KHOANG', 'm0_model': 'Canon LBP 2900', 'm0_ht': ['Kẹt giấy'],
            'm0_sl': '2', 'm1_model': 'Canon LBP 6230dn', 'm1_ht': ['In mờ'], 'm1_sl': '1'}
    assert client.post('/hoi-gia/luu', data=data, follow_redirects=False).status_code == 303
    row = db.scalars(select(QuickQuote)).one()
    assert [m['qty'] for m in row.machines] == [2, 1]
    edit = client.get(f'/hoi-gia/{row.id}/sua').text
    assert 'name="m0_model"' in edit and 'name="m1_model"' in edit and 'value="Canon LBP 6230dn"' in edit
    pr = client.get(f'/hoi-gia/{row.id}/in').text
    assert 'Máy 1 · Canon LBP 2900 × 2 máy' in pr and 'Máy 2 · Canon LBP 6230dn' in pr
    detail = client.get(f'/hoi-gia/{row.id}').text
    assert 'Máy 2 · Canon LBP 6230dn' in detail and '/hoi-gia/mau' not in detail
    # Mẫu báo giá: điều phối 403, giám đốc xem và lưu.
    assert client.get('/hoi-gia/mau').status_code == 403
    web_login(client, p['director'])
    page = client.get('/hoi-gia/mau')
    assert page.status_code == 200 and 'name="term"' in page.text and 'Về mẫu gốc' in page.text
    assert '/hoi-gia/mau' in client.get('/hoi-gia').text
    csrf = page.text.split('name="csrf" value="')[1].split('"')[0]
    r = client.post('/hoi-gia/mau', data={'csrf': csrf, 'title': 'BÁO GIÁ THỬ', 'days': '5', 'term': ['Điều khoản thử']},
                    follow_redirects=False)
    assert r.status_code == 303
    r = client.post('/hoi-gia/mau', data={'csrf': csrf, 'title': 'BÁO GIÁ THỬ', 'days': '0'})
    assert r.status_code == 400 and 'BAD_DAYS' in r.text


def test_multi_quote_to_intake_one_ticket_per_machine(client, db, service_people):  # noqa: F811
    """TUẤN 22/12/2026: chuyển báo giá nhiều máy sang Nhận đơn thì tự tách, mỗi máy thật một phiếu, lỗi riêng từng máy."""
    from app.models import ServiceTicket
    from test_web import service_form
    p = service_people
    setup_book(db, p['director'])
    csrf = service_login(client, p['dispatcher'])
    data = {'csrf': csrf, 'noi': 'TAN_NOI', 'khach': 'KTD-000001', 'next': 'hen', 'cach': 'KHOANG', 'm0_model': 'Canon LBP 2900',
            'm0_ht': ['Kẹt giấy'], 'm0_sl': '2', 'm1_model': 'Canon LBP 6230dn', 'm1_ht': ['In mờ'], 'm1_sl': '1'}
    r = client.post('/hoi-gia/luu', data=data, follow_redirects=False)
    row = db.scalars(select(QuickQuote)).one()
    assert r.status_code == 303 and r.headers['location'] == f'/dich-vu/moi?hg={row.id}'
    nm = qq.ticket_machines(row)
    assert [m['q'] for m in nm] == ['Canon LBP 2900', 'Canon LBP 2900', 'Canon LBP 6230dn']
    form = client.get(r.headers['location']).text
    assert 'đã điền sẵn <b>3 máy</b>' in form and form.count('name="nm_idx"') == 4  # 3 khung + 1 khung mẫu
    assert 'Canon LBP 6230dn: In mờ. (Báo giá nhanh' in form
    # Đổi khách: khung máy vẫn giữ.
    assert 'đã điền sẵn <b>3 máy</b>' in client.get(f'/dich-vu/chon-khach?customer_code=KTD-000001&hg={row.id}').text
    post = service_form(csrf, hg=str(row.id), symptom=qq.ticket_symptom(row), create_machine='1',
                        nm_idx=['0', '1', '2'], nm_serial=['SN-HGM-1', 'SN-HGM-2', ''], nm_product_q=[m['q'] for m in nm],
                        nm_product_code=['', '', ''], nm_no_serial=['2'], nm_own=[m['own'] for m in nm])
    ok = client.post('/dich-vu/moi', data=post, follow_redirects=False)
    assert ok.status_code == 303, ok.text[:400]
    tickets = db.scalars(select(ServiceTicket).order_by(ServiceTicket.id)).all()
    assert len(tickets) == 3 and tickets[0].serial == 'SN-HGM-1'
    assert tickets[2].symptom.startswith('Canon LBP 6230dn: In mờ.') and tickets[0].symptom.startswith('Canon LBP 2900: Kẹt giấy.')
    db.expire_all()
    row = db.get(QuickQuote, row.id)
    assert row.status == 'CHUYEN_PHIEU' and row.ticket_id == tickets[0].id


def test_print_shows_vat(client, db, service_people):  # noqa: F811
    """TUẤN 22/12/2026 "mẫu in chưa thể hiện VAT": mỗi giá ghi giá chưa VAT; mỗi dịch vụ một giá thì có khung
    Cộng chưa VAT / Thuế GTGT / Tổng (không cộng phí kiểm tra vì miễn khi đồng ý sửa)."""
    p = service_people
    fuser, feed = setup_book(db, p['director'])
    csrf = service_login(client, p['dispatcher'])
    data = {'csrf': csrf, 'noi': 'TAN_NOI', 'next': '', 'cach': 'KHOANG', 'model': 'Canon LBP 2900', 'ht': ['Kẹt giấy'],
            'cap_sid': [str(fuser.id), str(feed.id)], 'cap': [f'{fuser.id}:2', f'{feed.id}:1'], f'an_{feed.id}': '1'}
    assert client.post('/hoi-gia/luu', data=data, follow_redirects=False).status_code == 303
    row = db.scalars(select(QuickQuote)).one()
    box = qq.vat_total(row)
    assert box['total'] == 486000 and box['ex'] + box['vat'] == box['total']  # tận nơi đã gồm đi lại nội thành
    pr = client.get(f'/hoi-gia/{row.id}/in').text
    assert 'chưa VAT 450.000' in pr and 'Cộng tiền chưa VAT' in pr and qq.money(box['vat']) in pr and 'hg-check' in pr and pr.index('Phí kiểm tra máy</h4>') > pr.index('Cộng tiền chưa VAT')
    assert 'Phí kiểm tra máy</td>' not in pr.split('</tbody>')[0]
    # Nhiều cấp trên một dòng: không có khung tổng, từng ô vẫn ghi giá chưa VAT.
    del data[f'an_{feed.id}']
    data['cap'] = [f'{fuser.id}:2', f'{feed.id}:1', f'{feed.id}:2']
    assert client.post(f'/hoi-gia/{row.id}/sua', data=data, follow_redirects=False).status_code == 303
    db.expire_all()
    row = db.get(QuickQuote, row.id)
    assert qq.vat_total(row) is None
    pr = client.get(f'/hoi-gia/{row.id}/in').text
    assert 'Cộng tiền chưa VAT' not in pr and 'chưa VAT 150.000' in pr


def test_typed_symptom(client, db, service_people):  # noqa: F811
    """TUẤN 22/12/2026 "hiện tượng nhập tay được không": ô Hiện tượng khác, tách theo ; và bỏ trùng với ô đã bấm."""
    p = service_people
    setup_book(db, p['director'])
    csrf = service_login(client, p['dispatcher'])
    data = {'csrf': csrf, 'noi': 'CUA_HANG', 'next': '', 'cach': 'KHOANG', 'model': 'Canon LBP 2900', 'ht': ['Kẹt giấy'],
            'ht_khac': 'Máy kêu lạch cạch; kẹt giấy ;  ', 'hm_ten': 'Kiểm tra bánh răng', 'hm_gia': '150.000'}
    assert client.post('/hoi-gia/luu', data=data, follow_redirects=False).status_code == 303
    row = db.scalars(select(QuickQuote)).one()
    assert row.symptoms == ['Kẹt giấy', 'Máy kêu lạch cạch'] and 'máy kêu lạch cạch' in row.text
    edit = client.get(f'/hoi-gia/{row.id}/sua').text
    assert 'name="m0_ht_khac" value="Máy kêu lạch cạch"' in edit
    # Chỉ gõ tay, không bấm ô nào: vẫn lưu được.
    only = {'csrf': csrf, 'noi': 'CUA_HANG', 'next': '', 'cach': 'KHOANG', 'm0_model': 'Epson L3110', 'm0_ht_khac': 'Đèn đỏ nháy liên tục',
            'm0_sl': '1', 'm0_hm_ten': 'Reset mực thải', 'm0_hm_gia': '200.000'}
    assert client.post('/hoi-gia/luu', data=only, follow_redirects=False).status_code == 303
    row = db.scalars(select(QuickQuote).order_by(QuickQuote.id.desc())).first()
    assert row.symptoms == ['Đèn đỏ nháy liên tục']
