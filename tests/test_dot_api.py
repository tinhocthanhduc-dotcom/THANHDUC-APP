"""Dot · Tích hợp (TUẤN 05/12/2026): khóa riêng + bảng quyền mặc định tắt + tạo trọn phiếu Mực định kỳ một transaction.

Dữ liệu giả: khách KTD-000001, hàng TD-0001/TD-0002 của fixture chung.
"""
import json
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import ai_agent, dot, dot_sign
from app.config import get_settings
from app.errors import BusinessError
from app.models import AiKey, AuditLog, DotPermission, DotRequest, PartRequest, ServiceTicket, User
from test_my_work import people, purchase_people  # noqa: F401
from test_web import service_login

URL = '/dot/v1/muc-dinh-ky'
BODY = dict(ma_khach='KTD-000001', ngay_giao='2026-10-19', ca_giao='SANG', ghi_chu='Khách gọi lúc 9h',
            dong=[dict(ma_hang='TD-0002', so_luong=2, don_gia_chua_vat=150000),
                  dict(ma_hang='TD-0001', so_luong=1, don_gia_chua_vat=99999, vat=10)])


@pytest.fixture(autouse=True)
def dot_on(monkeypatch):
    monkeypatch.setattr(get_settings(), 'dot_enabled', True)


def _key(db, p, enable=True):
    raw = ai_agent.create_key(db, p['director'], 'dot')
    if enable:
        dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', True, None)
    return raw


def _count(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def _headers(raw, method, path, data=b'', rid='', ts=None, secret=None):
    ts = str(int(time.time()) if ts is None else ts)
    h = {'Authorization': 'Bearer ' + raw, 'X-Dot-Timestamp': ts, 'cf-ray': 'gia-lap-internet',
         'X-Dot-Signature': dot_sign.sign(secret or dot_sign.signing_secret(raw), ts, method, path, rid, data)}
    if rid:
        h['Idempotency-Key'] = rid
    return h


def _post(client, raw, rid='dot-req-0001', body=BODY, **kw):
    data = json.dumps(body).encode()
    return client.post(URL, content=data, headers={**_headers(raw, 'POST', URL, data, rid, **kw), 'Content-Type': 'application/json'})


def _get(client, raw, path='/dot/v1/quyen'):
    return client.get(path, headers=_headers(raw, 'GET', path))


def test_tao_tron_phieu_muc_mot_lan(client, db, people):  # noqa: F811
    p = people
    h = _key(db, p)
    r = _post(client, h)
    assert r.status_code == 201, r.text
    out = r.json()
    # 2 × 150.000 (VAT 8%) + 1 × 99.999 (VAT 10%)
    assert (out['tong_chua_vat'], out['tien_vat'], out['tong_cong']) == (399999, 24000 + 10000, 433999)
    assert out['lap_lai'] is False and out['ca_giao'] == 'SANG' and len(out['yeu_cau_kho']) == 2
    t = db.get(ServiceTicket, out['phieu_id'])
    assert t.number == out['ma_phieu'] and t.kind == 'MUC_DINH_KY' and t.appointment_slot == 'SANG'
    assert t.billing == 'THU_TIEN' and [(x.kind, x.qty, x.unit_price) for x in t.lines] == [('PHI', 2, 150000), ('PHI', 1, 99999)]
    assert 'Khách gọi lúc 9h' in t.symptom
    reqs = db.scalars(select(PartRequest).where(PartRequest.ticket_id == t.id).order_by(PartRequest.id)).all()
    assert [(x.product_code, x.qty, x.status) for x in reqs] == [('TD-0002', 2, 'CHO_CAP'), ('TD-0001', 1, 'CHO_CAP')]
    # Đứng tên tài khoản Dot, không phải người dùng nào; tài khoản không đăng nhập được
    bot = db.scalar(select(User).where(User.username == dot.USERNAME))
    assert t.created_by == bot.id and bot.active is False and bot.full_name == dot.FULL_NAME
    log = db.scalar(select(AuditLog).where(AuditLog.action == 'dot.muc_dinh_ky.tao'))
    assert log.user_id == bot.id and log.after['request_id'] == 'dot-req-0001' and log.after['tong_cong'] == 433999
    # Chỉ ghi tiền tố khóa để biết khóa nào, không ghi khóa đầy đủ
    assert h not in str(log.after) and log.after['key'].startswith('tdai_')


def test_gui_lap_khong_tao_trung(client, db, people):  # noqa: F811
    h = _key(db, people)
    first = _post(client, h).json()
    again = _post(client, h)
    assert again.status_code == 200 and again.json() == {**first, 'lap_lai': True}
    assert _count(db, ServiceTicket) == 1 and _count(db, PartRequest) == 2 and _count(db, DotRequest) == 1
    # Cùng mã, nội dung khác: báo lỗi, không tạo gì
    other = dict(BODY, ca_giao='CHIEU')
    r = _post(client, h, body=other)
    assert r.status_code == 409 and r.json()['error'] == 'IDEMPOTENCY_MISMATCH'
    # Thiếu / sai mã yêu cầu
    assert _post(client, h, rid='').json()['error'] == 'REQUEST_ID_REQUIRED'
    assert _post(client, h, rid='ngan').status_code == 400
    # Mã mới là phiếu mới
    assert _post(client, h, rid='dot-req-0002', body=other).status_code == 201
    assert _count(db, ServiceTicket) == 2


def test_thieu_quyen_thu_hoi_va_khoa(client, db, people):  # noqa: F811
    p = people
    h = _key(db, p, enable=False)
    r = _post(client, h)
    assert r.status_code == 403 and r.json()['error'] == 'DOT_PERMISSION'
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', True, None)
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', False, None)  # thu hồi quyền
    assert _post(client, h).json()['error'] == 'DOT_PERMISSION'
    assert _count(db, ServiceTicket) == 0 and _count(db, DotRequest) == 0
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', True, None)
    ai_agent.set_paused(db, p['director'], True, 'dot')
    assert _post(client, h).status_code == 423
    ai_agent.set_paused(db, p['director'], False, 'dot')
    # Khóa AI khác không vào được cửa Dot; khóa Dot không mở được API của người dùng
    other = ai_agent.create_key(db, p['director'], 'growth-os')
    assert _post(client, other).status_code == 403
    for path in ('/customers', '/service-tickets', '/sales-orders'):
        assert client.get(path, headers={'Authorization': 'Bearer ' + h}, follow_redirects=False).status_code in (401, 403, 303, 307), path
    # Hết hạn 90 ngày
    key = db.scalar(select(AiKey).where(AiKey.agent == 'dot', AiKey.revoked_at.is_(None)))
    assert timedelta(days=89) < key.expires_at - key.created_at <= timedelta(days=90, minutes=1)
    key.expires_at = ai_agent._now() - timedelta(minutes=1)
    db.commit()
    assert _post(client, h).json()['error'] == 'AI_KEY_EXPIRED'
    # Tạo khóa mới (xoay vòng): khóa cũ và khóa ký cũ chết, khóa mới chạy
    fresh = ai_agent.create_key(db, p['director'], 'dot')
    assert _post(client, h).status_code == 401
    assert _post(client, fresh, secret=dot_sign.signing_secret(h)).json()['error'] == 'DOT_SIGNATURE'
    assert _post(client, fresh).status_code == 201
    ai_agent.revoke_key(db, p['director'], 'dot')
    assert _post(client, fresh, rid='dot-req-0009').status_code == 401
    assert _count(db, ServiceTicket) == 1


def test_chu_ky_va_cong_tac(client, db, people, monkeypatch):  # noqa: F811
    h = _key(db, people)
    data = json.dumps(BODY).encode()
    good = {**_headers(h, 'POST', URL, data, 'dot-req-0001'), 'Content-Type': 'application/json'}
    # Thiếu chữ ký, sai chữ ký, sửa thân sau khi ký, giờ cũ, đổi mã yêu cầu sau khi ký
    for bad in ({k: v for k, v in good.items() if k != 'X-Dot-Signature'}, {**good, 'X-Dot-Signature': '0' * 64},
                {**good, 'Idempotency-Key': 'dot-req-0002'}):
        r = client.post(URL, content=data, headers=bad)
        assert r.status_code == 401 and r.json()['error'] == 'DOT_SIGNATURE', r.text
    tampered = json.dumps(dict(BODY, ca_giao='CHIEU')).encode()
    assert client.post(URL, content=tampered, headers=good).json()['error'] == 'DOT_SIGNATURE'
    assert _post(client, h, ts=int(time.time()) - 3600).json()['error'] == 'DOT_TIMESTAMP'
    assert _count(db, ServiceTicket) == 0
    # Đúng khóa, đúng chữ ký, đi qua Internet: chạy được
    assert client.post(URL, content=data, headers=good).status_code == 201
    # Công tắc máy chủ tắt: không vào được dù khóa và chữ ký đúng
    monkeypatch.setattr(get_settings(), 'dot_enabled', False)
    assert _get(client, h).status_code == 503


def test_khoa_khac_van_chi_dung_trong_may_chu(client, db, people):  # noqa: F811
    raw = ai_agent.create_key(db, people['director'], 'growth-os')
    r = client.get('/marketing/v1/products', headers={'Authorization': 'Bearer ' + raw, 'cf-ray': 'x'})
    assert r.status_code == 403 and r.json()['error'] == 'AI_LOCAL_ONLY'


def test_vi_du_anh_tuan_5_hop(client, db, people):  # noqa: F811
    # 5 hộp × 120.000 = 600.000 trước VAT; bỏ trống thuế suất = mức mặc định của app (8%) → 648.000
    h = _key(db, people)
    body = dict(BODY, dong=[dict(ma_hang='TD-0002', so_luong=5, don_gia_chua_vat=120000)])
    out = _post(client, h, body=body).json()
    assert (out['tong_chua_vat'], out['tien_vat'], out['tong_cong']) == (600000, 48000, 648000)
    t = db.get(ServiceTicket, out['phieu_id'])
    assert [(x.amount, x.vat_amount, x.vat_rate) for x in t.lines] == [(600000, 48000, 8)]
    # Thuế suất khác gửi theo dòng: không cố định 8%
    body = dict(BODY, dong=[dict(ma_hang='TD-0002', so_luong=5, don_gia_chua_vat=120000, vat=10)])
    assert _post(client, h, rid='dot-req-0010', body=body).json()['tong_cong'] == 660000
    assert _post(client, h, rid='dot-req-0011', body=dict(body, dong=[dict(body['dong'][0], vat=7)])).status_code == 422


def test_loi_giua_chung_khong_sot_gi(client, db, people, monkeypatch):  # noqa: F811
    h = _key(db, people)
    bad = dict(BODY, dong=[BODY['dong'][0], dict(ma_hang='TD-9999', so_luong=1, don_gia_chua_vat=1000)])
    r = _post(client, h, body=bad)
    assert r.status_code == 400 and r.json()['error'] == 'BAD_PRODUCT'
    assert (_count(db, ServiceTicket), _count(db, PartRequest), _count(db, DotRequest)) == (0, 0, 0)
    # Khách không tồn tại, hẹn đã qua
    assert _post(client, h, body=dict(BODY, ma_khach='KTD-999999')).json()['error'] == 'BAD_CUSTOMER'
    assert _post(client, h, body=dict(BODY, ngay_giao='2026-10-01')).json()['error'] == 'BAD_APPOINTMENT'
    # Hỏng ở bước cuối (ghi tiền): phiếu, yêu cầu kho, mã yêu cầu đều không còn
    from app import service_charges

    def boom(*a, **k):
        raise RuntimeError('mất kết nối giữa chừng')
    real = service_charges.set_charges_in_tx
    monkeypatch.setattr(service_charges, 'set_charges_in_tx', boom)
    key = db.scalar(select(AiKey).where(AiKey.agent == 'dot', AiKey.revoked_at.is_(None)))
    with pytest.raises(RuntimeError):
        dot.create_ink_ticket(db, key, 'dot-req-0001', dot.InkTicketIn(**BODY))
    assert (_count(db, ServiceTicket), _count(db, PartRequest), _count(db, DotRequest)) == (0, 0, 0)
    monkeypatch.setattr(service_charges, 'set_charges_in_tx', real)
    # Mã yêu cầu chưa bị "đốt": gửi lại sau khi sửa thì tạo được
    assert _post(client, h).status_code == 201


def test_bang_quyen_mac_dinh_tat_va_nhay_cam_rieng(client, db, people):  # noqa: F811
    p = people
    h = _key(db, p, enable=False)
    rows = _get(client, h).json()['quyen']
    assert rows and not any(x['bat'] for x in rows)
    sensitive = {x['ma'] for x in rows if x['nhay_cam']}
    assert sensitive == {'nguoi_dung.doi_quyen', 'hang_loat.huy', 'hoa_don.xuat', 'tien.duyet_chi'}
    with pytest.raises(BusinessError) as e:
        dot.set_permission(db, p['sales'], 'muc_dinh_ky.tao', True, None)
    assert e.value.code == 'FORBIDDEN'
    with pytest.raises(BusinessError) as e:
        dot.set_permission(db, p['director'], 'tien.duyet_chi', True, None)
    assert e.value.code == 'NOT_READY'
    n = sum(1 for c in dot.PERMISSIONS if c[4] and not c[3] and c[0] not in dot.MANUAL)
    assert dot.enable_all_operational(db, p['director']) == n == 13
    rows = {x['ma']: x for x in _get(client, h).json()['quyen']}
    assert rows['muc_dinh_ky.tao']['bat'] and not any(rows[c]['bat'] for c in sensitive)
    # Hai người bấm cùng lúc: phiên bản cũ bị từ chối
    with pytest.raises(BusinessError) as e:
        dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', False, 0)
    assert e.value.code == 'VERSION_CONFLICT'
    assert dot.disable_all(db, p['director']) == n and not db.get(DotPermission, 'muc_dinh_ky.tao').enabled
    logs = db.scalars(select(AuditLog.after).where(AuditLog.action == 'dot.permission').order_by(AuditLog.id)).all()
    assert [x['enabled'] for x in logs] == [True] * n + [False] * n


def test_man_giam_doc_bat_tat_quyen(client, db, people, make_user):  # noqa: F811
    p = people
    csrf = service_login(client, p['director'])
    html = client.post('/tro-ly-ai/khoa/tao', data={'csrf': csrf, 'tro_ly': 'dot'}, follow_redirects=True).text
    assert 'Khóa ký yêu cầu của Dot' in html
    raw = html.split('id="ai-key-value">')[1].split('<')[0]
    assert dot_sign.signing_secret(raw) in html
    html = client.get('/tro-ly-ai').text
    assert 'Quyền của Dot' in html and 'Bật tất cả vận hành' in html and 'Làm ở bản sau' in html
    assert dot_sign.signing_secret(raw) not in html and raw not in html
    r = client.post('/tro-ly-ai/dot/quyen', data={'csrf': csrf, 'quyen': 'muc_dinh_ky.tao', 'bat': '1', 'version': '0'}, follow_redirects=False)
    assert r.status_code == 303 and db.get(DotPermission, 'muc_dinh_ky.tao').enabled
    # Tài khoản Dot không hiện trong danh sách tài khoản
    from app import users
    admin = make_user('quan-tri', 'admin')
    assert dot.USERNAME not in [u.username for u in users.search(db, admin)]
    csrf = service_login(client, p['dispatcher'])
    r = client.post('/tro-ly-ai/dot/bat-van-hanh', data={'csrf': csrf}, follow_redirects=False)
    assert r.status_code == 403


def test_tat_quyen_thi_gui_lai_cung_bi_tu_choi(client, db, people):  # noqa: F811
    p = people
    h = _key(db, p)
    first = _post(client, h)
    assert first.status_code == 201
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', False, None)
    r = _post(client, h)  # cùng mã, cùng nội dung: trước đây trả kết quả cũ, giờ phải bị chặn
    assert r.status_code == 403 and r.json()['error'] == 'DOT_PERMISSION' and 'ma_phieu' not in r.text
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', True, None)
    again = _post(client, h)
    assert again.status_code == 200 and again.json()['ma_phieu'] == first.json()['ma_phieu']
    assert _count(db, ServiceTicket) == 1


def test_hai_yeu_cau_cung_luc_chi_tao_mot_phieu(db, people):  # noqa: F811
    import threading
    from app.db import get_session

    _key(db, people)
    key_id = db.scalar(select(AiKey.id).where(AiKey.agent == 'dot', AiKey.revoked_at.is_(None)))
    dot.dot_user(db)
    gate = threading.Barrier(2)
    results, errors = [], []

    def run():
        gen = get_session()
        session = next(gen)
        try:
            key = session.get(AiKey, key_id)
            gate.wait(timeout=10)
            results.append(dot.create_ink_ticket(session, key, 'dot-cung-luc-01', dot.InkTicketIn(**BODY)))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            gen.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert len(results) == 2 and results[0]['ma_phieu'] == results[1]['ma_phieu']
    assert sorted(r['lap_lai'] for r in results) == [False, True]
    assert (_count(db, ServiceTicket), _count(db, PartRequest), _count(db, DotRequest)) == (1, 2, 1)


def test_cong_tac_doc_tu_bien_moi_truong(monkeypatch):
    # Compose truyền TD_DOT_ENABLED vào container (deploy/docker-compose.yml); mặc định tắt.
    from app.config import Settings
    monkeypatch.delenv('TD_DOT_ENABLED', raising=False)
    assert Settings(_env_file=None).dot_enabled is False
    for raw, want in (('true', True), ('false', False)):
        monkeypatch.setenv('TD_DOT_ENABLED', raw)
        assert Settings(_env_file=None).dot_enabled is want
    import pathlib
    compose = (pathlib.Path(__file__).resolve().parents[1] / 'deploy' / 'docker-compose.yml').read_text()
    assert 'TD_DOT_ENABLED: ${TD_DOT_ENABLED:-false}' in compose
