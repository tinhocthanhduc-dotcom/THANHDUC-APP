"""Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026, chạy trên quantri.quanlythanhduc.com).

9 tủ gốc 01–09. Database chỉ giữ thông tin hồ sơ và quyền; tệp nằm ở files_dir/ho-so-cong-ty/ (tên UUID),
cùng volume tệp đính kèm nên bản sao lưu 23:00 (scripts/backup.sh) đã gồm cả tủ hồ sơ.

Quyền: một hàm duy nhất `level` quyết định ai xem / ai thêm-sửa. "Kế toán" của tủ = mọi tài khoản vai trò finance
(TUẤN chốt 29/12/2026). Hồ sơ người không được xem thì báo "Không tìm thấy" (404) để không lộ là có hồ sơ đó.
Không xóa hồ sơ hay tệp: hồ sơ chuyển Lưu trữ kèm lý do; tệp mới thay bản cũ nhưng bản cũ vẫn giữ.
"""
import hashlib
import io
import os
import re
import uuid
import zipfile
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from . import audit
from . import search as tim
from .config import get_settings
from .errors import BusinessError
from .models import CompanyDocFolder, CompanyDocument, CompanyDocumentFile, User
from .text import fold

SUBDIR = 'ho-so-cong-ty'
READ, WRITE = 'r', 'rw'
# Quyền mặc định theo tủ, ngoài giám đốc (luôn toàn quyền). finance = Kế toán, admin = Quản trị, staff = mọi nhân viên.
FOLDER_RULES = {
    '01': {'finance': READ},   # Pháp lý doanh nghiệp: kế toán xem/tải
    '02': {'finance': WRITE},  # Hợp đồng
    '03': {'finance': WRITE},  # Kế toán - Thuế
    '04': {'finance': WRITE},  # Nhân sự - Tiền lương (có cờ Chỉ GĐ từng hồ sơ)
    '05': {'finance': WRITE},  # Bảo hiểm
    '06': {'finance': READ},   # Ngân hàng: kế toán xem/tải
    '07': {},                  # Thanh tra - Kiểm tra: chỉ GĐ; mở cho kế toán từng hồ sơ bằng "GĐ + Kế toán"
    '08': {'admin': READ},     # Sao lưu dữ liệu: quản trị xem/tải (không lưu mật khẩu/.env)
    '09': {'finance': WRITE, 'admin': READ, 'staff': READ},  # Thông báo - Biểu mẫu: cả công ty xem
}
OVERRIDES = {'inherit': 'Theo tủ', 'gd_only': 'Chỉ giám đốc', 'gd_kt': 'Giám đốc + Kế toán', 'all_staff': 'Mọi nhân viên'}
# Người không phải giám đốc chỉ được để theo tủ hoặc siết lại Chỉ GĐ; mở rộng quyền xem là việc của giám đốc.
NARROW_OVERRIDES = ('inherit', 'gd_only')
FILE_ROLES = {'preview_pdf': 'Bản PDF để xem', 'source_doc': 'Bản gốc (Word/Excel)', 'attachment': 'Tệp kèm'}
SINGLE_ROLES = ('preview_pdf', 'source_doc')  # một bản đang dùng; tải bản mới thì bản cũ thành bản cũ
STATUSES = {'DANG_DUNG': 'Đang dùng', 'LUU_TRU': 'Lưu trữ'}
TEXT_LIMITS = {'doc_code': 64, 'title': 255, 'partner_name': 255, 'tags': 1000, 'note': 4000}

_OFFICE = {
    'docx': ('word/', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    'xlsx': ('xl/', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
}
_OLE = {'doc': 'application/msword', 'xls': 'application/vnd.ms-excel'}
_IMAGES = {'JPEG': (('jpg', 'jpeg'), 'image/jpeg'), 'PNG': (('png',), 'image/png'), 'WEBP': (('webp',), 'image/webp')}
INLINE_TYPES = ('application/pdf', 'image/jpeg', 'image/png', 'image/webp')
ALLOWED_EXT = ('pdf', 'docx', 'xlsx', 'doc', 'xls', 'png', 'jpg', 'jpeg', 'webp', 'zip')
_BAD_TYPE = 'Chỉ nhận tệp PDF, Word, Excel, ảnh JPG/PNG/WEBP hoặc ZIP, và đuôi tệp phải đúng loại.'


# ---------- Quyền ----------


def _is_director(user: User) -> bool:
    return 'director' in user.roles


def _folder_level(user: User, code: str) -> str:
    if _is_director(user):
        return WRITE
    rules = FOLDER_RULES.get(code, {})
    levels = [rules.get('staff', '')] + [rules.get(role, '') for role in user.roles]
    return WRITE if WRITE in levels else READ if READ in levels else ''


def level(user: User, code: str, override: str = 'inherit') -> str:
    """Quyền của người dùng trên một hồ sơ (hoặc trên tủ khi override='inherit'): '' | 'r' | 'rw'."""
    if _is_director(user):
        return WRITE
    folder = _folder_level(user, code)
    if override == 'gd_only':
        return ''
    if override == 'gd_kt':
        return (folder or READ) if 'finance' in user.roles else ''
    if override == 'all_staff':
        return folder or READ
    return folder


def _visible(user: User):
    """Điều kiện SQL: hồ sơ người dùng được xem (đã join CompanyDocFolder)."""
    if _is_director(user):
        return true()
    readable = [code for code in FOLDER_RULES if _folder_level(user, code)]
    conds = [CompanyDocument.access_override == 'all_staff']
    if readable:
        conds.append(and_(CompanyDocument.access_override == 'inherit', CompanyDocFolder.code.in_(readable)))
    if 'finance' in user.roles:
        conds.append(CompanyDocument.access_override == 'gd_kt')
    return or_(*conds)


def _folder(session: Session, code: str) -> CompanyDocFolder:
    f = session.scalar(select(CompanyDocFolder).where(CompanyDocFolder.code == str(code), CompanyDocFolder.is_active.is_(True)))
    if f is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy tủ hồ sơ.', status=404)
    return f


def folders(session: Session, user: User) -> list[tuple[CompanyDocFolder, str]]:
    """Các tủ người dùng mở được kèm quyền trên tủ. Tủ không có quyền nhưng có hồ sơ được mở riêng cho người này
    (vd tủ 07 có hồ sơ "GĐ + Kế toán") vẫn hiện, quyền 'r'."""
    rows = session.scalars(select(CompanyDocFolder).where(CompanyDocFolder.is_active.is_(True)).order_by(CompanyDocFolder.sort_order)).all()
    shared = set(session.scalars(select(CompanyDocument.folder_id).join(CompanyDocFolder)
                                 .where(_visible(user), CompanyDocument.is_test.is_(False)).distinct()))
    out = []
    for f in rows:
        lv = _folder_level(user, f.code)
        if lv or f.id in shared:
            out.append((f, lv or READ))
    return out


def folder_for(session: Session, user: User, code: str) -> tuple[CompanyDocFolder, str]:
    f = _folder(session, code)
    for row, lv in folders(session, user):
        if row.id == f.id:
            return row, lv
    raise BusinessError('NOT_FOUND', 'Không tìm thấy tủ hồ sơ.', status=404)


def can_write_folder(user: User, code: str) -> bool:
    return _folder_level(user, code) == WRITE


def get(session: Session, user: User, doc_id: int, *, lock: bool = False) -> tuple[CompanyDocument, CompanyDocFolder, str]:
    stmt = (select(CompanyDocument, CompanyDocFolder).join(CompanyDocFolder)
            .where(CompanyDocument.id == int(doc_id), _visible(user)))
    row = session.execute(stmt.with_for_update(of=CompanyDocument) if lock else stmt).first()
    if row is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy hồ sơ.', status=404)
    doc, folder = row
    return doc, folder, level(user, folder.code, doc.access_override)


def _writable(session: Session, user: User, doc_id: int, version=None):
    doc, folder, lv = get(session, user, doc_id, lock=True)
    if lv != WRITE:
        raise BusinessError('FORBIDDEN', 'Bạn chỉ được xem hồ sơ này.', status=403)
    if version is not None and int(version) != doc.version:
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa hồ sơ này, hãy tải lại.', {'current': doc.version}, status=409)
    return doc, folder


# ---------- Danh sách, hạn ----------


def expiry_state(doc: CompanyDocument, today: date) -> str:
    """'het_han' đã quá ngày hết hạn, 'sap_het' còn ≤ remind_before_days ngày, '' còn xa hoặc không có hạn."""
    if doc.expiry_date is None or doc.status != 'DANG_DUNG':
        return ''
    if doc.expiry_date < today:
        return 'het_han'
    return 'sap_het' if (doc.expiry_date - today).days <= doc.remind_before_days else ''


def documents_stmt(user: User, *, folder_code: str | None = None, q: str = '', status: str = 'DANG_DUNG',
                   year: int | None = None, expiry: str = '', today: date | None = None):
    """Câu chọn hồ sơ theo quyền và bộ lọc. expiry: 'sap_het' | 'het_han' | 'can_gia_han' | '' (cần today)."""
    stmt = select(CompanyDocument).join(CompanyDocFolder).where(_visible(user), CompanyDocument.is_test.is_(False))
    if folder_code:
        stmt = stmt.where(CompanyDocFolder.code == str(folder_code))
    if status in STATUSES:
        stmt = stmt.where(CompanyDocument.status == status)
    if year:
        stmt = stmt.where(func.extract('year', func.coalesce(CompanyDocument.issued_date, func.date(CompanyDocument.created_at))) == int(year))
    if expiry and today is not None:
        stmt = stmt.where(CompanyDocument.status == 'DANG_DUNG', CompanyDocument.expiry_date.is_not(None))
        if expiry == 'het_han':
            stmt = stmt.where(CompanyDocument.expiry_date < today)
        elif expiry == 'can_gia_han':  # đã hết hạn hoặc sắp hết hạn
            stmt = stmt.where(CompanyDocument.expiry_date - today <= CompanyDocument.remind_before_days)
        elif expiry == 'sap_het':
            stmt = stmt.where(CompanyDocument.expiry_date >= today,
                              CompanyDocument.expiry_date - today <= CompanyDocument.remind_before_days)
        else:
            stmt = stmt.where(false())
    if fold(q):
        stmt = stmt.where(and_(*tim.like_all(CompanyDocument.search_text, q)))
    return stmt


def _search_text(doc: CompanyDocument) -> str:
    return fold(' '.join((doc.doc_code, doc.title, doc.partner_name, doc.tags, doc.note)))


# ---------- Tạo, sửa, lưu trữ ----------


@contextmanager
def _transaction(session: Session):
    try:
        yield
        session.commit()
    except StaleDataError:
        session.rollback()
        raise BusinessError('VERSION_CONFLICT', 'Người khác vừa sửa hồ sơ này, hãy tải lại.', status=409)
    except Exception:
        session.rollback()
        raise


def snapshot(doc: CompanyDocument) -> dict:
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in dict(
        folder_id=doc.folder_id, doc_code=doc.doc_code, title=doc.title, partner_name=doc.partner_name,
        issued_date=doc.issued_date, expiry_date=doc.expiry_date, remind_before_days=doc.remind_before_days,
        access_override=doc.access_override, tags=doc.tags, note=doc.note, status=doc.status,
        archive_reason=doc.archive_reason, version=doc.version).items()}


def _date(value, label: str) -> date | None:
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise BusinessError('BAD_DATE', f'{label} chưa đúng dạng ngày.')


def _clean(user: User, data: dict, current: CompanyDocument | None = None) -> dict:
    out = {}
    for key, limit in TEXT_LIMITS.items():
        if key in data or current is None:
            value = re.sub(r'\s+', ' ', str(data.get(key) or '')).strip() if key != 'note' else str(data.get(key) or '').strip()
            if len(value) > limit:
                raise BusinessError('TOO_LONG', 'Nội dung quá dài.', {'field': key, 'max': limit})
            out[key] = value
    if (current is None or 'title' in data) and not out.get('title'):
        raise BusinessError('TITLE_REQUIRED', 'Nhập tên hồ sơ.')
    for key, label in (('issued_date', 'Ngày ban hành'), ('expiry_date', 'Ngày hết hạn')):
        if key in data or current is None:
            out[key] = _date(data.get(key), label)
    issued = out.get('issued_date', current.issued_date if current else None)
    expiry = out.get('expiry_date', current.expiry_date if current else None)
    if issued and expiry and expiry < issued:
        raise BusinessError('BAD_DATE', 'Ngày hết hạn phải sau ngày ban hành.')
    if 'remind_before_days' in data:
        try:
            days = int(str(data.get('remind_before_days') if data.get('remind_before_days') not in (None, '') else 30))
        except ValueError:
            raise BusinessError('BAD_REMIND', 'Số ngày nhắc trước phải là số.')
        if not 0 <= days <= 365:
            raise BusinessError('BAD_REMIND', 'Số ngày nhắc trước từ 0 đến 365.')
        out['remind_before_days'] = days
    if 'access_override' in data:
        access = str(data.get('access_override') or 'inherit')
        if access not in OVERRIDES:
            raise BusinessError('BAD_ACCESS', 'Mức bảo mật không hợp lệ.')
        changed = current is None or access != current.access_override
        if changed and access not in NARROW_OVERRIDES and not _is_director(user):
            raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được mở rộng người xem hồ sơ.', status=403)
        if current is not None and changed and current.access_override not in NARROW_OVERRIDES and not _is_director(user):
            raise BusinessError('FORBIDDEN', 'Chỉ giám đốc được đổi mức bảo mật giám đốc đã đặt.', status=403)
        out['access_override'] = access
    return out


def create(session: Session, user: User, folder_code: str, data: dict, *, is_test: bool = False) -> CompanyDocument:
    folder = _folder(session, folder_code)
    if not can_write_folder(user, folder.code):
        if _folder_level(user, folder.code):
            raise BusinessError('FORBIDDEN', 'Bạn chỉ được xem tủ hồ sơ này.', status=403)
        raise BusinessError('NOT_FOUND', 'Không tìm thấy tủ hồ sơ.', status=404)
    values = _clean(user, data)
    with _transaction(session):
        doc = CompanyDocument(folder_id=folder.id, created_by=user.id, is_test=is_test, **values)
        doc.search_text = _search_text(doc)
        session.add(doc)
        session.flush()
        audit.record(session, user, 'company_doc.create', 'company_document', str(doc.id), None, snapshot(doc))
    return doc


def update(session: Session, user: User, doc_id: int, version, data: dict) -> CompanyDocument:
    doc, _ = _writable(session, user, doc_id, version)
    if doc.status != 'DANG_DUNG':
        raise BusinessError('BAD_STATUS', 'Hồ sơ đã lưu trữ, hãy mở lại trước khi sửa.', status=409)
    values = _clean(user, {k: v for k, v in data.items() if k in (*TEXT_LIMITS, 'issued_date', 'expiry_date', 'remind_before_days', 'access_override')}, doc)
    before = snapshot(doc)
    with _transaction(session):
        for key, value in values.items():
            setattr(doc, key, value)
        doc.search_text = _search_text(doc)
        session.flush()
        audit.record(session, user, 'company_doc.update', 'company_document', str(doc.id), before, snapshot(doc))
    return doc


def archive(session: Session, user: User, doc_id: int, version, reason: str) -> CompanyDocument:
    reason = str(reason or '').strip()
    if not reason:
        raise BusinessError('REASON_REQUIRED', 'Nhập lý do lưu trữ.')
    doc, _ = _writable(session, user, doc_id, version)
    if doc.status == 'LUU_TRU':
        raise BusinessError('BAD_STATUS', 'Hồ sơ đã lưu trữ.', status=409)
    before = snapshot(doc)
    with _transaction(session):
        doc.status, doc.archived_at, doc.archived_by, doc.archive_reason = 'LUU_TRU', datetime.now(UTC), user.id, reason[:1000]
        session.flush()
        audit.record(session, user, 'company_doc.archive', 'company_document', str(doc.id), before, snapshot(doc), reason=reason[:1000])
    return doc


def restore(session: Session, user: User, doc_id: int, version) -> CompanyDocument:
    doc, _ = _writable(session, user, doc_id, version)
    if doc.status != 'LUU_TRU':
        raise BusinessError('BAD_STATUS', 'Hồ sơ đang dùng.', status=409)
    before = snapshot(doc)
    with _transaction(session):
        doc.status, doc.archived_at, doc.archived_by, doc.archive_reason = 'DANG_DUNG', None, None, ''
        session.flush()
        audit.record(session, user, 'company_doc.restore', 'company_document', str(doc.id), before, snapshot(doc))
    return doc


# ---------- Tệp ----------


def _root() -> Path:
    return Path(get_settings().files_dir)


def _ext(filename: str) -> str:
    name = str(filename or '').strip().lower()
    return name.rsplit('.', 1)[-1] if '.' in name else ''


def detect(data: bytes, filename: str) -> tuple[str, str]:
    """Nhận loại tệp theo nội dung, rồi đòi đuôi tệp khớp loại thật. Trả (đuôi lưu, mime)."""
    ext = _ext(filename)
    if ext not in ALLOWED_EXT:
        raise BusinessError('BAD_FILE_TYPE', _BAD_TYPE)
    if data.startswith(b'%PDF-'):
        kind, mime, ok = 'pdf', 'application/pdf', ('pdf',)
    elif data.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        kind, mime, ok = ext, _OLE.get(ext, ''), ('doc', 'xls')
    elif data.startswith(b'PK\x03\x04'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
        except (zipfile.BadZipFile, ValueError):
            raise BusinessError('BAD_FILE_TYPE', _BAD_TYPE)
        kind = 'zip'
        if '[Content_Types].xml' in names:
            kind = next((k for k, (prefix, _) in _OFFICE.items() if any(n.startswith(prefix) for n in names)), 'zip')
        mime = _OFFICE[kind][1] if kind in _OFFICE else 'application/zip'
        ok = (kind,) if kind in _OFFICE else ('zip',)
        if ext == 'zip' and kind in _OFFICE:  # tệp Office nén đổi đuôi .zip vẫn là zip hợp lệ
            kind, mime, ok = 'zip', 'application/zip', ('zip',)
    else:
        try:
            with Image.open(io.BytesIO(data)) as im:
                fmt = im.format
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
            raise BusinessError('BAD_FILE_TYPE', _BAD_TYPE)
        if fmt not in _IMAGES:
            raise BusinessError('BAD_FILE_TYPE', _BAD_TYPE)
        ok, mime = _IMAGES[fmt]
        kind = ext if ext in ok else ok[0]
    if ext not in ok or not mime:
        raise BusinessError('BAD_FILE_TYPE', _BAD_TYPE)
    return ('jpg' if kind == 'jpeg' else kind), mime


def _safe_name(filename: str) -> str:
    name = os.path.basename(str(filename or '').replace('\\', '/')).strip()
    name = re.sub(r'[\x00-\x1f\x7f]', '', name)
    return (name or 'tep')[:255]


def add_file(session: Session, user: User, doc_id: int, file_role: str, filename: str, data: bytes) -> CompanyDocumentFile:
    if file_role not in FILE_ROLES:
        raise BusinessError('BAD_ROLE', 'Loại tệp phải là bản PDF để xem, bản gốc hoặc tệp kèm.')
    if not data:
        raise BusinessError('EMPTY_FILE', 'Tệp rỗng.')
    max_mb = get_settings().ho_so_max_mb
    if len(data) > max_mb * 1024 * 1024:
        raise BusinessError('FILE_TOO_LARGE', f'Tệp quá lớn (tối đa {max_mb} MB).', {'max_mb': max_mb})
    ext, mime = detect(data, filename)
    if file_role == 'preview_pdf' and mime not in INLINE_TYPES:
        raise BusinessError('BAD_FILE_TYPE', 'Bản để xem phải là PDF hoặc ảnh.')
    doc, _ = _writable(session, user, doc_id)
    if doc.status != 'DANG_DUNG':
        raise BusinessError('BAD_STATUS', 'Hồ sơ đã lưu trữ, hãy mở lại trước khi thêm tệp.', status=409)
    now = datetime.now(UTC)
    rel = f'{SUBDIR}/{now:%Y/%m}/{uuid.uuid4().hex}.{ext}'
    target = _root() / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix('.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, target)
    try:
        with _transaction(session):
            version = 1
            if file_role in SINGLE_ROLES:
                old = session.scalar(select(CompanyDocumentFile).where(
                    CompanyDocumentFile.document_id == doc.id, CompanyDocumentFile.file_role == file_role,
                    CompanyDocumentFile.is_current.is_(True)).with_for_update())
                if old is not None:
                    old.is_current = False
                    version = old.file_version + 1
                    session.flush()
            f = CompanyDocumentFile(document_id=doc.id, file_role=file_role, file_version=version,
                                    original_name=_safe_name(filename), storage_rel_path=rel, mime_type=mime,
                                    size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user.id)
            session.add(f)
            doc.updated_at = now  # đổi hồ sơ → tăng version, người đang mở form cũ phải tải lại
            session.flush()
            audit.record(session, user, 'company_doc.file_add', 'company_document', str(doc.id), None,
                         {'file_id': f.id, 'file_role': file_role, 'file_version': version, 'name': f.original_name,
                          'size': f.size_bytes, 'sha256': f.sha256})
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return f


def files_for(session: Session, user: User, doc_id: int) -> list[CompanyDocumentFile]:
    doc, _, _ = get(session, user, doc_id)
    return list(session.scalars(select(CompanyDocumentFile).where(CompanyDocumentFile.document_id == doc.id)
                                .order_by(CompanyDocumentFile.file_role, CompanyDocumentFile.is_current.desc(),
                                          CompanyDocumentFile.file_version.desc(), CompanyDocumentFile.id)))


def open_file(session: Session, user: User, file_id: int, *, download: bool = False) -> tuple[Path, CompanyDocumentFile, bool]:
    """Kiểm quyền, ghi nhật ký mỗi lượt xem/tải, trả (đường dẫn, tệp, xem ngay trên web?)."""
    f = session.get(CompanyDocumentFile, int(file_id))
    if f is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy tệp.', status=404)
    get(session, user, f.document_id)
    root = _root().resolve()
    path = (root / f.storage_rel_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise BusinessError('NOT_FOUND', 'Không tìm thấy tệp trên máy chủ.', status=404)
    inline = not download and f.mime_type in INLINE_TYPES
    audit.record(session, user, 'company_doc.view' if inline else 'company_doc.download', 'company_document_file',
                 str(f.id), None, {'document_id': f.document_id, 'name': f.original_name})
    session.commit()
    return path, f, inline


# ---------- Số đếm cho màn hình (PR 2) ----------


def _count(session: Session, stmt) -> int:
    return session.scalar(select(func.count()).select_from(stmt.subquery())) or 0


def folder_stats(session: Session, user: User, today: date) -> dict[str, dict]:
    """{mã tủ: {dang_dung, sap_het, het_han}} trên hồ sơ người dùng được xem."""
    rows = session.execute(select(CompanyDocFolder.code, CompanyDocument.expiry_date, CompanyDocument.remind_before_days)
                           .join(CompanyDocFolder).where(_visible(user), CompanyDocument.is_test.is_(False),
                                                         CompanyDocument.status == 'DANG_DUNG')).all()
    out: dict[str, dict] = {}
    for code, expiry, remind in rows:
        s = out.setdefault(code, dict(dang_dung=0, sap_het=0, het_han=0))
        s['dang_dung'] += 1
        if expiry is not None:
            if expiry < today:
                s['het_han'] += 1
            elif (expiry - today).days <= remind:
                s['sap_het'] += 1
    return out


def expiring(session: Session, user: User, today: date, limit: int = 8) -> tuple[list, int]:
    """Hồ sơ đã hết hạn hoặc sắp hết hạn, gần hạn nhất trước: (dòng đầu, tổng số)."""
    stmt = documents_stmt(user, expiry='can_gia_han', today=today)
    rows = session.execute(stmt.add_columns(CompanyDocFolder).order_by(CompanyDocument.expiry_date, CompanyDocument.id).limit(limit)).all()
    return list(rows), _count(session, stmt)


def tab_counts(session: Session, user: User, folder_code: str | None, today: date, q: str = '', year: int | None = None) -> dict:
    base = dict(folder_code=folder_code, q=q, year=year, today=today)
    return dict(dang_dung=_count(session, documents_stmt(user, **base)),
                sap_het=_count(session, documents_stmt(user, expiry='sap_het', **base)),
                het_han=_count(session, documents_stmt(user, expiry='het_han', **base)),
                luu_tru=_count(session, documents_stmt(user, status='LUU_TRU', **base)))


def years(session: Session, user: User, folder_code: str | None) -> list[int]:
    stmt = documents_stmt(user, folder_code=folder_code, status='').subquery()
    year = func.extract('year', func.coalesce(stmt.c.issued_date, func.date(stmt.c.created_at)))
    return [int(y) for y in session.scalars(select(year).distinct().order_by(year.desc())) if y is not None]


def files_by_doc(session: Session, doc_ids: list[int]) -> dict[int, list[CompanyDocumentFile]]:
    """Tệp đang dùng của các hồ sơ (đã lọc quyền ở bước chọn hồ sơ), để hiện cột Tệp."""
    out: dict[int, list] = {i: [] for i in doc_ids}
    if doc_ids:
        for f in session.scalars(select(CompanyDocumentFile).where(CompanyDocumentFile.document_id.in_(doc_ids),
                                                                   CompanyDocumentFile.is_current.is_(True))
                                 .order_by(CompanyDocumentFile.file_role, CompanyDocumentFile.id)):
            out[f.document_id].append(f)
    return out


def view_log(session: Session, user: User, doc: CompanyDocument, limit: int = 20) -> list:
    """Ai đã xem / tải tệp của hồ sơ: chỉ giám đốc thấy."""
    if not _is_director(user):
        return []
    from .models import AuditLog
    ids = [str(i) for i in session.scalars(select(CompanyDocumentFile.id).where(CompanyDocumentFile.document_id == doc.id))]
    if not ids:
        return []
    return list(session.execute(select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.user_id)
                                .where(AuditLog.entity == 'company_document_file', AuditLog.entity_id.in_(ids),
                                       AuditLog.action.in_(('company_doc.view', 'company_doc.download')))
                                .order_by(AuditLog.id.desc()).limit(limit)).all())


def can_set_wide(user: User) -> bool:
    return _is_director(user)


# ---------- Chữ ký số trong PDF (29/12/2026: ký bằng Foxit rồi kéo thả bản đã ký) ----------
_SIGNED: dict[str, bool] = {}
_SCAN = 2 * 1024 * 1024


def is_signed(f: CompanyDocumentFile) -> bool:
    """PDF có trường chữ ký số (/ByteRange + /Sig) không. Chỉ nhận biết có chữ ký, KHÔNG kiểm chứng thư còn hạn.
    Đọc 2 MB đầu và cuối tệp (Foxit/Adobe ký bằng cách ghi nối thêm vào cuối); tệp không đổi nên nhớ theo tên lưu (UUID)."""
    if f.mime_type != 'application/pdf':
        return False
    if f.storage_rel_path not in _SIGNED:
        path = _root() / f.storage_rel_path
        try:
            with open(path, 'rb') as fh:
                head = fh.read(_SCAN)
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(len(head), size - _SCAN))
                tail = fh.read()
        except OSError:
            return False
        _SIGNED[f.storage_rel_path] = any(b'/ByteRange' in part and re.search(rb'/Type\s*/Sig\b|/FT\s*/Sig\b', part) is not None
                            for part in (head, tail))
    return _SIGNED[f.storage_rel_path]
