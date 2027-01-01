"""Đợt 4 nâng cấp Bán hàng (TUẤN duyệt 29/12/2026): từ chối có lý do, gia hạn 7 ngày, ba nút tại dòng, báo cáo lý do."""
from datetime import date, timedelta

from sqlalchemy import select

from app import morning_report, quotes as svc, sales_reports
from app.models import AuditLog, Quote
from test_quotes import body, error, quote_people
from test_web import service_login

TODAY = date(2026, 10, 17)


def sent(db, u, days=7, **kw):
    q = svc.create(db, u, body(valid_until=TODAY + timedelta(days=days), **kw))
    return svc.send(db, u, q.id, q.version)


def expire(db, q, days=5):
    q.valid_until = TODAY - timedelta(days=days)  # dựng dữ liệu test: báo giá đã gửi từ trước, nay quá hạn
    db.commit()
    return q


def test_reject_keeps_reason_in_row_and_audit(db, quote_people):
    u = quote_people['sales']
    q = sent(db, u)
    svc.reject(db, u, q.id, q.version, 'Giá cao · bên kia rẻ hơn')
    assert q.status == 'TU_CHOI' and q.cancel_reason == 'Giá cao · bên kia rẻ hơn'
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'quote.reject', AuditLog.entity_id == str(q.id))).one()
    assert log.reason == 'Giá cao · bên kia rẻ hơn' and log.after['status'] == 'TU_CHOI'
    # Nơi gọi cũ không gửi lý do vẫn chạy.
    other = sent(db, u)
    svc.reject(db, u, other.id, other.version)
    assert other.status == 'TU_CHOI' and other.cancel_reason == ''


def test_extend_sets_seven_days_from_today_keeps_money_and_checks_role_status_version(db, quote_people):
    p = quote_people
    q = expire(db, sent(db, p['sales']))
    total, lines = q.total, [(l.qty, l.unit_price) for l in q.lines]
    assert error('FORBIDDEN', svc.extend, db, p['finance'], q.id, q.version).status == 403
    error('VERSION_CONFLICT', svc.extend, db, p['sales'], q.id, q.version - 1)
    db.refresh(q)
    assert q.valid_until == TODAY - timedelta(days=5)
    svc.extend(db, p['sales'], q.id, q.version)
    assert q.valid_until == TODAY + timedelta(days=7) and q.status == 'DA_GUI'
    assert q.total == total and [(l.qty, l.unit_price) for l in q.lines] == lines
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'quote.extend', AuditLog.entity_id == str(q.id))).one()
    assert log.before['valid_until'] != log.after['valid_until'] and 'Gia hạn tới 24/10/2026' in log.reason
    # Còn đủ hạn thì không gia hạn chồng; báo giá nháp / đã từ chối không gia hạn được.
    assert error('NOT_NEEDED', svc.extend, db, p['sales'], q.id, q.version).status == 409
    draft = svc.create(db, p['sales'], body())
    assert error('BAD_STATUS', svc.extend, db, p['sales'], draft.id, draft.version).status == 409
    svc.reject(db, p['sales'], q.id, q.version, 'Chưa cần lúc này')
    error('BAD_STATUS', svc.extend, db, p['sales'], q.id, q.version)


def test_overdue_counts_only_sent_and_expired_and_morning_line(db, quote_people):
    p = quote_people
    a = expire(db, sent(db, p['sales']), 5)
    expire(db, sent(db, p['director']), 2)
    sent(db, p['sales'])  # còn hạn
    late_draft = svc.create(db, p['sales'], body())
    expire(db, late_draft)  # nháp không tính
    all_ = svc.overdue(db)
    assert all_['count'] == 2 and all_['total'] == a.total * 2 and all_['days'] == 5
    assert svc.overdue(db, p['sales'].id)['count'] == 1
    d = morning_report.build(db, p['director'], TODAY)
    assert d['quotes_overdue']['count'] == 2
    assert 'Báo giá quá hạn chưa chốt: 2 cái' in morning_report.render_text(d)
    assert 'Báo giá quá hạn' not in morning_report.render_text(dict(d, quotes_overdue=dict(count=0, total=0)))


def test_reject_reasons_report_groups_by_first_reason(db, quote_people):
    u = quote_people['sales']
    for reason in ('Giá cao · rẻ hơn 200.000', 'Giá cao', 'Mua chỗ khác', ''):
        q = sent(db, u)
        svc.reject(db, u, q.id, q.version, reason)
    sent(db, u)
    rows = sales_reports.quote_reject_reasons(db, quote_people['director'], date(2000, 1, 1), date(2100, 1, 1))
    assert [(r['reason'], r['quotes']) for r in rows] == [('Giá cao', 2), ('Chưa ghi lý do', 1), ('Mua chỗ khác', 1)]
    assert rows[0]['total'] == q.total * 2


def test_web_row_actions_reject_needs_reason_and_extend(db, client, quote_people):
    p = quote_people
    q = expire(db, sent(db, p['sales']))
    csrf = service_login(client, p['sales'])
    page = client.get('/bao-gia?han=1').text
    assert f'data-quote-acts="{q.number}"' in page and 'Gia hạn 7 ngày' in page and 'data-reason="Giá cao"' in page and 'Quá hạn 1' in page
    assert 'data-quote-acts' not in client.get('/bao-gia').text  # danh sách thường giữ gọn
    doc = client.get(f'/bao-gia/{q.id}').text
    assert 'data-reject-box' in doc and 'form="quote-reject"' in doc and 'id="quote-extend"' in doc and 'Gia hạn 7 ngày' in doc
    bad = client.post(f'/bao-gia/{q.id}/reject', data=dict(csrf=csrf, version=q.version, reason='  '), follow_redirects=False)
    assert bad.status_code == 400 and 'Chọn hoặc ghi lý do khách từ chối' in bad.text
    db.refresh(q)
    assert q.status == 'DA_GUI'
    r = client.post(f'/bao-gia/{q.id}/extend', data=dict(csrf=csrf, version=q.version, back='ds'), follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].startswith('/bao-gia?han=1')
    db.refresh(q)
    assert q.valid_until == TODAY + timedelta(days=7)
    r = client.post(f'/bao-gia/{q.id}/reject', data=dict(csrf=csrf, version=q.version, reason='Mua chỗ khác'), follow_redirects=False)
    assert r.status_code == 303
    db.refresh(q)
    assert q.status == 'TU_CHOI' and q.cancel_reason == 'Mua chỗ khác'
    assert 'Lý do khách từ chối: Mua chỗ khác' in client.get(f'/bao-gia/{q.id}').text
    service_login(client, p['director'])
    report = client.get('/bao-cao/ban-hang?tab=bao-gia&from=2000-01-01&to=2100-01-01').text
    assert 'data-reject-reasons' in report and 'Mua chỗ khác' in report
