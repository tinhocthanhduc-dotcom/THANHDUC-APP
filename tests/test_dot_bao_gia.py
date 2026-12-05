"""Dot: phát hành báo giá + xuất PDF báo giá (TUẤN 05/12/2026). Hai quyền bật riêng, mặc định tắt. Dữ liệu giả."""
import pytest
from sqlalchemy import select

from app import dot, quote_pdf
from app.models import AuditLog, DotRequest, Quote, SalesOrder
from test_dot_van_hanh import ctx, dot_on, _n  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401

QLINE = dict(product_code='TD-0001', qty='2', unit_price=150000, vat_rate=8)


def _draft(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    dot.set_permission(db, p['director'], 'ban_hang.lap', True, None)
    r = ctx['post']('/dot/v1/bao-gia', dict(customer_code='KTD-000001', lines=[QLINE]), 'dot-bg-nhap-0001')
    assert r.status_code == 201, r.text
    db.expire_all()
    return db.scalar(select(Quote))


def test_hai_quyen_bat_rieng_khong_nam_trong_bat_tat_ca(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    q = _draft(ctx)
    dot.enable_all_operational(db, p['director'])
    r = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0001')
    assert r.status_code == 403 and r.json()['error'] == 'DOT_PERMISSION'
    assert ctx['get'](f'/dot/v1/bao-gia/{q.id}/pdf').json()['error'] == 'DOT_PERMISSION'
    rows = {x['ma']: x for x in ctx['get']('/dot/v1/quyen').json()['quyen']}
    assert not rows['bao_gia.phat_hanh']['bat'] and not rows['bao_gia.pdf']['bat']


def test_phat_hanh_bao_gia_dung_luong_va_chong_trung(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    q = _draft(ctx)
    dot.set_permission(db, p['director'], 'bao_gia.phat_hanh', True, None)
    # Sai phiên bản: không đổi gì
    r = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version + 5), 'dot-ph-0001')
    assert r.status_code == 409 and r.json()['error'] == 'VERSION_CONFLICT'
    r = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0002')
    assert r.status_code == 201, r.text
    assert r.json()['trang_thai'] == 'DA_GUI' and r.json()['lap_lai'] is False
    # Gửi lại cùng mã: trả kết quả cũ, không chạy lần hai
    again = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0002')
    assert again.status_code == 200 and again.json()['lap_lai'] is True
    # Mã mới cho báo giá đã gửi: luồng nghiệp vụ từ chối
    r = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=again.json()['phien_ban']), 'dot-ph-0003')
    assert r.status_code == 409
    db.expire_all()
    assert db.get(Quote, q.id).status == 'DA_GUI'
    logs = db.scalars(select(AuditLog).where(AuditLog.entity == 'quote', AuditLog.action.in_(('quote.send', 'dot.bao_gia.phat_hanh')))).all()
    dot_user = dot.dot_user(db)
    assert sorted(x.action for x in logs) == ['dot.bao_gia.phat_hanh', 'quote.send'] and {x.user_id for x in logs} == {dot_user.id}
    # Không tạo đơn bán, không thêm yêu cầu nào ngoài 2 lần thành công (nháp + phát hành)
    assert _n(db, SalesOrder) == 0 and _n(db, DotRequest) == 2


def test_phat_hanh_tu_choi_bao_gia_het_hieu_luc(ctx, monkeypatch):  # noqa: F811
    from datetime import timedelta
    from app import quotes
    db, p = ctx['db'], ctx['p']
    q = _draft(ctx)
    dot.set_permission(db, p['director'], 'bao_gia.phat_hanh', True, None)
    later = q.valid_until + timedelta(days=1)
    monkeypatch.setattr(quotes, '_today', lambda: later)
    r = ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0001')
    assert r.status_code == 409 and r.json()['error'] == 'QUOTE_EXPIRED'
    db.expire_all()
    assert db.get(Quote, q.id).status == 'NHAP'


def test_pdf_chi_bao_gia_da_phat_hanh_dung_mau(ctx, monkeypatch):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    q = _draft(ctx)
    dot.set_permission(db, p['director'], 'bao_gia.pdf', True, None)
    seen = []

    def fake(html):
        seen.append(html)
        return b'%PDF-1.7 gia lap'
    monkeypatch.setattr(quote_pdf, 'html_to_pdf', fake)
    r = ctx['get'](f'/dot/v1/bao-gia/{q.id}/pdf')
    assert r.status_code == 409 and r.json()['error'] == 'QUOTE_NOT_PUBLISHED' and not seen
    dot.set_permission(db, p['director'], 'bao_gia.phat_hanh', True, None)
    assert ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0001').status_code == 201
    r = ctx['get'](f'/dot/v1/bao-gia/{q.id}/pdf')
    assert r.status_code == 200 and r.headers['content-type'] == 'application/pdf'
    assert r.content.startswith(b'%PDF') and r.headers['cache-control'] == 'no-store'
    assert f'BaoGia-{q.number}.pdf' in r.headers['content-disposition']
    html = seen[0]
    # Đúng mẫu A4 của app: khung in + nội dung báo giá, CSS và logo nhúng sẵn, không dấu nháp, không link tải
    assert 'BÁO GIÁ' in html and q.number in html and 'in-page' in html and '@page{size:A4' in html
    assert 'BẢN NHÁP' not in html and 'src="/static/' not in html and 'href="/static/' not in html
    log = db.scalar(select(AuditLog).where(AuditLog.action == 'dot.bao_gia.pdf'))
    assert log.user_id == dot.dot_user(db).id and log.after['ma_phieu'] == q.number


@pytest.mark.skipif(quote_pdf.browser() is None, reason='máy này không có Chromium')
def test_pdf_that_bang_chromium(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    q = _draft(ctx)
    for code in ('bao_gia.phat_hanh', 'bao_gia.pdf'):
        dot.set_permission(db, p['director'], code, True, None)
    assert ctx['post'](f'/dot/v1/bao-gia/{q.id}/phat-hanh', dict(phien_ban=q.version), 'dot-ph-0001').status_code == 201
    r = ctx['get'](f'/dot/v1/bao-gia/{q.id}/pdf')
    assert r.status_code == 200, r.text
    assert r.content.startswith(b'%PDF') and len(r.content) > 5000
