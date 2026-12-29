"""Trang Việc ONE giao trên màn điện thoại: không tràn ngang, bấm công tắc nhận được (TUẤN 29/12/2026)."""
from datetime import datetime, timezone

from e2e_helpers import live_server, login, no_side_scroll, phone  # noqa: F401
from conftest import PASSWORD
from app import viec_one_giao as svc
from app.models import Customer, OneOutbox, User
from app.security import hash_password


def test_giam_doc_tat_nhan_tin_nhac_no_tren_dien_thoai(db, phone, tmp_path):  # noqa: F811
    boss = User(username='giamdoc', full_name='Giám đốc', password_hash=hash_password(PASSWORD), roles=['director'])
    db.add_all([boss, Customer(code='KTD-000001', name='Công ty TNHH Thương mại Dịch vụ Kiểm Thử Tên Rất Dài', search_text='ktd-000001')])
    db.flush()
    db.add_all([OneOutbox(one_id=f'{n}1111111-1111-1111-1111-111111111111', customer_code='KTD-000001', kind=kind, result=result, reason=reason,
                          error=svc.WHY.get(reason), created_at=datetime.now(timezone.utc))
                for n, (kind, result, reason) in enumerate([('collect.remind1', 'sent', None), ('repurchase.offer', 'no_chat', 'app_sent')])])
    db.commit()
    login(phone, boss, PASSWORD, '/viec-one-giao')
    no_side_scroll(phone)
    phone.screenshot(path=str(tmp_path / 'trang.png'), full_page=True)
    phone.locator('#nhan-debt button[role=switch]').click()
    phone.get_by_role('status').wait_for()
    assert phone.locator('#nhan-debt button[role=switch]').get_attribute('aria-checked') == 'false'
    no_side_scroll(phone)
    db.expire_all()
    assert svc.config(db).take_debt is False
