"""Công cụ dòng lệnh Dot trên Z2 (scripts/dot_cli.py): cấu hình ẩn, 2 lệnh cố định, tự ký, giữ mã chống trùng khi thử lại.

Dữ liệu giả; gọi thẳng vào app thử qua TestClient thay cho mạng.
"""
import json
import os
import stat

import pytest
from sqlalchemy import func, select

from app import ai_agent, dot
from app.config import get_settings
from app.models import ServiceTicket
from scripts import dot_cli
from test_my_work import people, purchase_people  # noqa: F401

LINE = ['--dong', 'TD-0002:5:120000']
INK = ['tao-phieu-muc', '--khach', 'KTD-000001', '--ngay', '2026-10-19', '--ca', 'SANG', *LINE, '--ghi-chu', 'Khách thử']


@pytest.fixture
def cli(client, db, people, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), 'dot_enabled', True)
    monkeypatch.setenv('TD_DOT_CONFIG_DIR', str(tmp_path / 'cfg'))
    raw = ai_agent.create_key(db, people['director'], 'dot')
    from app import dot_sign
    secret = dot_sign.signing_secret(raw)
    sent = []

    def send(method, url, headers, body):
        assert url.startswith(dot_cli.DEFAULT_URL)
        sent.append(dict(method=method, path=url[len(dot_cli.DEFAULT_URL):], headers=dict(headers)))
        r = client.request(method, url[len(dot_cli.DEFAULT_URL):], content=body or None, headers=headers)
        return r.status_code, r.content
    monkeypatch.setattr(dot_cli, 'SEND', send)
    dot_cli.save_config(raw, secret, dot_cli.DEFAULT_URL)
    return dict(raw=raw, secret=secret, sent=sent, people=people)


def run(capsys, argv, **kw):
    code = dot_cli.main(argv, **kw)
    out = capsys.readouterr()
    return code, json.loads(out.out), out.out + out.err


def test_cau_hinh_luu_ngoai_repo_chi_chu_doc(cli, tmp_path):
    path = dot_cli.config_path()
    assert str(path).startswith(str(tmp_path)) and 'THANHDUC-APP' not in str(path.parent)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    os.chmod(path, 0o644)
    with pytest.raises(dot_cli.CliError) as e:
        dot_cli.load_config()
    assert 'chmod 600' in str(e.value)
    os.chmod(path, 0o600)
    for key, secret in (('sai', cli['secret']), (cli['raw'], 'ngan'), (cli['raw'], 'z' * 64)):
        with pytest.raises(dot_cli.CliError):
            dot_cli.save_config(key, secret, dot_cli.DEFAULT_URL)
    with pytest.raises(dot_cli.CliError):
        dot_cli.save_config(cli['raw'], cli['secret'], 'http://may-la.example')


def test_cau_hinh_khong_nhan_khoa_qua_duong_ong(cli, capsys, monkeypatch):
    monkeypatch.setattr('sys.stdin.isatty', lambda: False)
    code, out, text = run(capsys, ['cau-hinh'])
    assert code == 1 and 'gõ tay' in out['message']


def test_kiem_tra_quyen_roi_tao_phieu(cli, db, capsys):
    p = cli['people']
    code, out, text = run(capsys, ['quyen'])
    assert code == 0 and out['dang_bat'] == []
    # Chưa bật quyền: báo rõ, không tạo gì
    code, out, text = run(capsys, INK)
    assert code == 4 and out['error'] == 'DOT_PERMISSION'
    dot.set_permission(db, p['director'], 'muc_dinh_ky.tao', True, None)
    code, out, text = run(capsys, ['quyen'])
    assert out['dang_bat'] == ['Tạo phiếu Mực định kỳ']
    code, out, text = run(capsys, INK)
    assert code == 0 and out['lap_lai'] is False, text
    assert (out['tong_chua_vat'], out['tien_vat'], out['tong_cong']) == (600000, 48000, 648000)
    # Chạy lại đúng lệnh (Dot thử lại): cùng mã chống trùng, không thêm phiếu
    code, again, text2 = run(capsys, INK)
    assert again['lap_lai'] is True and again['ma_phieu'] == out['ma_phieu'] and again['ma_yeu_cau'] == out['ma_yeu_cau']
    assert db.scalar(select(func.count()).select_from(ServiceTicket)) == 1
    # Cố ý tạo thêm phiếu giống hệt: đưa mã mới
    code, third, _ = run(capsys, [*INK, '--ma-yeu-cau', 'dot-tay-0002'])
    assert third['lap_lai'] is False and third['ma_phieu'] != out['ma_phieu']
    # Không bao giờ in khóa
    for t in (text, text2):
        assert cli['raw'] not in t and cli['secret'] not in t
    assert all('/dot/v1/' in s['path'] for s in cli['sent'])


def test_thu_lai_khi_mang_loi_giu_nguyen_ma(cli, db, capsys, monkeypatch):
    dot.set_permission(db, cli['people']['director'], 'muc_dinh_ky.tao', True, None)
    real, calls = dot_cli.SEND, []

    def flaky(method, url, headers, body):
        calls.append(headers['Idempotency-Key'])
        if len(calls) == 1:
            real(method, url, headers, body)  # app đã tạo phiếu nhưng câu trả lời bị mất
            raise OSError('mất mạng')
        if len(calls) == 2:
            return 503, b'{"error":"TAM","message":"tam"}'
        return real(method, url, headers, body)
    monkeypatch.setattr(dot_cli, 'SEND', flaky)
    monkeypatch.setattr(dot_cli.time, 'sleep', lambda s: None)
    code, out, _ = run(capsys, INK)
    assert code == 0 and out['lap_lai'] is True and len(set(calls)) == 1 and len(calls) == 3
    assert db.scalar(select(func.count()).select_from(ServiceTicket)) == 1


def test_duong_ssh_chi_nhan_hai_lenh(cli, db, capsys):
    for bad in ('', 'cau-hinh', 'bash', 'quyen; rm -rf ~', 'ssh', 'python3 -c 1', 'tao-phieu-muc --khach $(id)'):
        code, out, _ = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': bad})
        assert code != 0, bad
    assert db.scalar(select(func.count()).select_from(ServiceTicket)) == 0
    code, out, _ = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': 'quyen'})
    assert code == 0 and 'quyen' in out


def test_chu_ky_khop_may_chu():
    from app import dot_sign
    args = ('a' * 64, '1700000000', 'POST', '/dot/v1/muc-dinh-ky', 'dot-x-12345678', b'{"a":1}')
    assert dot_cli.sign(*args) == dot_sign.sign(*args)
    assert dot_cli.parse_line('TD-0002:5:120.000:10') == dict(ma_hang='TD-0002', so_luong=5, don_gia_chua_vat=120000, vat=10)
    import argparse
    with pytest.raises(argparse.ArgumentTypeError):
        dot_cli.parse_line('TD-0002:5')


def test_lenh_van_hanh_ky_ca_query_va_json_stdin(cli, db, capsys, monkeypatch):
    import io
    d = cli['people']['director']
    for code_ in ('khach_hang.xem', 'khach_hang.sua', 'dich_vu.xem', 'bao_cao.xem'):
        dot.set_permission(db, d, code_, True, None)
    code, out, text = run(capsys, ['tim-khach', 'KTD'])
    assert code == 0 and out['ok'], text
    assert cli['sent'][-1]['path'].startswith('/dot/v1/khach-hang?q=KTD')
    code, out, text = run(capsys, ['phieu-dich-vu', '--chua-giao'])
    assert code == 0, text
    code, out, text = run(capsys, ['bao-cao'])
    assert code == 0, text
    # Chưa bật quyền bán hàng: báo rõ
    code, out, _ = run(capsys, ['don-ban'])
    assert code == 4 and out['error'] == 'DOT_PERMISSION'
    # Tạo khách qua SSH, JSON đi qua stdin; chạy lại giữ nguyên mã chống trùng
    from sqlalchemy import text as sql
    db.execute(sql("SELECT setval('ktd_seq', 100)")); db.commit()
    body = json.dumps({'customer': {'name': 'Khách thử CLI', 'phones': ['0900000009']}})
    for i in range(2):
        monkeypatch.setattr('sys.stdin', io.StringIO(body))
        code, out, text = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': 'tao-khach --json -'})
        assert code == 0, text
        assert out['lap_lai'] is (i == 1)
        if i == 0:
            first = out['ma_yeu_cau']
    assert out['ma_yeu_cau'] == first
    assert cli['raw'] not in text and cli['secret'] not in text


def test_ssh_khong_cho_doc_tep_tren_z2(cli, db, capsys):
    path = str(dot_cli.config_path())
    for bad in (f'tao-khach --json {path}', 'lap-don --json /etc/passwd', 'cau-hinh --url http://127.0.0.1:8010'):
        code, out, text = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': bad})
        assert code == 2, bad
        assert cli['raw'] not in text and cli['secret'] not in text
    assert not any('khach-hang' in s['path'] or 'don-ban' in s['path'] for s in cli['sent'])


def test_pdf_bao_gia_qua_ssh_tra_base64_khong_luu_tep(cli, db, capsys, monkeypatch, tmp_path):
    import base64
    from app import quote_pdf, quotes
    from app.schemas import QuoteIn
    d = cli['people']['director']
    for code_ in ('bao_gia.phat_hanh', 'bao_gia.pdf'):
        dot.set_permission(db, d, code_, True, None)
    q = quotes.create(db, cli['people']['sales'], QuoteIn(customer_code='KTD-000001', lines=[
        dict(product_code='TD-0001', qty='1', unit_price=100000, vat_rate=8)]))
    monkeypatch.setattr(quote_pdf, 'html_to_pdf', lambda html: b'%PDF-1.7 gia lap')
    code, out, text = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': f'phat-hanh-bao-gia {q.id} --phien-ban {q.version}'})
    assert code == 0 and out['trang_thai'] == 'DA_GUI', text
    code, out, text = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': f'pdf-bao-gia {q.id}'})
    assert code == 0 and base64.b64decode(out['pdf_base64']).startswith(b'%PDF'), text
    target = tmp_path / 'x.pdf'
    code, out, _ = run(capsys, ['ssh'], environ={'SSH_ORIGINAL_COMMAND': f'pdf-bao-gia {q.id} --ra {target}'})
    assert code == 2 and not target.exists()
    code, out, _ = run(capsys, ['pdf-bao-gia', str(q.id), '--ra', str(target)])
    assert code == 0 and target.read_bytes().startswith(b'%PDF') and stat.S_IMODE(target.stat().st_mode) == 0o600
