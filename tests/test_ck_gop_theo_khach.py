"""Chuyển khoản gộp cuối tháng (TUẤN duyệt mẫu 30/11/2026).
1) Báo thu theo khách: GĐ/KT đã thấy tiền trên sao kê tick "xác nhận luôn" → báo thu + phiếu thu + trừ nợ một bước.
2) Tài chính › Báo thu › Chuyển khoản gom theo khách: tick nhiều khoản, số tiền sao kê phải khớp tổng mới xác nhận."""
import pytest
from sqlalchemy import func, select

from app import approval_limits, finance_reports, sales_receipts
from app.errors import BusinessError
from app.models import CashDoc, SalesReceipt
from app.schemas import CustomerReceiptReport, SalesReceiptReport
from test_bao_thu_theo_khach import CODE, URL, more
from test_cong_no_khach import setup
from test_stock_reservations import people, purchase_people  # noqa: F401
from test_web import csrf_of, service_login


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def fail(code, fn, *args):
    with pytest.raises(BusinessError) as exc:
        fn(*args)
    assert exc.value.code == code, str(exc.value)
    return exc.value


def ck(amount, **kw):
    return CustomerReceiptReport(method=kw.pop('method', 'CHUYEN_KHOAN'), amount=amount, **kw)


def set_limit(db, p, value):
    approval_limits.save(db, p['director'], dict(BO_SUNG=1, NGHI=2, TAM_UNG=2_000_000, HUY_HANG=500_000, TU_XAC_NHAN=value))


def test_director_confirm_now_posts_cash_and_clears_debt_in_one_step(db, people, configured_finance):
    p = people
    setup(db, p)
    more(db, p, 40)  # khách còn chưa trả 50 + 40
    before = finance_reports.debt_totals(db, p['finance'])
    rows = sales_receipts.report_for_customer(db, p['director'], CODE, ck(90, confirm_now=True, bank_ref='  FT123  BV  '))
    assert [r.status for r in rows] == ['DA_XAC_NHAN', 'DA_XAC_NHAN'] and all(r.cash_doc_id for r in rows)
    assert all(r.note.endswith('Mã GD: FT123 BV') for r in rows)
    docs = [db.get(CashDoc, r.cash_doc_id) for r in rows]
    assert [d.amount for d in docs] == [50, 40] and all('Mã GD FT123 BV' in d.description for d in docs)
    after = finance_reports.debt_totals(db, p['finance'])
    assert after['remaining'] == before['remaining'] - 90 and after['pending'] == before['pending']
    assert sales_receipts.customer_unpaid_docs(db, CODE) == []


def test_confirm_now_only_for_bank_transfer_and_within_rights(db, people, configured_finance, make_user):
    p = people
    setup(db, p)
    more(db, p, 40)
    n = count(db, SalesReceipt)
    fail('BAD_CONFIRM_NOW', sales_receipts.report_for_customer, db, p['director'], CODE, ck(10, method='TIEN_MAT', confirm_now=True))
    e = fail('SELF_CONFIRM', sales_receipts.report_for_customer, db, p['sales'], CODE, ck(10, confirm_now=True))
    assert e.status == 403 and count(db, SalesReceipt) == n
    kt = make_user('kt.ban', 'sales', 'finance')
    set_limit(db, p, 0)  # hạn mức 0 = tắt: kế toán không xác nhận luôn được
    fail('SELF_CONFIRM', sales_receipts.report_for_customer, db, kt, CODE, ck(10, confirm_now=True))
    set_limit(db, p, 60)
    e = fail('SELF_CONFIRM', sales_receipts.report_for_customer, db, kt, CODE, ck(70, confirm_now=True))
    assert 'trên hạn mức tự xác nhận 60 đ' in e.message and count(db, SalesReceipt) == n
    rows = sales_receipts.report_for_customer(db, kt, CODE, ck(60, confirm_now=True))
    assert [(r.amount, r.status) for r in rows] == [(50, 'DA_XAC_NHAN'), (10, 'DA_XAC_NHAN')]
    assert count(db, SalesReceipt) == n + 2


def _pending_ck(db, p, amount):
    rows = sales_receipts.report_for_customer(db, p['sales'], CODE, ck(amount))
    for r in rows:
        db.refresh(r)
    return rows


def test_bank_group_needs_exact_statement_and_same_customer(db, people, configured_finance):
    p = people
    o1, o2 = setup(db, p)
    more(db, p, 40)
    rows = _pending_ck(db, p, 90)
    items = [(r.id, r.version) for r in rows]
    e = fail('BANK_AMOUNT_MISMATCH', sales_receipts.confirm_bank_group, db, p['finance'], items, 89, CODE, '')
    assert 'thiếu 1 đồng' in e.message and e.details['expected'] == 90
    fail('BANK_AMOUNT_MISMATCH', sales_receipts.confirm_bank_group, db, p['finance'], items, 91, CODE, '')
    assert all(db.get(SalesReceipt, r.id).status == 'CHO_XAC_NHAN' for r in rows)
    other = sales_receipts.report(db, p['sales'], o2.id, SalesReceiptReport(version=o2.version, method='CHUYEN_KHOAN', amount=500))
    e = fail('BAD_GROUP', sales_receipts.confirm_bank_group, db, p['finance'], items + [(other.id, other.version)], 590, CODE, '')
    assert e.details['number'] == other.number
    cash = db.scalar(select(SalesReceipt).where(SalesReceipt.order_id == o1.id, SalesReceipt.method == 'TIEN_MAT',
                                                SalesReceipt.status == 'CHO_XAC_NHAN'))
    if cash is not None:
        fail('BAD_GROUP', sales_receipts.confirm_bank_group, db, p['finance'], items + [(cash.id, cash.version)], 90 + cash.amount, CODE, '')
    before = finance_reports.debt_totals(db, p['finance'])
    done = sales_receipts.confirm_bank_group(db, p['finance'], items, 90, CODE, 'FT999')
    assert [r.status for r in done] == ['DA_XAC_NHAN', 'DA_XAC_NHAN']
    assert all('Mã GD FT999' in db.get(CashDoc, r.cash_doc_id).description for r in done)
    assert finance_reports.debt_totals(db, p['finance'])['remaining'] == before['remaining'] - 90


def test_web_customer_form_confirm_now_and_queue_group(client, db, people, configured_finance):
    p = people
    setup(db, p)
    more(db, p, 40)
    service_login(client, p['director'])
    page = client.get(URL).text
    assert 'data-confirm-now' in page and 'name="bank_ref"' in page
    r = client.post(URL, data=dict(csrf=csrf_of(page), amount='50', method='CHUYEN_KHOAN', received_at='', note='',
                                   expected_total='90', confirm_now='1', bank_ref='FT1'), follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].endswith('?da_bao=1&tong=50&xn=1')
    assert 'data-pay-confirmed' in client.get(r.headers['location']).text
    # Phần còn lại do kinh doanh báo thu chuyển khoản, kế toán xác nhận gộp ở Báo thu.
    service_login(client, p['sales'])
    assert 'data-confirm-now' not in client.get(URL).text
    rows = sales_receipts.report_for_customer(db, p['sales'], CODE, ck(40))
    service_login(client, p['finance'])
    queue = client.get('/bao-thu?nguoi=ck').text
    assert 'id="bank-receipts"' in queue and 'class="rq-ckc' in queue
    # Một khoản của khách thì xác nhận từng dòng như cũ, không có ô đếm.
    assert 'action="/bao-thu/xac-nhan-ck"' not in queue and f'id="receipt-confirm-{rows[0].id}"' in queue


def test_web_queue_group_confirm(client, db, people, configured_finance):
    p = people
    setup(db, p)
    more(db, p, 40)
    rows = _pending_ck(db, p, 90)
    csrf = service_login(client, p['finance'])
    queue = client.get('/bao-thu?nguoi=ck').text
    assert 'rq-ckc grouped' in queue and 'action="/bao-thu/xac-nhan-ck"' in queue and 'Số tiền trên sao kê' in queue
    assert f'id="receipt-confirm-{rows[0].id}"' not in queue  # khoản trong khung gộp chỉ còn Từ chối
    data = dict(csrf=csrf, customer_code=CODE, counted_amount='89', bank_ref='FT7', filter_nguoi='ck',
                receipt_id=[str(r.id) for r in rows], **{f'version_{r.id}': str(r.version) for r in rows})
    bad = client.post('/bao-thu/xac-nhan-ck', data=data)
    assert bad.status_code == 400
    assert 'thiếu 1 đồng' in bad.text and 'value="FT7"' in bad.text
    data['counted_amount'] = '90'
    ok = client.post('/bao-thu/xac-nhan-ck', data=data, follow_redirects=False)
    assert ok.status_code == 303
    for r in rows:
        db.refresh(r)
    assert [r.status for r in rows] == ['DA_XAC_NHAN', 'DA_XAC_NHAN'] and all(r.note.endswith('Mã GD: FT7') for r in rows)
