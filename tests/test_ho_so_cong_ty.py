"""Tủ hồ sơ công ty PR 1 (TUẤN duyệt thiết kế 29/12/2026): quyền 9 tủ, ghi đè bảo mật, tệp an toàn, nhật ký."""
import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import func, select

from app import company_docs as svc
from app.config import get_settings
from app.errors import BusinessError
from app.models import AuditLog, CompanyDocFolder, CompanyDocument, CompanyDocumentFile
from conftest import PASSWORD

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def _zip(*names) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for n in names:
            z.writestr(n, 'x')
    return out.getvalue()


DOCX = _zip('[Content_Types].xml', 'word/document.xml')
XLSX = _zip('[Content_Types].xml', 'xl/workbook.xml')
OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\0' * 504


def _png() -> bytes:
    out = io.BytesIO()
    Image.new('RGB', (20, 10), (1, 2, 3)).save(out, 'PNG')
    return out.getvalue()


def _code(fn, *args, **kw):
    with pytest.raises(BusinessError) as e:
        fn(*args, **kw)
    return e.value.code, e.value.status


@pytest.fixture
def people(make_user):
    return {'gd': make_user('gd', 'director'), 'kt': make_user('kt', 'finance'),
            'thanh': make_user('thanh', 'sales', 'reception', 'finance'), 'qt': make_user('qt', 'admin'),
            'nv': make_user('nv', 'technician'), 'kd': make_user('kd', 'sales')}


def test_seed_9_tu(db):
    rows = db.execute(select(CompanyDocFolder.code, CompanyDocFolder.name).order_by(CompanyDocFolder.sort_order)).all()
    assert [c for c, _ in rows] == [f'0{i}' for i in range(1, 10)]
    assert rows[8][1] == 'Thông báo - Biểu mẫu' and set(svc.FOLDER_RULES) == {c for c, _ in rows}


# Ma trận quyền mặc định: (tủ, vai) -> '' | 'r' | 'rw'. kt và thanh đều có vai finance (TUẤN chốt 29/12/2026).
MATRIX = {
    '01': dict(gd='rw', kt='r', thanh='r', qt='', nv=''),
    '02': dict(gd='rw', kt='rw', thanh='rw', qt='', nv=''),
    '03': dict(gd='rw', kt='rw', thanh='rw', qt='', nv=''),
    '04': dict(gd='rw', kt='rw', thanh='rw', qt='', nv=''),
    '05': dict(gd='rw', kt='rw', thanh='rw', qt='', nv=''),
    '06': dict(gd='rw', kt='r', thanh='r', qt='', nv=''),
    '07': dict(gd='rw', kt='', thanh='', qt='', nv=''),
    '08': dict(gd='rw', kt='', thanh='', qt='r', nv=''),
    '09': dict(gd='rw', kt='rw', thanh='rw', qt='r', nv='r'),
}


def test_ma_tran_quyen_9_tu(db, people):
    for code, expected in MATRIX.items():
        doc = svc.create(db, people['gd'], code, {'title': f'Hồ sơ {code}'})
        for who, lv in expected.items():
            user = people[who]
            assert svc.level(user, code) == lv, (code, who)
            if lv:
                assert svc.get(db, user, doc.id)[2] == lv
            else:
                assert _code(svc.get, db, user, doc.id) == ('NOT_FOUND', 404)
            if lv == 'rw':
                svc.create(db, user, code, {'title': f'{who} thêm'})
            else:
                assert _code(svc.create, db, user, code, {'title': 'x'})[1] in (403, 404)
    tu = {who: [f.code for f, _ in svc.folders(db, people[who])] for who in people}
    assert tu['nv'] == tu['kd'] == ['09'] and tu['qt'] == ['08', '09'] and len(tu['gd']) == 9
    assert tu['kt'] == ['01', '02', '03', '04', '05', '06', '09']


def test_ghi_de_bao_mat_tung_ho_so(db, people):
    gd, kt, qt, nv = people['gd'], people['kt'], people['qt'], people['nv']
    luong = svc.create(db, kt, '04', {'title': 'Bảng lương tháng 12', 'access_override': 'gd_only'})
    assert _code(svc.get, db, kt, luong.id) == ('NOT_FOUND', 404)  # kế toán tự siết Chỉ GĐ thì cũng không xem nữa
    assert svc.get(db, gd, luong.id)[2] == 'rw'
    # Tủ 07 chỉ GĐ; GĐ mở riêng một hồ sơ cho kế toán xem.
    tt = svc.create(db, gd, '07', {'title': 'Biên bản thanh tra thuế', 'access_override': 'gd_kt'})
    assert svc.get(db, kt, tt.id)[2] == 'r' and _code(svc.update, db, kt, tt.id, tt.version, {'note': 'x'}) == ('FORBIDDEN', 403)
    assert [f.code for f, _ in svc.folders(db, kt)].count('07') == 1
    assert _code(svc.get, db, qt, tt.id) == ('NOT_FOUND', 404)
    # Mọi nhân viên: ai cũng xem, chỉ người có quyền sửa tủ mới sửa.
    hd = svc.create(db, gd, '02', {'title': 'Nội quy', 'access_override': 'all_staff'})
    assert svc.get(db, nv, hd.id)[2] == 'r' and svc.get(db, kt, hd.id)[2] == 'rw'
    # Người không phải GĐ không được mở rộng người xem, cũng không gỡ mức GĐ đã đặt.
    assert _code(svc.create, db, kt, '02', {'title': 'x', 'access_override': 'all_staff'}) == ('FORBIDDEN', 403)
    assert _code(svc.update, db, kt, hd.id, hd.version, {'access_override': 'inherit'}) == ('FORBIDDEN', 403)
    doc = svc.create(db, kt, '02', {'title': 'HĐ thuê kho'})
    svc.update(db, kt, doc.id, doc.version, {'access_override': 'gd_only'})
    assert _code(svc.get, db, kt, doc.id) == ('NOT_FOUND', 404)


def test_sua_kem_version_luu_tru_khong_xoa(db, people):
    gd = people['gd']
    doc = svc.create(db, gd, '02', {'title': 'Hợp đồng thuê mặt bằng', 'partner_name': 'Công ty Đức Minh',
                                     'issued_date': '2026-01-01', 'expiry_date': '2027-01-01'})
    v = doc.version
    svc.update(db, gd, doc.id, v, {'note': 'Gia hạn 1 năm'})
    assert _code(svc.update, db, gd, doc.id, v, {'note': 'cũ'}) == ('VERSION_CONFLICT', 409)
    assert _code(svc.update, db, gd, doc.id, doc.version, {'expiry_date': '2025-01-01'})[0] == 'BAD_DATE'
    assert _code(svc.archive, db, gd, doc.id, doc.version, ' ')[0] == 'REASON_REQUIRED'
    svc.archive(db, gd, doc.id, doc.version, 'Hết hiệu lực')
    assert db.get(CompanyDocument, doc.id).status == 'LUU_TRU'
    assert _code(svc.update, db, gd, doc.id, doc.version, {'note': 'x'}) == ('BAD_STATUS', 409)
    svc.restore(db, gd, doc.id, doc.version)
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == 'company_document').order_by(AuditLog.id)).all()
    assert actions == ['company_doc.create', 'company_doc.update', 'company_doc.archive', 'company_doc.restore']
    assert db.scalar(select(func.count()).select_from(CompanyDocument)) == 1


def test_tim_khong_dau_va_han(db, people):
    gd, kt = people['gd'], people['kt']
    today = date(2026, 12, 29)
    svc.create(db, gd, '02', {'title': 'Hợp đồng thuê kho 145', 'partner_name': 'Ông Bình', 'expiry_date': today + timedelta(days=30)})
    svc.create(db, gd, '05', {'title': 'Bảo hiểm cháy nổ', 'expiry_date': today - timedelta(days=1)})
    svc.create(db, gd, '05', {'title': 'Bảo hiểm xe', 'expiry_date': today + timedelta(days=31)})
    svc.create(db, gd, '01', {'title': 'Giấy phép kinh doanh', 'tags': 'đăng ký thuế'})
    svc.create(db, gd, '04', {'title': 'Hợp đồng lao động', 'access_override': 'gd_only'})
    titles = lambda **kw: sorted(d.title for d in db.scalars(svc.documents_stmt(kt, today=today, **kw)))
    assert titles(q='hop dong thue') == ['Hợp đồng thuê kho 145']
    assert titles(q='hop dong') == ['Hợp đồng thuê kho 145']  # hồ sơ Chỉ GĐ không lộ qua ô tìm
    assert titles(q='dang ky') == ['Giấy phép kinh doanh'] and titles(q='binh') == ['Hợp đồng thuê kho 145']
    assert titles(expiry='sap_het') == ['Hợp đồng thuê kho 145']  # đúng ranh 30 ngày, 31 ngày chưa nhắc
    assert titles(expiry='het_han') == ['Bảo hiểm cháy nổ']
    docs = {d.title: d for d in db.scalars(svc.documents_stmt(gd))}
    assert svc.expiry_state(docs['Bảo hiểm cháy nổ'], today) == 'het_han'
    assert svc.expiry_state(docs['Bảo hiểm xe'], today) == '' and svc.expiry_state(docs['Hợp đồng thuê kho 145'], today) == 'sap_het'


def test_chi_nhan_tep_dung_loai_dung_duoi(db, people):
    gd = people['gd']
    doc = svc.create(db, gd, '02', {'title': 'HĐ'})
    add = svc.add_file
    for name, data, mime in (('a.pdf', PDF, 'application/pdf'), ('a.DOCX', DOCX, svc._OFFICE['docx'][1]),
                             ('a.xlsx', XLSX, svc._OFFICE['xlsx'][1]), ('a.doc', OLE, 'application/msword'),
                             ('a.xls', OLE, 'application/vnd.ms-excel'), ('a.png', _png(), 'image/png'),
                             ('a.zip', _zip('x.txt'), 'application/zip')):
        assert add(db, gd, doc.id, 'attachment', name, data).mime_type == mime, name
    for name, data in (('virus.pdf', b'MZ\x90\x00'), ('a.exe', PDF), ('a.docx', PDF), ('a.pdf', DOCX),
                       ('a.jpg', _png()), ('a.html', b'<html>'), ('a.docx', _zip('x.txt')), ('a.zip', b'PK\x03\x04hong'),
                       ('a.svg', b'<svg/>')):
        assert _code(add, db, gd, doc.id, 'attachment', name, data)[0] == 'BAD_FILE_TYPE', name
    assert _code(add, db, gd, doc.id, 'preview_pdf', 'a.docx', DOCX)[0] == 'BAD_FILE_TYPE'
    big = PDF + b'0' * (get_settings().ho_so_max_mb * 1024 * 1024)
    assert _code(add, db, gd, doc.id, 'attachment', 'lon.pdf', big)[0] == 'FILE_TOO_LARGE'
    assert _code(add, db, gd, doc.id, 'attachment', 'a.pdf', b'')[0] == 'EMPTY_FILE'


def test_ban_moi_giu_ban_cu_ten_uuid_khong_thoat_thu_muc(db, people):
    gd, kt = people['gd'], people['kt']
    doc = svc.create(db, gd, '06', {'title': 'Sao kê'})
    f1 = svc.add_file(db, gd, doc.id, 'preview_pdf', '../../etc/passwd.pdf', PDF)
    f2 = svc.add_file(db, gd, doc.id, 'preview_pdf', 'C:\\Users\\a\\sao ke T12.pdf', PDF + b'2')
    root = Path(get_settings().files_dir).resolve()
    for f in (f1, f2):
        path = (root / f.storage_rel_path).resolve()
        assert path.is_relative_to(root / svc.SUBDIR) and path.read_bytes()[:5] == b'%PDF-'
        assert '..' not in f.storage_rel_path and '/' not in f.original_name and '\\' not in f.original_name
    db.refresh(f1)
    assert (f1.is_current, f2.is_current, f2.file_version, f2.original_name) == (False, True, 2, 'sao ke T12.pdf')
    assert len(svc.files_for(db, kt, doc.id)) == 2  # bản cũ vẫn xem lại được
    assert _code(svc.add_file, db, kt, doc.id, 'attachment', 'a.pdf', PDF) == ('FORBIDDEN', 403)  # tủ 06 kế toán chỉ xem
    svc.archive(db, gd, doc.id, db.get(CompanyDocument, doc.id).version, 'Đóng TK')
    assert _code(svc.add_file, db, gd, doc.id, 'attachment', 'a.pdf', PDF)[0] == 'BAD_STATUS'
    assert db.scalar(select(func.count()).select_from(CompanyDocumentFile)) == 2


def _web_login(client, username):
    r = client.post('/dang-nhap', data={'username': username, 'password': PASSWORD}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_cua_xem_tai_kiem_quyen_va_ghi_nhat_ky(client, db, people):
    gd = people['gd']
    pdf = svc.add_file(db, gd, svc.create(db, gd, '09', {'title': 'Thông báo nghỉ Tết'}).id, 'preview_pdf', 'Thông báo Tết.pdf', PDF)
    word = svc.add_file(db, gd, svc.create(db, gd, '09', {'title': 'Mẫu đơn'}).id, 'source_doc', 'mau.docx', DOCX)
    secret = svc.add_file(db, gd, svc.create(db, gd, '04', {'title': 'Lương'}).id, 'preview_pdf', 'luong.pdf', PDF)
    _web_login(client, 'nv')
    r = client.get(f'/ho-so-cong-ty/file/{pdf.id}')
    assert r.status_code == 200 and r.content == PDF and r.headers['content-type'] == 'application/pdf'
    assert r.headers['x-content-type-options'] == 'nosniff' and 'no-store' in r.headers['cache-control']
    assert r.headers['content-disposition'].startswith('inline;') and "filename*=utf-8''Th%C3%B4ng" in r.headers['content-disposition']
    assert client.get(f'/ho-so-cong-ty/file/{pdf.id}?tai=1').headers['content-disposition'].startswith('attachment;')
    assert client.get(f'/ho-so-cong-ty/file/{word.id}').headers['content-disposition'].startswith('attachment;')  # Office luôn tải về
    assert client.get(f'/ho-so-cong-ty/file/{secret.id}').status_code == 404
    assert client.get('/ho-so-cong-ty/file/999999').status_code == 404
    logs = db.execute(select(AuditLog.action, AuditLog.entity_id, AuditLog.user_id).where(AuditLog.entity == 'company_document_file')
                      .order_by(AuditLog.id)).all()
    nv = people['nv'].id
    assert logs == [('company_doc.view', str(pdf.id), nv), ('company_doc.download', str(pdf.id), nv),
                    ('company_doc.download', str(word.id), nv)]
    client.cookies.clear()
    assert client.get(f'/ho-so-cong-ty/file/{pdf.id}', follow_redirects=False).status_code in (303, 401)


def test_cua_tep_mo_tren_quantri_khong_mo_tren_care(client, db, people):
    gd = people['gd']
    f = svc.add_file(db, gd, svc.create(db, gd, '09', {'title': 'TB'}).id, 'preview_pdf', 'tb.pdf', PDF)
    _web_login(client, 'gd')
    assert client.get(f'/ho-so-cong-ty/file/{f.id}', headers={'host': 'quantri.testserver'}).status_code == 200
    r = client.get(f'/ho-so-cong-ty/file/{f.id}', headers={'host': 'care.testserver', 'sec-fetch-dest': 'document'},
                   follow_redirects=False)
    assert r.status_code != 200


# ---------- PR 2: màn hình (TUẤN duyệt mẫu 29/12/2026) ----------

QT = {'host': 'quantri.testserver'}


def _form_key(client, url):
    from web_forms import key_for
    return key_for(client, url)


def _csrf(client, url):
    import re
    m = re.search(r'name="csrf" value="([^"]+)"', client.get(url, headers=QT).text)
    assert m, url
    return m.group(1)


def test_trang_tu_ho_so_dem_va_nhac_han(client, db, people):
    from app.web.lists import _today
    gd, today = people['gd'], _today()
    svc.create(db, gd, '05', {'title': 'Bảo hiểm cháy nổ kho', 'expiry_date': today - timedelta(days=3)})
    svc.create(db, gd, '02', {'title': 'HĐ thuê mặt bằng', 'expiry_date': today + timedelta(days=9)})
    svc.create(db, gd, '02', {'title': 'HĐ xa hạn', 'expiry_date': today + timedelta(days=200)})
    svc.create(db, gd, '04', {'title': 'Bảng lương tháng 12'})
    _web_login(client, 'gd')
    r = client.get('/ho-so-cong-ty', headers=QT)
    assert r.status_code == 200 and 'data-hs-alert' in r.text
    assert '2 hồ sơ cần gia hạn: 1 đã hết hạn' in r.text and 'Hết hạn 3 ngày' in r.text and 'Còn 9 ngày' in r.text
    assert r.text.count('data-tu=') == 9 and 'Tủ hồ sơ' in r.text  # menu quantri có mục Tủ hồ sơ
    han = client.get('/ho-so-cong-ty?han=1', headers=QT).text
    assert 'Bảo hiểm cháy nổ kho' in han and 'HĐ thuê mặt bằng' in han and 'HĐ xa hạn' not in han
    # Nhân viên kỹ thuật: chỉ thấy tủ 09, không thấy hồ sơ lương hay nhắc hạn tủ khác.
    client.cookies.clear()
    _web_login(client, 'nv')
    r = client.get('/ho-so-cong-ty', headers=QT)
    assert r.text.count('data-tu=') == 1 and 'data-tu="09"' in r.text and 'data-hs-alert' not in r.text
    assert 'Bảng lương' not in client.get('/ho-so-cong-ty?q=bang+luong', headers=QT).text
    assert client.get('/ho-so-cong-ty/04', headers=QT).status_code == 404


def test_mot_tu_tab_tim_khong_dau_phan_trang(client, db, people):
    gd = people['gd']
    for i in range(27):
        svc.create(db, gd, '02', {'title': f'Hợp đồng số {i:02d}', 'partner_name': 'Đối tác A', 'issued_date': date(2026, 1, 1)})
    svc.create(db, gd, '02', {'title': 'Biên bản bàn giao', 'issued_date': date(2025, 5, 1)})
    old = svc.create(db, gd, '02', {'title': 'HĐ cũ'})
    svc.archive(db, gd, old.id, old.version, 'Hết hiệu lực')
    _web_login(client, 'kt')
    r = client.get('/ho-so-cong-ty/02', headers=QT)
    assert r.status_code == 200 and '+ Thêm hồ sơ' in r.text
    assert 'Đang dùng <span>28</span>' in r.text and 'Lưu trữ <span>1</span>' in r.text
    assert r.text.count('data-doc=') == 25 and 'Trang 1/2' in r.text
    r = client.get('/ho-so-cong-ty/02?q=hop+dong+so+0', headers=QT)
    assert r.text.count('data-doc=') == 12 and 'Biên bản' not in r.text  # 00–09, 10, 20
    assert client.get('/ho-so-cong-ty/02?nam=2025', headers=QT).text.count('data-doc=') == 1
    luu = client.get('/ho-so-cong-ty/02?tab=luu-tru', headers=QT).text
    assert 'HĐ cũ' in luu and 'Hết hiệu lực' in luu
    # Kế toán chỉ xem tủ 01: không có nút thêm, mở form thêm bị 403.
    assert '+ Thêm hồ sơ' not in client.get('/ho-so-cong-ty/01', headers=QT).text
    assert client.get('/ho-so-cong-ty/01/them', headers=QT).status_code == 403


def test_them_ho_so_kem_tep_roi_xem(client, db, people):
    _web_login(client, 'kt')
    url = '/ho-so-cong-ty/02/them'
    csrf = _csrf(client, url)
    r = client.post(url, headers=QT, follow_redirects=False,
                    data={'csrf': csrf, 'form_key': _form_key(client, url), 'title': 'HĐ thuê kho 145', 'doc_code': '03/2025',
                          'expiry_date': '2027-02-28', 'remind_before_days': '30', 'access_override': 'inherit'},
                    files=[('preview_pdf', ('HĐ thuê kho.pdf', PDF, 'application/pdf')),
                           ('source_doc', ('HĐ thuê kho.docx', DOCX, 'application/octet-stream')),
                           ('attachment', ('anh.png', _png(), 'image/png'))])
    assert r.status_code == 303, r.text
    doc = db.scalar(select(CompanyDocument).where(CompanyDocument.title == 'HĐ thuê kho 145'))
    assert r.headers['location'] == f'/ho-so-cong-ty/ho-so/{doc.id}?da=them'
    roles = sorted(db.scalars(select(CompanyDocumentFile.file_role).where(CompanyDocumentFile.document_id == doc.id)))
    assert roles == ['attachment', 'preview_pdf', 'source_doc']
    page = client.get(f'/ho-so-cong-ty/ho-so/{doc.id}', headers=QT).text
    assert '<iframe class="hs-frame"' in page and 'HĐ thuê kho.docx' in page and 'Tải bản mới' in page
    assert 'Ai đã xem' not in page  # chỉ giám đốc thấy nhật ký xem
    # Kế toán không được mở rộng người xem: không có lựa chọn "Mọi nhân viên".
    assert 'value="all_staff"' not in client.get(url, headers=QT).text


def test_them_ho_so_tep_sai_khong_tao_gi(client, db, people):
    _web_login(client, 'kt')
    url = '/ho-so-cong-ty/03/them'
    n = db.scalar(select(func.count()).select_from(CompanyDocument))
    r = client.post(url, headers=QT, data={'csrf': _csrf(client, url), 'form_key': _form_key(client, url), 'title': 'Tờ khai thuế'},
                    files=[('attachment', ('bang-gia.exe', b'MZ\x90\x00' * 10, 'application/octet-stream'))])
    assert r.status_code == 400 and 'data-error-code="BAD_FILE_TYPE"' in r.text and 'bang-gia.exe' in r.text
    assert 'value="Tờ khai thuế"' in r.text  # giữ chữ đã nhập
    r = client.post(url, headers=QT, data={'csrf': _csrf(client, url), 'form_key': _form_key(client, url), 'title': 'Tờ khai'},
                    files=[('preview_pdf', ('to-khai.docx', DOCX, 'application/octet-stream'))])
    assert 'data-error-code="BAD_FILE_TYPE"' in r.text
    r = client.post(url, headers=QT, data={'csrf': _csrf(client, url), 'form_key': _form_key(client, url), 'title': ''})
    assert 'data-error-code="TITLE_REQUIRED"' in r.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CompanyDocument)) == n


def test_sua_tai_ban_moi_luu_tru_mo_lai(client, db, people):
    gd = people['gd']
    doc = svc.create(db, gd, '02', {'title': 'HĐ bảo trì'})
    svc.add_file(db, gd, doc.id, 'preview_pdf', 'v1.pdf', PDF)
    _web_login(client, 'kt')
    edit = f'/ho-so-cong-ty/ho-so/{doc.id}/sua'
    page = client.get(edit, headers=QT).text
    version = int(__import__('re').search(r'name="version" value="(\d+)"', page).group(1))
    r = client.post(edit, headers=QT, follow_redirects=False,
                    data={'csrf': _csrf(client, edit), 'form_key': _form_key(client, edit), 'version': version,
                          'title': 'HĐ bảo trì 2027', 'access_override': 'inherit', 'remind_before_days': '15'})
    assert r.status_code == 303
    # Form cũ (version cũ) bị chặn, không ghi đè.
    r = client.post(edit, headers=QT, data={'csrf': _csrf(client, edit), 'form_key': _form_key(client, edit), 'version': version,
                                            'title': 'Ghi đè', 'access_override': 'inherit'})
    assert r.status_code == 409 and 'VERSION_CONFLICT' in r.text
    view = f'/ho-so-cong-ty/ho-so/{doc.id}'
    r = client.post(view + '/tep', headers=QT, follow_redirects=False,
                    data={'csrf': _csrf(client, view), 'form_key': _form_key(client, view + '/tep')},
                    files=[('preview_pdf', ('v2.pdf', PDF, 'application/pdf'))])
    assert r.status_code == 303
    page = client.get(view, headers=QT).text
    assert 'v2.pdf' in page and 'Bản cũ · 1' in page and 'bản 2' in page
    db.expire_all()
    cur = db.get(CompanyDocument, doc.id)
    assert cur.title == 'HĐ bảo trì 2027' and cur.remind_before_days == 15
    r = client.post(view + '/luu-tru', headers=QT, data={'csrf': _csrf(client, view), 'form_key': _form_key(client, view + '/luu-tru'),
                                                          'version': cur.version, 'reason': ''})
    assert 'REASON_REQUIRED' in r.text
    r = client.post(view + '/luu-tru', headers=QT, follow_redirects=False,
                    data={'csrf': _csrf(client, view), 'form_key': _form_key(client, view + '/luu-tru'), 'version': cur.version,
                          'reason': 'Hết hiệu lực'})
    assert r.status_code == 303
    page = client.get(view, headers=QT).text
    assert 'Mở lại hồ sơ' in page and 'Tải bản mới' not in page
    db.expire_all()
    cur = db.get(CompanyDocument, doc.id)
    r = client.post(view + '/mo-lai', headers=QT, follow_redirects=False,
                    data={'csrf': _csrf(client, view), 'form_key': _form_key(client, view + '/mo-lai'), 'version': cur.version})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(CompanyDocument, doc.id).status == 'DANG_DUNG'
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == 'company_document', AuditLog.entity_id == str(doc.id))
                         .order_by(AuditLog.id)).all()
    assert actions == ['company_doc.create', 'company_doc.file_add', 'company_doc.update', 'company_doc.file_add',
                       'company_doc.archive', 'company_doc.restore']


def test_chi_xem_khong_sua_duoc_va_gd_thay_ai_da_xem(client, db, people):
    gd = people['gd']
    doc = svc.create(db, gd, '09', {'title': 'Nội quy công ty'})
    f = svc.add_file(db, gd, doc.id, 'preview_pdf', 'noi-quy.pdf', PDF)
    _web_login(client, 'nv')
    view = f'/ho-so-cong-ty/ho-so/{doc.id}'
    page = client.get(view, headers=QT).text
    assert 'Nội quy công ty' in page and 'Sửa thông tin' not in page and 'Tải bản mới' not in page
    assert client.get(view + '/sua', headers=QT).status_code == 403
    assert client.get(f'/ho-so-cong-ty/file/{f.id}', headers=QT).status_code == 200
    client.cookies.clear()
    _web_login(client, 'gd')
    page = client.get(view, headers=QT).text
    assert 'Ai đã xem' in page and 'Nv · xem noi-quy.pdf' in page


def test_loi_tat_thong_bao_bieu_mau_trang_chinh(client, db, people):
    from app.web import nav
    assert ('/ho-so-cong-ty/09', 'Thông báo – Biểu mẫu') in [(h, l) for h, l, _ in nav.PERSONAL]
    for who in ('nv', 'kd', 'kt'):
        assert nav.allowed(people[who], '/ho-so-cong-ty/09')
    _web_login(client, 'kd')
    assert client.get('/ho-so-cong-ty/09').status_code == 200  # trang chính mở được, chỉ xem
    assert '+ Thêm hồ sơ' not in client.get('/ho-so-cong-ty/09').text


def test_app_css_dong_du_ngoac():
    """29/12/2026: một khối @media chưa đóng làm mọi CSS phía sau (Tủ hồ sơ) chỉ chạy trên điện thoại."""
    import re
    css = re.sub(r'/\*.*?\*/', '', (Path(__file__).parents[1] / 'app/web/static/app.css').read_text(), flags=re.S)
    depth = 0
    for ch in css:
        depth += {'{': 1, '}': -1}.get(ch, 0)
        assert depth >= 0
    assert depth == 0, 'app.css còn khối { chưa đóng'


def test_menu_quantri_tu_ho_so_co_icon():
    from app.web import nav
    assert nav.NAV_ICONS.get('/ho-so-cong-ty') and nav.NAV_ICONS.get('Hồ sơ')


SIGNED_PDF = PDF + b'\n5 0 obj<</Type /Sig /Filter /Adobe.PPKLite /ByteRange [0 10 20 30] /Contents <00>>>endobj\n%%EOF\n'


def test_keo_tha_ban_da_ky_va_nhan_ky_so(client, db, people):
    """29/12/2026: ký PDF bằng Foxit rồi kéo thả (hoặc bấm chọn) bản đã ký vào hồ sơ; app nhận biết PDF có chữ ký số."""
    gd = people['gd']
    doc = svc.create(db, gd, '09', {'title': 'Thông báo HĐĐT 2027'})
    first = svc.add_file(db, gd, doc.id, 'preview_pdf', 'tb.pdf', PDF)
    assert not svc.is_signed(first)
    _web_login(client, 'kt')
    view = f'/ho-so-cong-ty/ho-so/{doc.id}'
    page = client.get(view, headers=QT).text
    assert 'Kéo thả hoặc bấm để tải bản đã ký' in page and 'Chưa ký số' in page
    r = client.post(view + '/tep', headers=QT, follow_redirects=False,
                    data={'csrf': _csrf(client, view), 'form_key': _form_key(client, view + '/tep'), 'ky': '1'},
                    files=[('preview_pdf', ('tb-da-ky.pdf', SIGNED_PDF, 'application/pdf'))])
    assert r.status_code == 303 and r.headers['location'].endswith('?da=ky')
    page = client.get(view, headers=QT).text
    assert 'data-signed' in page and 'tb-da-ky.pdf' in page and 'Bản cũ · 1' in page
    db.expire_all()
    cur = db.scalar(select(CompanyDocumentFile).where(CompanyDocumentFile.document_id == doc.id, CompanyDocumentFile.is_current.is_(True)))
    assert cur.file_version == 2 and svc.is_signed(cur)
    # Người chỉ xem không thấy ô kéo thả.
    client.cookies.clear()
    _web_login(client, 'nv')
    assert 'Kéo thả hoặc bấm' not in client.get(view, headers=QT).text
