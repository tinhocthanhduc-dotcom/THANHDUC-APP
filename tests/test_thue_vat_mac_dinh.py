"""Thuế VAT mặc định đổi được trong Thiết lập tài chính (TUẤN duyệt 23/12/2026, chuẩn bị VAT 10% từ 01/01/2027).

Điều kiện xong: chỉ giám đốc đổi, có nhật ký; chứng từ MỚI theo thuế mới (bảng giá gồm VAT, dòng mới, Hỏi giá);
chứng từ đã lưu/đã gửi giữ thuế và chữ % của nó (Hỏi giá, báo giá sửa /bg); bảng giá giữ giá chưa VAT;
báo giá sửa đã Duyệt giá theo thuế cũ thì phải Duyệt lại trước khi gửi; phiếu dịch vụ còn dở được cập nhật thuế mới
giữ tiền chưa VAT; hợp đồng ký theo thuế cũ áp giá chưa VAT + thuế mới.
"""
import pytest
from sqlalchemy import select

from app import price_book as pb
from app import quick_quotes as qq
from app import repair_inspection as ri
from app import repair_quotes as rq
from app import vat, vat_cho
from app.errors import BusinessError
from app.models import AuditLog, ServiceTicket
from app.schemas import ServiceLineIn
from test_gui_bao_gia_sua import quoted  # noqa: F401
from test_kiem_tra_may import book  # noqa: F401
from test_mv1_workshop import onsite, photo  # noqa: F401
from test_my_work import people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401
from test_tk_tai_khoan import web_login
from test_xg1_workshop import holding, workshop  # noqa: F401
from test_bao_gia_nhanh import setup_book
from starlette.datastructures import FormData


def test_default_rate_director_only_and_new_documents_follow(db, make_user):
    boss = make_user('vat.boss', 'director')
    acc = make_user('vat.acc', 'finance')
    assert vat.current() == 8 and pb.with_vat(500000) == 540000
    assert ServiceLineIn(kind='PHI', description='Phí', qty=1, unit_price=100).vat_rate == 8
    with pytest.raises(BusinessError) as e:
        vat.save(db, acc, 10)
    assert e.value.status == 403
    db.rollback()
    with pytest.raises(BusinessError) as e:
        vat.save(db, boss, 7)
    assert e.value.code == 'BAD_VAT'
    db.rollback()
    assert vat.save(db, boss, '10') == 10
    # Giá bảng giá lưu chưa VAT: giá gồm VAT đổi theo, lãi giữ nguyên.
    assert vat.current() == 10 and pb.with_vat(500000) == 550000
    assert ServiceLineIn(kind='PHI', description='Phí', qty=1, unit_price=100).vat_rate == 10
    log = db.scalar(select(AuditLog).where(AuditLog.action == 'vat.default'))
    assert log.before == {'amount': 8} and log.after == {'amount': 10}
    # Lưu lần hai phải đúng phiên bản.
    with pytest.raises(BusinessError) as e:
        vat.save(db, boss, 8, version=99)
    assert e.value.code == 'VERSION_CONFLICT'


def test_quick_quote_keeps_rate_it_was_sent_with(db, make_user):
    boss = make_user('vat.hg', 'director')
    fuser, feed = setup_book(db, boss)
    kw = dict(model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='CUA_HANG')
    o = qq.parse_options(FormData([('cap_sid', str(fuser.id)), ('cap', f'{fuser.id}:1')]))
    old = qq.create(db, boss, options=o, **kw)
    assert old.vat_rate == 8
    box8 = qq.vat_total(old)
    vat.save(db, boss, 10)
    db.refresh(old)
    # Phiếu tháng 12 mở vào tháng 1: tách chưa VAT / thuế đúng như lúc gửi.
    assert qq.vat_total(old) == box8 and box8['rate'] == 8
    new = qq.create(db, boss, options=o, **kw)
    assert new.vat_rate == 10 and qq.vat_total(new)['rate'] == 10
    cell_old = next(ln for ln in old.lines if not ln.get('fee'))['cells']['1']['price']
    cell_new = next(ln for ln in new.lines if not ln.get('fee'))['cells']['1']['price']
    assert qq.ex_vat(cell_old, 8) == qq.ex_vat(cell_new, 10)  # cùng giá chưa VAT


def test_quick_quote_print_label(client, db, make_user):
    boss = make_user('vat.hgp', 'director')
    fuser, feed = setup_book(db, boss)
    o = qq.parse_options(FormData([('cap_sid', str(fuser.id)), ('cap', f'{fuser.id}:1')]))
    row = qq.create(db, boss, options=o, model_name='Canon LBP 2900', symptoms=['Kẹt giấy'], place='CUA_HANG')
    vat.save(db, boss, 10)
    page = client.get(f'/hg/{row.token}').text
    assert 'gồm VAT 8%' in page and 'gồm VAT 10%' not in page and vat.TERM_NOTE in page


def test_repair_quote_snapshot_rate_and_reapply(db, quoted):
    p, t, fuser, boss = quoted
    disp = p['dispatcher']
    v1 = rq.create(db, disp, t.id, t.version)
    assert v1.snapshot['vat_rate'] == 8 and v1.snapshot['chosen']['total'] == 486000
    vat.save(db, boss, 10)
    db.refresh(v1)
    assert v1.snapshot['vat_rate'] == 8 and v1.snapshot['chosen']['total'] == 486000  # đã gửi: không đổi
    db.refresh(t)
    # Phiếu còn dòng 8%: gửi lại phải Duyệt lại giá (không gửi 10% trong khi phiếu ghi 8%).
    with pytest.raises(BusinessError) as e:
        rq.create(db, disp, t.id, t.version)
    assert e.value.code == 'STALE_QUOTE'
    db.rollback()
    ri.apply(db, disp, t.id, t.version, {})
    db.refresh(t)
    v2 = rq.create(db, disp, t.id, t.version)
    assert v2.snapshot['vat_rate'] == 10 and v2.snapshot['chosen'] == dict(subtotal=450000, vat=45000, total=495000, warranty=3)


def test_open_ticket_vat_update_keeps_net(db, quoted):
    p, t, fuser, boss = quoted
    before = [(x.amount, x.vat_amount, x.vat_rate) for x in t.lines if x.vat_rate]
    assert before and all(r == 8 for _, _, r in before)
    with pytest.raises(BusinessError) as e:
        vat_cho.update_ticket(db, boss, t.id, t.version)
    assert e.value.code == 'NOTHING'
    db.rollback()
    vat.save(db, boss, 10)
    d = vat_cho.pending(db, boss)
    assert [x['row'].id for x in d['tickets']] == [t.id] and d['tickets'][0]['old'] == [8] and vat_cho.count(db) == d['count']
    with pytest.raises(BusinessError) as e:
        vat_cho.pending(db, p['technician'])
    assert e.value.status == 403
    db.refresh(t)
    with pytest.raises(BusinessError) as e:
        vat_cho.update_ticket(db, boss, t.id, t.version + 5)
    assert e.value.code == 'VERSION_CONFLICT'
    db.rollback()
    db.refresh(t)
    vat_cho.update_ticket(db, boss, t.id, t.version)
    db.expire_all()
    t = db.get(ServiceTicket, t.id)
    after = [(x.amount, x.vat_amount, x.vat_rate) for x in t.lines if x.vat_rate]
    assert [a for a, _, _ in after] == [a for a, _, _ in before]
    assert all(r == 10 and v == round(a * 10 / 100) for a, v, r in after)
    assert vat_cho.pending(db, boss)['tickets'] == []
    assert db.scalar(select(AuditLog).where(AuditLog.action == 'service_ticket.vat_update'))


def test_settings_page_and_web_save(client, db, make_user):
    boss = make_user('vat.web', 'director')
    acc = make_user('vat.webacc', 'finance')
    csrf = web_login(client, acc)
    page = client.get('/ghep-tai-chinh').text
    assert 'Thuế VAT mặc định' in page and 'Chỉ giám đốc đổi thuế VAT mặc định' in page
    assert client.post('/thue-vat', data={'csrf': csrf, 'vat_rate': '10'}, follow_redirects=False).status_code == 403
    client.cookies.clear()
    csrf = web_login(client, boss)
    r = client.post('/thue-vat', data={'csrf': csrf, 'vat_rate': '10'}, follow_redirects=False)
    assert r.status_code == 303 and 'vat_luu=10' in r.headers['location']
    assert vat.current() == 10
    page = client.get('/ghep-tai-chinh?vat_luu=10').text
    assert 'Đã đổi thuế VAT mặc định thành 10%' in page
    assert client.get('/thue-vat/cho-cap-nhat').status_code == 200


def test_contract_signed_at_old_rate_applies_net_plus_new_vat(db):
    from types import SimpleNamespace
    from app import contract_quotes as cq
    q = SimpleNamespace(snapshot={'models': [], 'loai': 2})
    assert cq.vat_rate(q) == 8
    q.snapshot['vat_rate'] = 10
    assert cq.vat_rate(q) == 10
    assert vat.snapshot_rate({}) == 8 and vat.snapshot_rate({'vat_rate': None}) is None
    assert vat.snapshot_rate([{'vat_rate': 10}, {'vat_rate': 10}]) == 10 and vat.snapshot_rate([{}, {'vat_rate': 10}]) is None
