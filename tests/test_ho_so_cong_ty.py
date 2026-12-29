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
