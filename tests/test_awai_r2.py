"""Cổng AWAI R2 bản thử cách ly (TUẤN 02/12/2026): phong bì ký HMAC theo hồ sơ R2 của AWAI. Không gọi mạng, dữ liệu giả.

Khóa thử 32 byte 'T'/'R' chỉ để kiểm vector của AWAI, không bao giờ dùng cho môi trường thật.
"""
import json
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app import ai_agent, awai
from app import awai_outbound as ob
from app.config import get_settings
from app.errors import BusinessError
from app.models import AiKey, AuditLog, AwaiRequest, AwaiUserLink

from test_awai import FAKE_PHONE, on, shop  # noqa: F401 (fixture)

TK, RK = 'T' * 32, 'R' * 32
TASK_VECTOR = ('{"body":{"args":{"tu_khoa":"FIXTURE"},"tool":"tra_ton"},"exp":2000000060,"iat":2000000000,"id":"fixture-request-01",'
               '"kind":"task","subject":"fixture-subject-01","tenant":"thanhduc","v":"td-aw-read-r1"}')
RESULT_VECTOR = ('{"body":{"response":{"as_of":"2033-05-18T03:33:20Z","data":{"ma":"FIXTURE","ten":"Sample"},"mode":"READ",'
                 '"request_id":"fixture-request-01","tool":"tra_ton","user":{},"verify":{"method":"read"},"version":"fixture"},'
                 '"task_sha256":"2b7e840e3cb51140e8bad4c86c55474fb9e4fa3f0c295273291cc619febd4da9"},"exp":2000000060,'
                 '"iat":2000000000,"id":"fixture-request-01","kind":"result","subject":"fixture-subject-01","tenant":"thanhduc",'
                 '"v":"td-aw-read-r1"}')


@pytest.fixture
def keys(on):
    on.setenv('TD_AWAI_TASK_KEY', TK)
    on.setenv('TD_AWAI_RESULT_KEY', RK)
    get_settings.cache_clear()
    return on


def subject(db, shop, role):
    return db.scalar(select(AwaiUserLink.subject).where(AwaiUserLink.user_id == shop[role].id, AwaiUserLink.revoked_at.is_(None)))


_n = iter(range(1, 10 ** 6))


def task(sub, tool='toi_la_ai', args=None, now=None, **over):
    now = int(time.time()) if now is None else now
    env = dict(v='td-aw-read-r1', tenant='thanhduc', kind='task', id=f'r2-task-{next(_n):08d}-x', subject=sub, iat=now,
               exp=now + 60, body=dict(tool=tool, args=args or {}))
    env.update(over)
    return env


def send(db, env, key=TK, raw=None):
    raw = raw if raw is not None else json.dumps(env, ensure_ascii=False)
    return ob.handle(db, raw, ob.sign(env, key.encode()))


def test_vector_aw_khop():
    t, r = json.loads(TASK_VECTOR), json.loads(RESULT_VECTOR)
    import hashlib
    assert hashlib.sha256(ob.canonical(t)).hexdigest() == '2b7e840e3cb51140e8bad4c86c55474fb9e4fa3f0c295273291cc619febd4da9'
    assert ob.sign(t, TK.encode()) == '1fc77ef2c9a5df338ad85c13aa4a88f8f2adbf1f75d265722a56db723b94d979'
    assert hashlib.sha256(ob.canonical(r)).hexdigest() == 'dbcd92195ffe2ec4c7e61c207714e7519dd7a428d8c5cff9ee2ac05e28bb93ca'
    assert ob.sign(r, RK.encode()) == 'f00adc5fcac636bb0d73910c6b21c246a85d604634954d5239187582d4eb63ee'
    # Vector qua được bộ kiểm của mình ở đồng hồ cố định now=2000000000
    ob.check_envelope(t, 'task', 2000000000)
    ob.verify_result(t, r, 'f00adc5fcac636bb0d73910c6b21c246a85d604634954d5239187582d4eb63ee', RK.encode(), 2000000000)


def test_vector_kiem_chu_ky_task(keys):
    env = ob.verify_task(TASK_VECTOR, '1fc77ef2c9a5df338ad85c13aa4a88f8f2adbf1f75d265722a56db723b94d979', now=2000000000)
    assert env['body']['tool'] == 'tra_ton'
    with pytest.raises(BusinessError) as e:
        ob.verify_task(TASK_VECTOR, '1fc77ef2c9a5df338ad85c13aa4a88f8f2adbf1f75d265722a56db723b94d978', now=2000000000)
    assert e.value.code == 'AWAI_SIGNATURE'


def test_hai_chieu_dung_quyen(keys, shop, db):
    t = task(subject(db, shop, 'finance'), 'no_khach', {'ma_khach': 'KTD-000001'})
    result, sig = send(db, t)
    ob.verify_result(t, result, sig, RK.encode(), int(time.time()))
    r = result['body']['response']
    assert r['data']['khach'] == 'Công ty Thử Nghiệm' and r['request_id'] == t['id'] and r['mode'] == 'READ'
    # khóa nội bộ không nằm trong kết quả
    assert 'tdai_' not in json.dumps(result) and 'tdu_' not in json.dumps(result)
    # kết quả ký bằng khóa result, không phải khóa task
    with pytest.raises(BusinessError):
        ob.verify_result(t, result, ob.sign(result, TK.encode()), RK.encode(), int(time.time()))


def test_chu_ky_sai_het_han_tenant_kich_thuoc(keys, shop, db):
    sub = subject(db, shop, 'finance')
    for env, key, code in ((task(sub), 'X' * 32, 'AWAI_SIGNATURE'),
                           (task(sub), RK, 'AWAI_SIGNATURE'),  # ký nhầm khóa chiều về
                           (task(sub, now=int(time.time()) - 120), TK, 'AWAI_EXPIRED'),
                           (task(sub, now=int(time.time()) + 60), TK, 'AWAI_EXPIRED'),
                           (task(sub, exp=int(time.time()) + 600), TK, 'AWAI_EXPIRED'),
                           (task(sub, tenant='khac-cong-ty'), TK, 'AWAI_TENANT'),
                           (task(sub, kind='result'), TK, 'AWAI_ENVELOPE'),
                           (task(sub, id='ngan'), TK, 'AWAI_ENVELOPE'),
                           (task(sub, iat='2000000000'), TK, 'AWAI_ENVELOPE'),
                           (task(sub, iat=True), TK, 'AWAI_ENVELOPE')):
        with pytest.raises(BusinessError) as e:
            send(db, env, key)
        assert e.value.code == code, (env, e.value.code)
    extra = {**task(sub), 'role': 'director'}  # trường thừa trong phong bì
    with pytest.raises(BusinessError) as e:
        send(db, extra)
    assert e.value.code == 'AWAI_ENVELOPE'
    big = task(sub, 'tra_ton', {'tu_khoa': 'x' * (70 * 1024)})
    with pytest.raises(BusinessError) as e:
        send(db, big)
    assert e.value.code == 'AWAI_TOO_LARGE'
    with pytest.raises(BusinessError) as e:
        ob.handle(db, '{"a": NaN}', '0' * 64)
    assert e.value.code == 'AWAI_ENVELOPE'
    # không phong bì nào chạy công cụ; mỗi lần từ chối có nhật ký
    assert db.scalar(select(func.count()).select_from(AwaiRequest)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == 'ai.awai_reject')) >= 12


def test_lap_id_khong_chay_lai(keys, shop, db):
    t = task(subject(db, shop, 'finance'), 'tra_ton', {'tu_khoa': 'TD-0001'})
    first, _ = send(db, t)
    assert 'response' in first['body']
    again, sig = send(db, t)
    assert again['body']['error']['code'] == 'AWAI_REPLAY'
    ob.verify_result(t, again, sig, RK.encode(), int(time.time()))  # lỗi cũng được ký, khớp task
    assert db.scalar(select(func.count()).select_from(AwaiRequest).where(AwaiRequest.request_id == t['id'])) == 1


def test_subject_la_thu_hoi_het_han(keys, shop, db):
    r, _ = send(db, task('tds-khong-co-ai-ca-0000'))
    assert r['body']['error']['code'] == 'AWAI_USER'
    sub = subject(db, shop, 'sales')
    link = db.scalar(select(AwaiUserLink).where(AwaiUserLink.subject == sub))
    awai.revoke_link(db, shop['director'], link.id)
    assert send(db, task(sub))[0]['body']['error']['code'] == 'AWAI_USER'
    sub = subject(db, shop, 'finance')
    db.execute(update(AwaiUserLink).where(AwaiUserLink.subject == sub).values(expires_at=ai_agent._now() - timedelta(seconds=1)))
    db.commit()
    assert send(db, task(sub))[0]['body']['error']['code'] == 'AWAI_USER_EXPIRED'


def test_ket_qua_khong_khop_task(keys, shop, db):
    t = task(subject(db, shop, 'finance'), 'tra_ton', {'tu_khoa': 'TD-0001'})
    result, _ = send(db, t)
    now = int(time.time())
    for change in (lambda r: r.update(subject='tds-nguoi-khac-00000000'), lambda r: r.update(id='r2-task-khac-000001'),
                   lambda r: r['body'].update(task_sha256='0' * 64), lambda r: r['body']['response'].update(tool='no_khach'),
                   lambda r: r['body']['response'].update(mode='WRITE'),
                   lambda r: r['body']['response'].update(as_of='2026-12-02T10:00:00')):
        bad = json.loads(json.dumps(result))
        change(bad)
        with pytest.raises(BusinessError) as e:
            ob.verify_result(t, bad, ob.sign(bad, RK.encode()), RK.encode(), now)
        assert e.value.code == 'AWAI_MISMATCH'
    other = task(t['subject'], 'tra_ton', {'tu_khoa': 'khac'})
    with pytest.raises(BusinessError):
        ob.verify_result(other, result, ob.sign(result, RK.encode()), RK.encode(), now)


def test_chen_vai_tro_va_ghi_bi_khoa(keys, shop, db):
    sub = subject(db, shop, 'technician')
    env = task(sub, 'no_khach', {'ma_khach': 'KTD-000001'})
    env['body']['role'] = 'director'
    with pytest.raises(BusinessError) as e:
        send(db, env)
    assert e.value.code == 'AWAI_ENVELOPE'
    assert send(db, task(sub, 'no_khach', {'ma_khach': 'KTD-000001', 'role': 'director'}))[0]['body']['error']['code'] == 'FORBIDDEN'
    assert send(db, task(subject(db, shop, 'finance'), 'no_khach', {'ma_khach': 'KTD-000001', 'user_id': 1}))[0]['body']['error']['code'] == 'AWAI_BAD_ARGS'
    for name in ('tao_don_nhap', 'tao_phieu_nhap'):
        assert send(db, task(subject(db, shop, 'sales'), name, {'ma_khach': 'KTD-000001'}))[0]['body']['error']['code'] == 'AWAI_TOOL_LOCKED'
    assert send(db, task(sub, 'chay_sql', {'q': 'select 1'}))[0]['body']['error']['code'] == 'AWAI_TOOL_UNKNOWN'


def test_ngat_ket_noi(keys, shop, db):
    sub = subject(db, shop, 'finance')
    ai_agent.set_paused(db, shop['director'], True, 'awai')
    with pytest.raises(BusinessError) as e:
        send(db, task(sub))
    assert e.value.code == 'AI_PAUSED'
    ai_agent.set_paused(db, shop['director'], False, 'awai')
    db.execute(update(AiKey).where(AiKey.agent == 'awai').values(created_at=ai_agent._now() - timedelta(days=91)))
    db.commit()
    with pytest.raises(BusinessError) as e:
        send(db, task(sub))
    assert e.value.code == 'AWAI_KEY_EXPIRED'
    ai_agent.revoke_key(db, shop['director'], 'awai')
    with pytest.raises(BusinessError) as e:
        send(db, task(sub))
    assert e.value.code == 'AWAI_NO_KEY'
    keys.setenv('TD_AWAI_ENABLED', 'false')
    get_settings.cache_clear()
    with pytest.raises(BusinessError) as e:
        send(db, task(sub))
    assert e.value.code == 'AWAI_DISABLED'


def test_thieu_khoa_ky(on, shop, db):
    for task_key, result_key in (('', ''), ('ngan', 'R' * 32), ('S' * 32, 'S' * 32)):
        on.setenv('TD_AWAI_TASK_KEY', task_key)
        on.setenv('TD_AWAI_RESULT_KEY', result_key)
        get_settings.cache_clear()
        with pytest.raises(BusinessError) as e:
            send(db, task(subject(db, shop, 'finance')))
        assert e.value.code == 'AWAI_NO_KEYS'


def test_schema_ket_qua_moi_cong_cu(keys, shop, db):
    """Kết quả thật của mọi công cụ READ (người có quyền) khớp schema đã công bố."""
    calls = (('toi_la_ai', {}, 'technician'), ('viec_cua_toi', {}, 'technician'), ('tra_ton', {'tu_khoa': 'TD-0001'}, 'sales'),
             ('tra_ton', {'tu_khoa': 'khong co hang nao'}, 'technician'), ('tim_khach', {'tu_khoa': 'thu'}, 'finance'),
             ('lich_su_mua', {'ma_khach': 'KTD-000001'}, 'sales'), ('tra_gia_sua', {'model': 'HP M404'}, 'technician'),
             ('bao_hanh', {'serial': 'SN-KHONG-CO'}, 'technician'), ('trang_thai', {'so_hoac_ma_khach': 'KTD-000001'}, 'dispatcher'),
             ('phieu_qua_hen', {}, 'dispatcher'), ('viec_tho', {'ten_tho': 'technician'}, 'dispatcher'),
             ('no_khach', {'ma_khach': 'KTD-000001'}, 'finance'), ('doanh_thu', {'ky': 'thang_nay'}, 'finance'),
             ('doanh_thu', {'ky': 'thang_nay'}, 'sales'))
    for tool, args, role in calls:
        result, _ = send(db, task(subject(db, shop, role), tool, args))
        assert 'response' in result['body'], (tool, result['body'])
        data = result['body']['response']['data']
        assert awai.conform(data, awai.TOOLS[tool].output_schema()) is None, (tool, data)
    assert awai.conform({'ma': 'x', 'dien_thoai': '1'}, awai.TOOLS['tim_khach'].output_schema()) == '$.dien_thoai'
    assert awai.conform({'ket_qua': [{'ma': 1}]}, awai.TOOLS['tim_khach'].output_schema()) == '$.ket_qua[0].ma'


def test_che_sdt_email_trong_chu_tu_do(keys, shop, db):
    from app.models import ServiceTicket
    t = db.scalar(select(ServiceTicket).where(ServiceTicket.number == 'DV-26-00001'))
    t.symptom = f'Kẹt giấy, gọi chị Lan {FAKE_PHONE} hoặc 090.000.0002, mail lan@example.com'
    db.commit()
    result, _ = send(db, task(subject(db, shop, 'technician'), 'trang_thai', {'so_hoac_ma_khach': 'DV-26-00001'}))
    text = json.dumps(result, ensure_ascii=False)
    assert FAKE_PHONE not in text and '090.000.0002' not in text and 'lan@example.com' not in text
    assert '[đã ẩn SĐT]' in text and '[đã ẩn email]' in text
    assert awai.scrub('Máy HP M404dn serial VNB3K12345, giá 1.250.000') == 'Máy HP M404dn serial VNB3K12345, giá 1.250.000'
    assert len(awai.scrub('a' * 500)) == awai.STR_MAX
