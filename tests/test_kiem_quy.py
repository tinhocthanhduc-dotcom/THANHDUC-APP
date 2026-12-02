"""Kiểm quỹ (TUẤN duyệt mẫu 02/12/2026): nhập số thực tế, app tính chênh; khớp chỉ lưu; lệch chờ giám đốc ghi sổ
phiếu thu/chi chênh lệch (kế toán không tự ghi); giám đốc tự kiểm thì ghi luôn; ngày đã chốt không bị đụng."""
from datetime import date

import pytest
from sqlalchemy import select

from app import cash_posting as posting, day_closings, director_approvals, fund_counts
from app.errors import BusinessError
from app.models import AuditLog, CashCategory, CashDoc, FundBalance, FundCount
from test_cash import cash_people, opening, posted  # noqa: F401
from test_tk_tai_khoan import web_login


def _bal(db, code='QUY-TM'):
    return db.scalar(select(FundBalance.balance).where(FundBalance.fund_code == code).execution_options(populate_existing=True))


def fails(code, fn, *args):
    with pytest.raises(BusinessError) as exc:
        fn(*args)
    assert exc.value.code == code
    return exc.value


def test_khop_chi_luu_khong_lap_phieu(db, cash_people):
    opening(db, cash_people, 5_000_000)
    row = fund_counts.create(db, cash_people['finance'], 'QUY-TM', '5.000.000', '')
    assert (row.status, row.book_amount, row.real_amount, row.diff, row.doc_id) == ('KHOP', 5_000_000, 5_000_000, 0, None)
    assert db.scalar(select(CashDoc.id).where(CashDoc.source_type == 'FUND_COUNT')) is None
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == 'fund_count.create')) is not None


def test_ke_toan_lech_cho_giam_doc_duyet_roi_ghi_phieu_chi(db, cash_people):
    opening(db, cash_people, 5_000_000)
    f, boss = cash_people['finance'], cash_people['director']
    fails('REASON_REQUIRED', fund_counts.create, db, f, 'QUY-TM', '4.800.000', '  ')
    row = fund_counts.create(db, f, 'QUY-TM', '4.800.000', 'Đếm thiếu')
    assert (row.status, row.diff) == ('CHO_DUYET', -200_000) and _bal(db) == 5_000_000  # chưa ghi sổ
    # Một quỹ chỉ một lần kiểm chờ duyệt.
    fails('COUNT_PENDING', fund_counts.create, db, f, 'QUY-TM', '4.700.000', 'Đếm lại')
    item = next(r for r in director_approvals.rows(db) if r['kind'] == 'KIEM_QUY')
    assert item['inline'] and item['amount'] == 200_000 and 'thiếu' in item['title'] and item['group'] == 'tien'
    # Kế toán không duyệt được.
    fails('FORBIDDEN', fund_counts.approve, db, f, row.id, row.version)
    # Phần chênh lúc kiểm vẫn đúng dù sau đó có phiếu khác.
    posted(db, f, amount=1_000_000)
    done = director_approvals.decide(db, boss, 'KIEM_QUY', row.id, True, row.version)
    doc = db.get(CashDoc, done.doc_id)
    assert (done.status, doc.kind, doc.amount, doc.category_code, doc.status) == ('DA_GHI', 'PC', 200_000, 'CL-KIEM-QUY-THIEU', 'DA_GHI')
    assert (doc.source_type, doc.source_id, doc.doc_date) == ('FUND_COUNT', str(row.id), date(2026, 10, 18))
    assert _bal(db) == 5_800_000
    fails('BAD_STATUS', fund_counts.approve, db, boss, row.id, row.version)  # không ghi lần hai


def test_giam_doc_tu_kiem_ghi_ngay_va_tao_danh_muc_neu_thieu(db, cash_people):
    opening(db, cash_people, 5_000_000)
    assert db.get(CashCategory, 'CL-KIEM-QUY-THUA') is None  # test xóa dữ liệu migration: app tự tạo lại
    row = fund_counts.create(db, cash_people['director'], 'QUY-TM', '5050000', 'Thừa tiền lẻ')
    doc = db.get(CashDoc, row.doc_id)
    assert (row.status, doc.kind, doc.amount, doc.category_code) == ('DA_GHI', 'PT', 50_000, 'CL-KIEM-QUY-THUA')
    assert db.get(CashCategory, 'CL-KIEM-QUY-THUA').direction == 'THU' and _bal(db) == 5_050_000


def test_tu_choi_can_ly_do_va_so_tien_sai(db, cash_people):
    opening(db, cash_people, 5_000_000)
    fails('BAD_AMOUNT', fund_counts.create, db, cash_people['finance'], 'QUY-TM', 'abc', 'x')
    fails('BAD_FUND', fund_counts.create, db, cash_people['finance'], 'KHONG-CO', '1', 'x')
    fails('FORBIDDEN', fund_counts.create, db, cash_people['sales'], 'QUY-TM', '1', 'x')
    row = fund_counts.create(db, cash_people['finance'], 'QUY-TM', '4.900.000', 'Thiếu')
    boss = cash_people['director']
    fails('REASON_REQUIRED', fund_counts.reject, db, boss, row.id, ' ', row.version)
    done = fund_counts.reject(db, boss, row.id, 'Đếm lại đi', row.version)
    assert done.status == 'TU_CHOI' and _bal(db) == 5_000_000 and done.doc_id is None
    # Từ chối xong thì kiểm lại được.
    assert fund_counts.create(db, cash_people['finance'], 'QUY-TM', '5.000.000', '').status == 'KHOP'


def test_ngay_hom_nay_da_chot_thi_khong_ghi(db, cash_people, monkeypatch):
    opening(db, cash_people, 5_000_000)
    row = fund_counts.create(db, cash_people['finance'], 'QUY-TM', '4.900.000', 'Thiếu')
    monkeypatch.setattr(day_closings, 'check_open', lambda s, d: (_ for _ in ()).throw(BusinessError('DAY_CLOSED', 'Đã chốt')))
    fails('DAY_CLOSED', fund_counts.approve, db, cash_people['director'], row.id, row.version)
    assert db.get(FundCount, row.id, populate_existing=True).status == 'CHO_DUYET' and _bal(db) == 5_000_000


def test_web_so_quy_kiem_quy_va_duyet_tai_dong(client, db, cash_people):
    opening(db, cash_people, 5_000_000)
    csrf = web_login(client, cash_people['finance'])
    page = client.get('/so-quy/QUY-TM').text
    assert 'href="/so-quy/QUY-TM/kiem-quy"' in page and 'Lịch sử kiểm quỹ' in page and 'class="kq-head-acts"' in page
    form = client.get('/so-quy/QUY-TM/kiem-quy').text
    assert 'data-book="5000000"' in form and 'Gửi giám đốc duyệt' in form and 'kiem-quy.js' in form
    r = client.post('/so-quy/QUY-TM/kiem-quy', data=dict(csrf=csrf, real_amount='4.800.000', note=''))
    assert r.status_code == 400 and 'data-error-code="REASON_REQUIRED"' in r.text and 'value="4.800.000"' in r.text
    r = client.post('/so-quy/QUY-TM/kiem-quy', data=dict(csrf=csrf, real_amount='4.800.000', note='Thiếu tiền lẻ'), follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'] == '/so-quy/QUY-TM?kiem=CHO_DUYET#kiem-quy'
    page = client.get('/so-quy/QUY-TM?kiem=CHO_DUYET').text
    assert 'Đã gửi giám đốc duyệt' in page and 'Chờ duyệt' in page and '−200.000' in page
    row = db.scalar(select(FundCount))
    csrf = web_login(client, cash_people['director'])
    assert f'action="/cho-anh-duyet/KIEM_QUY/{row.id}/duyet"' in client.get('/cho-anh-duyet').text
    r = client.post(f'/cho-anh-duyet/KIEM_QUY/{row.id}/duyet', data=dict(csrf=csrf, version=row.version), follow_redirects=False)
    assert r.status_code == 303 and _bal(db) == 4_800_000
    assert 'Ghi sổ chênh lệch' in client.get('/so-quy/QUY-TM/kiem-quy').text


def test_thu_chi_co_o_quy_dan_toi_so_quy_va_kiem_quy(client, db, cash_people):
    opening(db, cash_people, 5_000_000)
    web_login(client, cash_people['finance'])
    page = client.get('/thu-chi').text
    assert 'data-fund-card="QUY-TM"' in page and 'href="/so-quy/QUY-TM"' in page and 'href="/so-quy/QUY-TM/kiem-quy"' in page
    assert '5.000.000 đ' in page
