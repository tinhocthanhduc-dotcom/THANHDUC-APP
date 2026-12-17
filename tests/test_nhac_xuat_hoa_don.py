"""Nhắc xuất hóa đơn (TUẤN duyệt mẫu 17/12/2026): ô tích ở màn thợ → yêu cầu + Zalo kế toán/nhóm → kế toán đánh dấu."""
import pytest
from sqlalchemy import func, select

from app import invoice_requests, my_work
from app.errors import BusinessError
from app.models import AuditLog, Customer, InvoiceRequest, SalesReceipt, ZaloChat
from test_my_work import people, purchase_people, ticket, Page, DAY  # noqa: F401
from test_technician_stock import held, transfer, balance  # noqa: F401
from test_ux1b_hoan_thanh_gop import job  # noqa: F401
from test_ux1e_gon_man_tho import data, post
from test_web import service_login


def test_tick_shown_after_payment_method_and_hidden_by_default(client, db, job):
    p, own, t = job
    service_login(client, p['technician'])
    html = client.get(f'/tho/phieu/{t.id}').text
    assert 'data-invoice-tick' in html and 'Khách cần xuất hóa đơn' in html
    assert html.index('Cách thu') < html.index('data-invoice-tick')
    # Khách chưa có MST: gợi ý chụp/ghi thông tin, ô chụp ảnh thông tin xuất HĐ.
    assert 'Khách chưa có MST trong app' in html and 'data-photo-tag="HOA_DON"' in html
    assert 'data-invoice-more hidden' in html
    assert 'name="need_invoice"' in html and 'invoice-tick.js' in html


def test_customer_with_tax_code_shows_name_and_mst(client, db, job):
    p, own, t = job
    c = db.get(Customer, t.customer_code); c.tax_code = '0312345678'; c.email = 'kt@example.vn'; db.commit()
    service_login(client, p['technician'])
    html = client.get(f'/tho/phieu/{t.id}').text
    assert '0312345678' in html and 'kt@example.vn' in html and 'Khách chưa có MST' not in html


def test_complete_without_tick_makes_no_request(client, db, job):
    p, own, t = job
    r = post(client, t, data(client, p, t))
    assert r.status_code == 303, r.text
    assert db.scalar(select(func.count()).select_from(InvoiceRequest)) == 0


def test_complete_with_tick_records_request_without_touching_money(client, db, job, monkeypatch):
    p, own, t = job
    queued = []
    monkeypatch.setattr(invoice_requests, 'notify', lambda ident: queued.append(ident) or 0)
    r = post(client, t, data(client, p, t, need_invoice='1', invoice_note='  Xuất   tên chi nhánh Q.7 '))
    assert r.status_code == 303, r.text
    row = db.scalars(select(InvoiceRequest)).one()
    assert (row.ticket_id, row.customer_code, row.status, row.note, row.requested_by) == (t.id, t.customer_code, 'CHO_XUAT', 'Xuất tên chi nhánh Q.7', p['technician'].id)
    assert queued == [row.id]
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == 'invoice_request.create')) == 1
    # Tiền vẫn như cũ: một báo thu chờ xác nhận như mọi lần hoàn thành.
    receipt = db.scalars(select(SalesReceipt).where(SalesReceipt.ticket_id == t.id)).one()
    assert receipt.amount == 540000 and receipt.status == 'CHO_XAC_NHAN'


def test_error_keeps_tick_and_no_request(client, db, job):
    p, own, t = job
    form = data(client, p, t, need_invoice='1', invoice_note='Cty A', warranty_months='abc')
    r = post(client, t, form)
    assert r.status_code == 400
    assert 'name="need_invoice" value="1" data-invoice-tick checked' in r.text and 'value="Cty A"' in r.text
    assert db.scalar(select(func.count()).select_from(InvoiceRequest)) == 0


def _request(client, db, job, monkeypatch, note=''):
    p, own, t = job
    monkeypatch.setattr(invoice_requests, 'notify', lambda ident: 0)
    assert post(client, t, data(client, p, t, need_invoice='1', invoice_note=note)).status_code == 303
    return p, t, db.scalars(select(InvoiceRequest)).one()


def test_zalo_to_accountants_and_chosen_group_once(client, db, job, monkeypatch, make_user):
    from app import config, zalo_bot
    p, t, row = _request(client, db, job, monkeypatch, 'Gửi HĐ qua email')
    monkeypatch.undo()  # bỏ chặn notify (giữ dữ liệu)
    hoan = make_user('hd.hoan', 'finance')
    for u in (p['finance'], hoan, p['director'], p['sales']):
        db.add(ZaloChat(chat_id=f'c-{u.id}', chat_type='PRIVATE', display_name=u.full_name, user_id=u.id))
    db.add_all([ZaloChat(chat_id='g-viec', chat_type='GROUP', display_name='Nhóm việc', invoice_notice=True),
                ZaloChat(chat_id='g-khac', chat_type='GROUP', display_name='Nhóm khác')])
    db.commit()
    assert invoice_requests.notify(row.id) == 0  # chưa cấu hình bot: không gửi, chưa đánh dấu
    settings = config.get_settings().model_copy(update={'zalo_bot_token': 'token'})
    monkeypatch.setattr(config, 'get_settings', lambda: settings)
    sent = []
    monkeypatch.setattr(zalo_bot, 'send_text', lambda session, chat, text, user, kind, hold=True: sent.append((chat.chat_id, text, kind, hold)))
    assert invoice_requests.notify(row.id) == 3
    assert sorted(c for c, *_ in sent) == sorted([f'c-{p["finance"].id}', f'c-{hoan.id}', 'g-viec'])
    text = sent[0][1]
    assert 'CẦN XUẤT HÓA ĐƠN' in text and t.number in text and 'Chưa có MST' in text and 'Gửi HĐ qua email' in text
    assert '540.000 đ' in text and '/hoa-don-can-xuat' in text and 'Tiền mặt' in text
    assert all(kind == 'thong_bao' and hold is False for _, _, kind, hold in sent)
    assert invoice_requests.notify(row.id) == 0  # đã gửi một lần, không gửi lại


def test_accountant_marks_done_or_skip(client, db, job, monkeypatch):
    p, t, row = _request(client, db, job, monkeypatch)
    service_login(client, p['finance'])
    html = client.get('/hoa-don-can-xuat').text
    assert f'id="hd-{row.id}"' in html and t.number in html and 'Chưa có MST' in html and 'Chờ xuất' in html
    import re
    token = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    # Thiếu số hóa đơn: báo lỗi, không đổi.
    r = client.post(f'/hoa-don-can-xuat/{row.id}/da-xuat', data=dict(csrf=token, version=row.version, invoice_number=' ', invoice_date='2026-12-17'))
    assert r.status_code == 400 and 'data-error-code="NUMBER_REQUIRED"' in r.text
    # Sai phiên bản: VERSION_CONFLICT.
    r = client.post(f'/hoa-don-can-xuat/{row.id}/da-xuat', data=dict(csrf=token, version=row.version + 5, invoice_number='0001234', invoice_date='2026-12-17'))
    assert r.status_code == 409 and 'VERSION_CONFLICT' in r.text
    r = client.post(f'/hoa-don-can-xuat/{row.id}/da-xuat', data=dict(csrf=token, version=row.version, invoice_number='0001234', invoice_date='2026-12-17'), follow_redirects=False)
    assert r.status_code == 303
    db.expire_all(); row = db.get(InvoiceRequest, row.id)
    assert (row.status, row.invoice_number, str(row.invoice_date), row.decided_by) == ('DA_XUAT', '0001234', '2026-12-17', p['finance'].id)
    assert 'HĐ <b>0001234</b>' in client.get('/hoa-don-can-xuat?tab=da-xuat').text
    # Đã xử lý thì không đổi được nữa.
    with pytest.raises(BusinessError) as exc:
        invoice_requests.mark_skip(db, p['finance'], row.id, row.version, 'Khách đổi ý')
    assert exc.value.code == 'BAD_STATUS'


def test_skip_needs_reason(db, client, job, monkeypatch):
    p, t, row = _request(client, db, job, monkeypatch)
    with pytest.raises(BusinessError) as exc:
        invoice_requests.mark_skip(db, p['finance'], row.id, row.version, ' ')
    assert exc.value.code == 'REASON_REQUIRED'
    invoice_requests.mark_skip(db, p['finance'], row.id, row.version, 'Đã gộp hóa đơn cuối tháng')
    db.refresh(row)
    assert row.status == 'KHONG_XUAT' and row.reason == 'Đã gộp hóa đơn cuối tháng'


def test_only_finance_and_director(client, db, job, monkeypatch):
    p, t, row = _request(client, db, job, monkeypatch)
    for who in ('technician', 'sales', 'warehouse'):
        service_login(client, p[who])
        assert client.get('/hoa-don-can-xuat').status_code == 403
        with pytest.raises(BusinessError) as exc:
            invoice_requests.mark_done(db, p[who], row.id, row.version, '1', '2026-12-17')
        assert exc.value.status == 403
    service_login(client, p['director'])
    html = client.get('/hoa-don-can-xuat').text
    assert 'Nhóm Zalo công việc nhận tin' in html
    service_login(client, p['finance'])
    assert 'Nhóm Zalo công việc nhận tin' not in client.get('/hoa-don-can-xuat').text
    with pytest.raises(BusinessError) as exc:
        invoice_requests.set_groups(db, p['finance'], [])
    assert exc.value.status == 403


def test_director_chooses_group(db, client, job, monkeypatch):
    p = job[0]
    a = ZaloChat(chat_id='g1', chat_type='GROUP', display_name='Nhóm việc'); b = ZaloChat(chat_id='g2', chat_type='GROUP', display_name='Nhóm khác')
    db.add_all([a, b]); db.commit()
    invoice_requests.set_groups(db, p['director'], [str(a.id)])
    db.refresh(a); db.refresh(b)
    assert a.invoice_notice is True and b.invoice_notice is False


def test_my_work_lists_pending_for_finance(client, db, job, monkeypatch):
    p, t, row = _request(client, db, job, monkeypatch)
    groups = {g['key']: g for g in my_work.collect(db, p['finance'], DAY)}
    g = groups['invoices_pending']
    assert g['count'] == 1 and g['rows'][0]['number'] == t.number and g['rows'][0]['link'] == f'/hoa-don-can-xuat#hd-{row.id}'
    assert 'invoices_pending' not in {g['key'] for g in my_work.collect(db, p['technician'], DAY)}
    # Trang Việc của tôi hiện được nhóm mới (nhãn trạng thái + nút), không lỗi 500.
    service_login(client, p['finance'])
    for url in ('/viec-cua-toi', '/viec-cua-toi?xem=money', '/viec-cua-toi?nhom=invoices_pending'):
        r = client.get(url)
        assert r.status_code == 200, url
    assert 'Cần xuất hóa đơn' in client.get('/viec-cua-toi?nhom=invoices_pending').text


# ---------- Đợt 2: đơn bán ----------
from test_my_work import order  # noqa: E402


def _order_post(client, p, o, who='sales', **form):
    import re
    service_login(client, p[who])
    html = client.get(f'/don-ban/{o.id}').text
    token = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    return html, client.post(f'/don-ban/{o.id}/hoa-don', data=dict(csrf=token, **form), follow_redirects=False)


def test_order_tick_untick_and_note(client, db, people):  # noqa: F811
    p = people
    o = order(db, p, 'DA_CHOT')
    html, r = _order_post(client, p, o, need_invoice='1', invoice_note='Email kt@example.vn')
    assert 'Khách cần xuất hóa đơn' in html and 'data-autosubmit' in html
    assert r.status_code == 303
    row = invoice_requests.for_order(db, o.id)
    assert (row.status, row.note, row.requested_by, row.ticket_id) == ('CHO_XUAT', 'Email kt@example.vn', p['sales'].id, None)
    html = client.get(f'/don-ban/{o.id}').text
    assert 'Cần xuất HĐ · chờ kế toán (báo khi giao xong)' in html
    # Bỏ tích: ghi Không xuất (không xóa), tích lại thì về Chờ xuất.
    _order_post(client, p, o)
    db.expire_all(); row = invoice_requests.for_order(db, o.id)
    assert (row.status, row.reason) == ('KHONG_XUAT', invoice_requests.UNTICK)
    _order_post(client, p, o, need_invoice='1')
    db.expire_all(); row = invoice_requests.for_order(db, o.id)
    assert row.status == 'CHO_XUAT' and row.note == 'Email kt@example.vn'
    assert db.scalar(select(func.count()).select_from(InvoiceRequest)) == 1
    # Kế toán thấy trong danh sách, ghi "chưa giao xong".
    service_login(client, p['finance'])
    assert 'chưa giao xong' in client.get('/hoa-don-can-xuat').text


def test_order_draft_and_wrong_role(client, db, people):  # noqa: F811
    p = people
    draft = order(db, p, 'NHAP')
    with pytest.raises(BusinessError) as exc:
        invoice_requests.set_order(db, p['sales'], draft.id, True)
    assert exc.value.code == 'BAD_STATUS'
    o = order(db, p, 'DA_CHOT')
    with pytest.raises(BusinessError) as exc:
        invoice_requests.set_order(db, p['technician'], o.id, True)
    assert exc.value.status == 403
    invoice_requests.set_order(db, p['sales'], o.id, True)
    row = invoice_requests.for_order(db, o.id)
    invoice_requests.mark_done(db, p['finance'], row.id, row.version, '0009', '2026-12-17')
    with pytest.raises(BusinessError) as exc:
        invoice_requests.set_order(db, p['sales'], o.id, False)
    assert exc.value.code == 'BAD_STATUS'


def test_loop_sends_order_only_after_delivered(db, people, monkeypatch):  # noqa: F811
    from app import config, sales_orders, zalo_bot
    p = people
    db.add(ZaloChat(chat_id='kt', chat_type='PRIVATE', display_name='KT', user_id=p['finance'].id)); db.commit()
    settings = config.get_settings().model_copy(update={'zalo_bot_token': 'token'})
    monkeypatch.setattr(config, 'get_settings', lambda: settings)
    sent = []
    monkeypatch.setattr(zalo_bot, 'send_text', lambda session, chat, text, user, kind, hold=True: sent.append(text))
    o = order(db, p, 'DA_CHOT')
    invoice_requests.set_order(db, p['sales'], o.id, True, 'Cty B')
    assert invoice_requests.run_once(db) == 0 and sent == []
    db.refresh(o)
    sales_orders.deliver(db, p['sales'], o.id, o.version)
    assert invoice_requests.run_once(db) == 1
    assert o.number in sent[0] and 'Đơn bán · đã giao xong' in sent[0] and 'Người lập' in sent[0] and 'Cty B' in sent[0]
    assert invoice_requests.run_once(db) == 0  # một lần
