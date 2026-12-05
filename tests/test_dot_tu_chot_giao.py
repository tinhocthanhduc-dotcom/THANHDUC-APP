"""Dot tự chốt đơn + tự giao việc (TUẤN 05/12/2026). Dữ liệu giả.

Thành công, hết tồn, vượt công nợ, khách trả lời mơ hồ / xin giảm giá, không có người phù hợp, tin lặp.
"""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app import dot, sales_orders, service_self_claim
from app.models import AttendancePunch, AuditLog, Customer, SalesOrder, ServiceTicket, ZaloAutoAction, ZaloChat, ZaloMessage
from app.schemas import SalesOrderIn
from test_dot_van_hanh import ctx, dot_on, _n  # noqa: F401
from test_my_work import NOW, people, purchase_people  # noqa: F401
from test_technician_stock import held  # noqa: F401

AUTO = ('ban_hang.tu_chot', 'phan_cong.giao', 'phan_cong.tu_giao')


def _setup(ctx, *, qty=2, fulfillment='THO_GIAO', payment='TRA_NGAY', switches=AUTO):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    for code in switches:
        dot.set_permission(db, p['director'], code, True, None)
    o = sales_orders.create(db, p['sales'], SalesOrderIn(customer_code='KTD-000001', fulfillment=fulfillment, payment_term=payment,
                            lines=[dict(kind='HANG', product_code='TD-0001', warehouse_code='K58', qty=qty, unit_price=150000, vat_rate=8)]))
    chat = db.scalar(select(ZaloChat).where(ZaloChat.chat_id == 'kh-1'))
    if chat is None:
        chat = ZaloChat(chat_id='kh-1', chat_type='PRIVATE', display_name='Khách thử', customer_code='KTD-000001')
        db.add(chat)
        db.commit()
    return o, chat


def _msg(ctx, chat, text):  # noqa: F811
    m = ZaloMessage(chat_pk=chat.id, direction='IN', kind='text', text=text, status='DA_NHAN',
                    message_at=datetime.now(UTC) + timedelta(seconds=5))
    ctx['db'].add(m)
    ctx['db'].commit()
    return m


def _body(o, m, qty=2, total=None, how='THO_GIAO'):
    return dict(phien_ban=o.version, ma_tin_zalo=m.id, mat_hang=[dict(ma_hang='TD-0001', so_luong=str(qty))],
                tong_cong_gom_vat=324000 * qty // 2 if total is None else total, cach_nhan=how)


def _clock_in(db, user):
    db.add(AttendancePunch(user_id=user.id, kind='IN', at=NOW - timedelta(hours=2), source='APP', off_hours=False))
    db.commit()


def _post(ctx, o, body, rid):  # noqa: F811
    return ctx['post'](f'/dot/v1/don-ban/{o.id}/tu-chot', body, rid)


def test_mac_dinh_tat_va_khong_nam_trong_bat_tat_ca(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    o, chat = _setup(ctx, switches=())
    dot.enable_all_operational(db, p['director'])
    m = _msg(ctx, chat, 'Ok em chốt đơn nhé')
    r = _post(ctx, o, _body(o, m), 'dot-tc-0001')
    assert r.status_code == 403 and r.json()['error'] == 'DOT_PERMISSION'
    db.expire_all()
    assert db.get(SalesOrder, o.id).status == 'NHAP'


def test_chot_thanh_cong_roi_tu_giao_va_tin_lap(ctx, monkeypatch):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    _clock_in(db, p['technician'])
    _clock_in(db, p['other_tech'])
    o, chat = _setup(ctx)
    m = _msg(ctx, chat, 'Ok em, anh đồng ý, giao giúp anh nhé')
    first = _body(o, m)
    r = _post(ctx, o, first, 'dot-tc-0001')
    assert r.status_code == 201, r.text
    out = r.json()
    assert out['ket_qua'] == 'DA_CHOT' and out['giao_viec']['ket_qua'] == 'DA_GIAO' and out['giao_viec']['hen_gio'] is None
    db.expire_all()
    order = db.get(SalesOrder, o.id)
    assert order.status == 'DA_CHOT' and order.delivery_assignee_id in (p['technician'].id, p['other_tech'].id)
    assert order.confirmed_by == dot.dot_user(db).id
    # Gửi lại cùng mã: kết quả cũ. Cùng tin nhưng mã khác (tin lặp): không chốt / giao thêm.
    rr = _post(ctx, o, first, 'dot-tc-0001')
    assert rr.json().get('lap_lai') is True, rr.text
    r = _post(ctx, o, first, 'dot-tc-0002')
    assert r.json()['ket_qua'] == 'TIN_LAP'
    # Khách nhắn "ok" lần nữa (tin mới): đơn đã chốt, không làm gì thêm
    m2 = _msg(ctx, chat, 'ok em')
    assert _post(ctx, o, _body(o, m2), 'dot-tc-0003').json()['ket_qua'] == 'DA_XU_LY'
    assert _n(db, SalesOrder) == 1
    decisions = [x.decision for x in db.scalars(select(ZaloAutoAction).order_by(ZaloAutoAction.id))]
    assert decisions.count('TU_CHOT') == 1 and decisions.count('TU_GIAO') == 1
    logs = [x.after['ket_qua'] for x in db.scalars(select(AuditLog).where(AuditLog.action == 'dot.tu_chot.quyet_dinh').order_by(AuditLog.id))]
    assert logs == ['DA_CHOT', 'TIN_LAP', 'DA_XU_LY']
    db.expire_all()
    assert not db.get(ZaloChat, chat.id).ai_hold


def test_het_ton_chuyen_nguoi_khong_chot(ctx):  # noqa: F811
    db = ctx['db']
    o, chat = _setup(ctx, qty=50)
    m = _msg(ctx, chat, 'Đồng ý, chốt đơn em nhé')
    r = _post(ctx, o, _body(o, m, qty=50), 'dot-tc-0001')
    assert r.status_code == 201 and r.json()['ket_qua'] == 'CHUYEN_NGUOI' and 'Hết tồn' in r.json()['ly_do']
    db.expire_all()
    assert db.get(SalesOrder, o.id).status == 'NHAP' and 'giao_viec' not in r.json()
    chat = db.get(ZaloChat, chat.id)
    assert chat.ai_hold and 'Hết tồn' in chat.ai_pause_reason
    assert db.scalar(select(ZaloAutoAction.decision)) == 'CHUYEN_NGUOI'


def test_vuot_cong_no_chuyen_nguoi(ctx):  # noqa: F811
    db = ctx['db']
    c = db.get(Customer, 'KTD-000001')
    c.allow_debt, c.credit_limit = True, 100000
    db.commit()
    o, chat = _setup(ctx, payment='CONG_NO')
    m = _msg(ctx, chat, 'Ok chốt đơn, cuối tháng anh chuyển')
    r = _post(ctx, o, _body(o, m), 'dot-tc-0001')
    assert r.json()['ket_qua'] == 'CHUYEN_NGUOI' and 'công nợ' in r.json()['ly_do'].lower()
    db.expire_all()
    order = db.get(SalesOrder, o.id)
    assert order.status == 'NHAP' and order.credit_override_by is None


def test_mo_ho_giam_gia_sai_tong_sai_khach_deu_chuyen_nguoi(ctx):  # noqa: F811
    db = ctx['db']
    cases = [('Để anh xem lại rồi báo em', {}), ('Bớt chút giá được không em', {}), ('Ok em', dict(total=300000)),
             ('Ok em', dict(qty=3)), ('Ok em', dict(how='TAI_QUAY'))]
    for i, (text, kw) in enumerate(cases):
        o, chat = _setup(ctx)
        chat.ai_hold = False
        db.commit()
        m = _msg(ctx, chat, text)
        body = _body(o, m, **{k: v for k, v in kw.items() if k != 'qty'})
        if 'qty' in kw:
            body['mat_hang'][0]['so_luong'] = str(kw['qty'])
        r = _post(ctx, o, body, f'dot-tc-mh-{i:04d}')
        assert r.json()['ket_qua'] == 'CHUYEN_NGUOI', (text, kw, r.text)
        db.expire_all()
        assert db.get(SalesOrder, o.id).status == 'NHAP'
    # Hội thoại gắn khách khác: không xác minh được khách
    db.add(Customer(code='KTD-000002', name='Khách khác', search_text='khach khac'))
    other = ZaloChat(chat_id='kh-2', chat_type='PRIVATE', display_name='Khác', customer_code='KTD-000002')
    db.add(other)
    db.commit()
    o, _ = _setup(ctx)
    m = _msg(ctx, other, 'Ok chốt nhé')
    r = _post(ctx, o, _body(o, m), 'dot-tc-khac-0001')
    assert r.json()['ket_qua'] == 'CHUYEN_NGUOI' and 'xác minh' in r.json()['ly_do']


def test_khong_co_nguoi_phu_hop_vao_hang_cho(ctx, monkeypatch):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    # Không ai chấm công vào ca trong giờ làm → không giao, vào hàng chờ, không hứa giờ
    o, chat = _setup(ctx)
    m = _msg(ctx, chat, 'Đồng ý, giao giúp em')
    out = _post(ctx, o, _body(o, m), 'dot-tc-0001').json()
    assert out['ket_qua'] == 'DA_CHOT' and out['giao_viec']['ket_qua'] == 'HANG_CHO' and out['giao_viec']['nguoi'] is None
    db.expire_all()
    assert db.get(SalesOrder, o.id).delivery_assignee_id is None
    # Thợ đã vào ca nhưng đủ việc: vẫn vào hàng chờ
    _clock_in(db, p['technician'])
    _clock_in(db, p['other_tech'])
    monkeypatch.setattr(service_self_claim, 'open_jobs', lambda session, uid: 99)
    r = ctx['post'](f'/dot/v1/don-ban/{o.id}/tu-giao', {}, 'dot-tg-0001')
    assert r.json()['ket_qua'] == 'HANG_CHO'


def test_tu_giao_phieu_dich_vu_moi_va_tat_cong_tac(ctx):  # noqa: F811
    db, p = ctx['db'], ctx['p']
    dot.enable_all_operational(db, p['director'])
    _clock_in(db, p['technician'])
    _clock_in(db, p['other_tech'])
    body = dict(ma_khach='KTD-000001', loai='SUA_TAI_CHO', mo_ta='Máy in kẹt giấy')
    # Chưa bật tự giao: phiếu tạo xong vẫn chờ điều phối
    r = ctx['post']('/dot/v1/phieu-dich-vu', body, 'dot-dv-0001')
    assert r.status_code == 201 and 'giao_viec' not in r.json()
    dot.set_permission(db, p['director'], 'phan_cong.tu_giao', True, None)
    r = ctx['post']('/dot/v1/phieu-dich-vu', dict(body, mo_ta='Máy in mờ'), 'dot-dv-0002')
    assert r.json()['giao_viec']['ket_qua'] == 'DA_GIAO', r.text
    db.expire_all()
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.number == r.json()['ma_phieu']))
    assert t.assignee_id in (p['technician'].id, p['other_tech'].id) and t.status == 'DA_GIAO'
    # Tắt quyền giao tay thì tự giao cũng dừng (dùng lại quyền giao/đổi thợ)
    dot.set_permission(db, p['director'], 'phan_cong.giao', False, None)
    r = ctx['post']('/dot/v1/phieu-dich-vu', dict(body, mo_ta='Máy in kêu'), 'dot-dv-0003')
    assert r.status_code == 201 and 'giao_viec' not in r.json()
