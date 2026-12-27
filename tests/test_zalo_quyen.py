"""Trợ lý Zalo · Quyền theo vai trò (TUẤN duyệt 27/12/2026, đợt 2): bảng ô tick, thu hẹp + cấp thêm, điều phối ra lệnh đội AI."""
import re

import pytest
from sqlalchemy import select

from app import truong_nhom as tn, truong_nhom_chat as tnc, zalo_phan_tich as pt, zalo_quyen as zq, zalo_tra_cuu as tc
from app.models import AuditLog, Customer, SalesOrder, ServiceTicket, VirtualAgentLog, ZaloTroLy
from test_doi_ai import zalo_on  # noqa: F401
from test_truong_nhom_chat import ticket
from test_web import service_login


@pytest.fixture
def ppl(db, make_user):
    db.add_all([Customer(code='KTD-000001', name='Minh Phát', search_text='minh phat', address='58 Mã Lò'),
                Customer(code='KTD-000002', name='Bình Minh', search_text='binh minh')])
    db.add(ZaloTroLy(id=1, enabled=True))
    db.commit()
    tn._last['sync'] = None
    p = {r: make_user('zq.' + r, r) for r in ('director', 'finance', 'sales', 'dispatcher', 'warehouse', 'technician', 'reception')}
    p['phong'] = make_user('zq.phong', 'technician')
    p['phong'].full_name, p['technician'].full_name = 'Đoàn Cảnh Phong', 'Nguyễn Bình Thạnh'
    p['multi'] = make_user('zq.multi', 'sales', 'finance', 'dispatcher')
    db.commit()
    return p


def tick(db, user, **cells):
    """cells: 'nhom__vai_tro'=True/False trên nền mặc định."""
    table = zq.saved(db.get(ZaloTroLy, 1))
    on = {f'{g}.{r}' for g, rs in table.items() for r, v in rs.items() if v}
    for k, v in cells.items():
        key = k.replace('__', '.')
        (on.add if v else on.discard)(key)
    return zq.save(db, user, on)


def tools(db, user):
    q = zq.for_user(db, user)
    return [t['function']['name'] for t in tc.build(db, user, q)[0]]


def test_mac_dinh_giu_nguyen_quyen_cu(db, ppl):
    for role in ('finance', 'sales', 'dispatcher', 'warehouse', 'technician', 'reception', 'director'):
        u = ppl[role]
        assert tools(db, u) == [t['function']['name'] for t in tc.build(db, u)[0]], role
        assert pt.rights(u, zq.for_user(db, u)) == pt.rights(u), role
    m = {r['key']: r for r in zq.matrix(db)}
    assert [c['kind'] for c in m['lai_gop']['cells']] == ['co', 'khong', 'khong', 'khong', 'khong']
    assert [c['kind'] for c in m['ra_lenh']['cells']] == ['khong', 'khong', 'box', 'khong', 'khong']


def test_tat_o_thu_hep_quyen(db, ppl):
    tick(db, ppl['director'], cong_no__finance=False, tra_cuu__technician=False, phan_tich__sales=False)
    assert 'no_khach' not in tools(db, ppl['finance']) and 'doanh_thu' in tools(db, ppl['finance'])
    assert tools(db, ppl['technician']) == []
    assert not pt.build(db, ppl['sales'], zq.for_user(db, ppl['sales']))[0]
    # nhiều vai trò: cộng quyền; giám đốc luôn đủ
    assert 'no_khach' not in tools(db, ppl['multi']) and 'no_khach' in tools(db, ppl['director'])
    # lễ tân không có ô trong bảng: giữ quyền app
    assert tools(db, ppl['reception']) == [t['function']['name'] for t in tc.build(db, ppl['reception'])[0]]
    log = db.scalars(select(AuditLog).where(AuditLog.action == 'zalo_tro_ly.role_rights')).all()
    assert len(log) == 1 and log[0].after['cong_no']['finance'] is False


def test_cap_them_kinh_doanh_xem_no_khach_minh_ban(db, ppl):
    s = ppl['sales']
    assert 'no_khach' not in tools(db, s)
    tick(db, ppl['director'], cong_no__sales=True)
    assert 'no_khach' in tools(db, s)
    db.add(SalesOrder(number='DB-26-00001', customer_code='KTD-000001', created_by=s.id, status='DA_CHOT', subtotal=0, vat_total=0, total=0, receivable=0))
    db.commit()
    tool = tc.build(db, s, zq.for_user(db, s))[1]['no_khach']
    assert tool(dict(ma_khach='KTD-000001'))['khach'] == 'Minh Phát'
    assert 'chưa từng bán' in tool(dict(ma_khach='KTD-000002'))['loi']


def test_cap_them_dieu_phoi_xem_doanh_thu_ca_cong_ty(db, ppl):
    d = ppl['dispatcher']
    assert 'doanh_thu' not in tools(db, d)
    tick(db, ppl['director'], doanh_thu__dispatcher=True)
    q = zq.for_user(db, d)
    out = tc.build(db, d, q)[1]['doanh_thu'](dict(ky='thang_nay'))
    assert 'tong_doanh_thu_chua_vat' in out and 'loi' not in out
    assert pt.rights(d, q)['money_all'] and not pt.rights(d, q)['profit']


def test_trang_quyen_chi_giam_doc(client, db, ppl):
    csrf = service_login(client, ppl['director'])
    html = client.get('/zalo/tro-ly?tab=quyen').text
    assert 'Quyền theo vai trò' in html and 'name="o" value="cong_no.sales"' in html and 'Không bao giờ làm' in html
    r = client.post('/zalo/tro-ly/quyen', data=dict(csrf=csrf, o=['tra_cuu.finance', 'ra_lenh.dispatcher']), follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].endswith('tab=quyen&luu=1')
    db.expire_all()
    t = zq.saved(db.get(ZaloTroLy, 1))
    assert t['tra_cuu']['finance'] and not t['tra_cuu']['sales'] and t['ra_lenh']['dispatcher'] and not t['gia']['finance']
    r = client.post('/zalo/tro-ly/quyen', data=dict(csrf=csrf, mac_dinh='1'), follow_redirects=False)
    db.expire_all()
    assert db.get(ZaloTroLy, 1).role_rights == {} and zq.saved(db.get(ZaloTroLy, 1))['tra_cuu']['sales']
    csrf = service_login(client, ppl['dispatcher'])
    assert client.post('/zalo/tro-ly/quyen', data=dict(csrf=csrf, o=['tra_cuu.finance'])).status_code == 403


def test_dieu_phoi_ra_lenh_doi_ai(db, ppl, zalo_on):
    d, gd = ppl['dispatcher'], ppl['director']
    q = zq.for_user(db, d)
    assert tnc.enabled(db, d, 'claude', q) and not tnc.enabled(db, d, 'api', q)
    assert not tnc.enabled(db, ppl['sales'], 'claude', zq.for_user(db, ppl['sales']))
    assert 'cho điều phối' in tnc.rule(d, '27/12/2026') and 'cho giám đốc' in tnc.rule(gd, '27/12/2026')
    crew = dict(dp=d)
    t = ticket(db, crew, ppl['phong'])
    short = re.sub(r'\D', '', t.number)[-4:]
    out = tnc.tool_assign(db, d, short, 'Thạnh', 'đổi phiếu đó qua Thạnh')
    assert out['da_giao'] == t.number and out['tho_cu'] == 'Đoàn Cảnh Phong'
    entry = db.scalar(select(VirtualAgentLog).where(VirtualAgentLog.action == 'DOI_NGUOI'))
    assert entry.actor_id == d.id and entry.reason.startswith(f'Điều phối {d.full_name} nhắn Zalo')
    other = ppl['multi']  # điều phối khác không hoàn tác lệnh của người này
    assert 'Không có lần đổi thợ' in tnc.tool_undo(db, other)['loi']
    assert tnc.tool_undo(db, d)['da_hoan_tac'] == t.number
    db.expire_all()
    assert db.get(ServiceTicket, t.id).assignee_id == ppl['phong'].id
    tick(db, gd, ra_lenh__dispatcher=False)
    assert not tnc.enabled(db, d, 'claude', zq.for_user(db, d))
