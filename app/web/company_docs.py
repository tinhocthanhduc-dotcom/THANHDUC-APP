"""Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026, mẫu màn hình duyệt 29/12/2026).

Màn: Tủ hồ sơ (9 tủ + hồ sơ cần gia hạn) · Một tủ (tab, tìm không dấu, năm, 25/trang) · Xem hồ sơ (xem PDF/ảnh ngay,
tệp + bản cũ, ai đã xem) · Thêm/Sửa hồ sơ. Quyền nằm hết ở app/company_docs.py; ở đây chỉ gọi service.
Mọi lượt xem/tải tệp đi qua /ho-so-cong-ty/file/{id}: kiểm đăng nhập + quyền, ghi nhật ký, không để trình duyệt đoán loại tệp.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import company_docs as svc
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import CompanyDocFolder, CompanyDocument, User
from . import checked_form, paging, render, web_user
from .lists import _today

router = APIRouter()
BASE = '/ho-so-cong-ty'
TABS = (('dang-dung', 'Đang dùng', 'dang_dung'), ('sap-het', 'Sắp hết hạn', 'sap_het'),
        ('het-han', 'Hết hạn', 'het_han'), ('luu-tru', 'Lưu trữ', 'luu_tru'))
_KIND = {'application/pdf': 'PDF', 'image/jpeg': 'Ảnh', 'image/png': 'Ảnh', 'image/webp': 'Ảnh', 'application/zip': 'ZIP',
         'application/msword': 'Word', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'Word',
         'application/vnd.ms-excel': 'Excel', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'Excel'}
FIELDS = ('title', 'doc_code', 'partner_name', 'issued_date', 'expiry_date', 'remind_before_days', 'tags', 'note', 'access_override')


def kind_of(f) -> str:
    return _KIND.get(f.mime_type, 'Tệp')


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f'{n / 1024 / 1024:.1f} MB'.replace('.', ',')
    return f'{max(1, round(n / 1024))} KB'


def files_text(files) -> str:
    main = [kind_of(f) for f in files if f.file_role != 'attachment']
    extra = sum(1 for f in files if f.file_role == 'attachment')
    return ' · '.join(main + ([f'{extra} kèm'] if extra else [])) or 'Chưa có tệp'


def expiry_note(doc, today) -> tuple[str, str]:
    """(chữ, tone) cho cột Hết hạn: 'Hết hạn 3 ngày' / 'Còn 9 ngày'."""
    state = svc.expiry_state(doc, today)
    if not state:
        return '', ''
    days = (doc.expiry_date - today).days
    if state == 'het_han':
        return f'Hết hạn {-days} ngày', 'huy'
    return ('Hết hạn hôm nay' if days == 0 else f'Còn {days} ngày'), 'cho'


def who_text(code: str) -> str:
    """Ai được làm gì ở tủ, theo quyền mặc định (giám đốc luôn toàn quyền)."""
    rules = svc.FOLDER_RULES.get(code, {})
    if rules.get('staff'):
        return 'Cả công ty xem'
    parts = [f"{label}: {'xem, thêm, sửa' if rules[role] == svc.WRITE else 'xem'}"
             for role, label in (('finance', 'Kế toán'), ('admin', 'Quản trị')) if rules.get(role)]
    return ' · '.join(parts) or 'Chỉ giám đốc'


def access_text(doc, code: str) -> str:
    if doc.access_override == 'inherit':
        return 'Theo tủ'
    return svc.OVERRIDES[doc.access_override]


def _rows(session, docs, today):
    files = svc.files_by_doc(session, [d.id for d, _ in docs])
    out = []
    for doc, folder in docs:
        note, tone = expiry_note(doc, today)
        out.append(dict(doc=doc, folder=folder, files=files_text(files[doc.id]), note=note, tone=tone,
                        access=access_text(doc, folder.code)))
    return out


def _year(raw) -> int | None:
    try:
        y = int(raw)
    except (TypeError, ValueError):
        return None
    return y if 1990 <= y <= 2200 else None


# ---------- Tủ hồ sơ ----------


@router.get(BASE)
def home(request: Request, q: str = '', han: str = '', trang: str = '', so: str = '',
         user: User = Depends(web_user), session: Session = Depends(get_session)):
    today = _today()
    q = q.strip()[:100]
    if q or han == '1':
        stmt = svc.documents_stmt(user, q=q, expiry='can_gia_han' if han == '1' else '', today=today)
        total = svc._count(session, stmt)
        p = paging.build(trang, so, total, dict(q=q, han=han))
        order = (CompanyDocument.expiry_date, CompanyDocument.id) if han == '1' else (CompanyDocument.updated_at.desc(), CompanyDocument.id.desc())
        docs = session.execute(stmt.add_columns(CompanyDocFolder).order_by(*order).offset(p['offset']).limit(p['size'])).all()
        return render(request, 'ho_so_tim.jinja', q=q, han=han == '1', rows=_rows(session, docs, today), p=p)
    stats = svc.folder_stats(session, user, today)
    tus = []
    for folder, lv in svc.folders(session, user):
        s = stats.get(folder.code, dict(dang_dung=0, sap_het=0, het_han=0))
        warn = ' · '.join(x for x in ((f"{s['het_han']} đã hết hạn" if s['het_han'] else ''),
                                      (f"{s['sap_het']} sắp hết hạn" if s['sap_het'] else '')) if x)
        tus.append(dict(f=folder, n=s['dang_dung'], warn=warn, bad=bool(s['het_han']),
                        who=who_text(folder.code) if 'director' in user.roles else ('Bạn: xem, thêm, sửa' if lv == svc.WRITE else 'Bạn: xem')))
    soon, soon_total = svc.expiring(session, user, today)
    soon_rows = [dict(doc=d, folder=f, note=expiry_note(d, today)) for d, f in soon]
    return render(request, 'ho_so_cong_ty.jinja', tus=tus, total=sum(t['n'] for t in tus), soon=soon_rows, soon_total=soon_total,
                  bad_n=sum(s['het_han'] for s in stats.values()))


# ---------- Xem hồ sơ (đặt trước /{code} cho rõ; hai đường dẫn khác số đoạn) ----------


def _doc_page(request, session, user, doc_id, error=None, status=200):
    today = _today()
    doc, folder, lv = svc.get(session, user, doc_id)
    files = svc.files_for(session, user, doc.id)
    current = [f for f in files if f.is_current]
    old = [f for f in files if not f.is_current]
    preview = next((f for f in current if f.file_role == 'preview_pdf'), None)
    if preview is None:
        preview = next((f for f in current if f.mime_type in svc.INLINE_TYPES), None)
    names = dict(session.execute(select(User.id, User.full_name).where(User.id.in_({doc.created_by, doc.archived_by} - {None}))).all())
    note, tone = expiry_note(doc, today)
    return render(request, 'ho_so_xem.jinja', doc=doc, folder=folder, can_write=lv == svc.WRITE, current=current, old=old,
                  preview=preview, roles=svc.FILE_ROLES, signed={f.id: svc.is_signed(f) for f in files}, kind_of=kind_of, size_text=size_text, note=note, tone=tone,
                  access=access_text(doc, folder.code), who=who_text(folder.code), names=names,
                  log=svc.view_log(session, user, doc), max_mb=get_settings().ho_so_max_mb,
                  accept=','.join('.' + e for e in svc.ALLOWED_EXT), error=error.message if error else None,
                  error_code=error.code if error else '', status=status)


@router.get(BASE + '/ho-so/{doc_id}')
def view(request: Request, doc_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _doc_page(request, session, user, doc_id)


def _fallback(exc: BusinessError):
    """Lỗi quyền / không tìm thấy thì để trang lỗi chung; lỗi nhập liệu thì vẽ lại form."""
    if exc.status in (403, 404):
        raise exc


async def _uploads(form, name: str) -> list[tuple[str, bytes]]:
    limit = get_settings().ho_so_max_mb * 1024 * 1024
    out = []
    for up in form.getlist(name):
        if not isinstance(up, UploadFile) or not up.filename:
            continue
        data = await up.read(limit + 1)
        if len(data) > limit:
            raise BusinessError('FILE_TOO_LARGE', f'“{up.filename}” quá lớn (tối đa {get_settings().ho_so_max_mb} MB).')
        if not data:
            raise BusinessError('EMPTY_FILE', f'“{up.filename}” rỗng.')
        try:
            kind = svc.detect(data, up.filename)
        except BusinessError as exc:
            raise BusinessError(exc.code, f'“{up.filename}” không nhận: {exc.message[0].lower()}{exc.message[1:]}')
        out.append((up.filename, data, kind[1]))
    return out


async def _all_uploads(form) -> list[tuple[str, str, bytes]]:
    """Đọc và kiểm hết tệp trước khi lưu gì, để tệp sai không để lại hồ sơ dở."""
    picked = []
    for role in svc.FILE_ROLES:
        files = await _uploads(form, role)
        if role in svc.SINGLE_ROLES:
            files = files[:1]
        if role == 'preview_pdf' and any(mime not in svc.INLINE_TYPES for _, _, mime in files):
            raise BusinessError('BAD_FILE_TYPE', 'Bản để xem phải là PDF hoặc ảnh.')
        picked += [(role, name, data) for name, data, _ in files]
    return picked


@router.post(BASE + '/ho-so/{doc_id}/tep')
async def add_files(request: Request, doc_id: int, form=Depends(checked_form), user: User = Depends(web_user),
                    session: Session = Depends(get_session)):
    try:
        picked = await _all_uploads(form)
        if not picked:
            raise BusinessError('EMPTY_FILE', 'Chọn tệp cần tải lên.')
        for role, name, data in picked:
            svc.add_file(session, user, doc_id, role, name, data)
    except BusinessError as exc:
        session.rollback()
        _fallback(exc)
        return _doc_page(request, session, user, doc_id, exc, status=exc.status)
    return RedirectResponse(f"{BASE}/ho-so/{doc_id}?da={'ky' if form.get('ky') == '1' else 'tep'}", status_code=303)


@router.post(BASE + '/ho-so/{doc_id}/luu-tru')
def archive(request: Request, doc_id: int, form=Depends(checked_form), user: User = Depends(web_user),
            session: Session = Depends(get_session)):
    try:
        svc.archive(session, user, doc_id, form.get('version'), form.get('reason', ''))
    except BusinessError as exc:
        session.rollback()
        _fallback(exc)
        return _doc_page(request, session, user, doc_id, exc, status=exc.status)
    return RedirectResponse(f'{BASE}/ho-so/{doc_id}?da=luu-tru', status_code=303)


@router.post(BASE + '/ho-so/{doc_id}/mo-lai')
def restore(request: Request, doc_id: int, form=Depends(checked_form), user: User = Depends(web_user),
            session: Session = Depends(get_session)):
    try:
        svc.restore(session, user, doc_id, form.get('version'))
    except BusinessError as exc:
        session.rollback()
        _fallback(exc)
        return _doc_page(request, session, user, doc_id, exc, status=exc.status)
    return RedirectResponse(f'{BASE}/ho-so/{doc_id}?da=mo-lai', status_code=303)


# ---------- Thêm / sửa ----------


def _form_page(request, session, user, folder, values, doc=None, error=None, status=200):
    return render(request, 'ho_so_form.jinja', folder=folder, doc=doc, v=values, overrides=svc.OVERRIDES,
                  wide=svc.can_set_wide(user), who=who_text(folder.code), max_mb=get_settings().ho_so_max_mb,
                  accept=','.join('.' + e for e in svc.ALLOWED_EXT), error=error.message if error else None,
                  error_code=error.code if error else '', status=status)


def _values(form) -> dict:
    return {k: str(form.get(k) or '') for k in FIELDS}


@router.get(BASE + '/ho-so/{doc_id}/sua')
def edit_page(request: Request, doc_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    doc, folder, lv = svc.get(session, user, doc_id)
    if lv != svc.WRITE:
        raise BusinessError('FORBIDDEN', 'Bạn chỉ được xem hồ sơ này.', status=403)
    values = {k: ('' if getattr(doc, k) is None else str(getattr(doc, k))) for k in FIELDS}
    return _form_page(request, session, user, folder, values, doc)


@router.post(BASE + '/ho-so/{doc_id}/sua')
def edit(request: Request, doc_id: int, form=Depends(checked_form), user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    try:
        svc.update(session, user, doc_id, form.get('version'), _values(form))
    except BusinessError as exc:
        session.rollback()
        _fallback(exc)
        doc, folder, _ = svc.get(session, user, doc_id)
        return _form_page(request, session, user, folder, _values(form), doc, exc, status=exc.status)
    return RedirectResponse(f'{BASE}/ho-so/{doc_id}?da=sua', status_code=303)


@router.get(BASE + '/{code}/them')
def new_page(request: Request, code: str, user: User = Depends(web_user), session: Session = Depends(get_session)):
    folder, _ = svc.folder_for(session, user, code)
    if not svc.can_write_folder(user, folder.code):
        raise BusinessError('FORBIDDEN', 'Bạn chỉ được xem tủ hồ sơ này.', status=403)
    return _form_page(request, session, user, folder, dict(remind_before_days='30', access_override='inherit'))


@router.post(BASE + '/{code}/them')
async def create(request: Request, code: str, form=Depends(checked_form), user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    folder, _ = svc.folder_for(session, user, code)
    try:
        picked = await _all_uploads(form)
        doc = svc.create(session, user, folder.code, _values(form))
        for role, name, data in picked:
            svc.add_file(session, user, doc.id, role, name, data)
    except BusinessError as exc:
        session.rollback()
        _fallback(exc)
        return _form_page(request, session, user, folder, _values(form), None, exc, status=exc.status)
    return RedirectResponse(f'{BASE}/ho-so/{doc.id}?da=them', status_code=303)


# ---------- Một tủ ----------


@router.get(BASE + '/{code}')
def folder_page(request: Request, code: str, tab: str = 'dang-dung', q: str = '', nam: str = '', trang: str = '', so: str = '',
                user: User = Depends(web_user), session: Session = Depends(get_session)):
    today = _today()
    folder, lv = svc.folder_for(session, user, code)
    q, year = q.strip()[:100], _year(nam)
    tab = tab if tab in {t for t, _, _ in TABS} else 'dang-dung'
    counts = svc.tab_counts(session, user, folder.code, today, q, year)
    link = paging.linker(f'{BASE}/{folder.code}', dict(tab=tab, q=q, nam=year or ''))
    tabs = [dict(label=label, n=counts[key], on=t == tab, href=link(tab='' if t == 'dang-dung' else t)) for t, label, key in TABS]
    filt = dict(folder_code=folder.code, q=q, year=year, today=today)
    stmt = {'dang-dung': lambda: svc.documents_stmt(user, **filt), 'sap-het': lambda: svc.documents_stmt(user, expiry='sap_het', **filt),
            'het-han': lambda: svc.documents_stmt(user, expiry='het_han', **filt),
            'luu-tru': lambda: svc.documents_stmt(user, status='LUU_TRU', **filt)}[tab]()
    total = svc._count(session, stmt)
    p = paging.build(trang, so, total, dict(tab=tab if tab != 'dang-dung' else '', q=q, nam=year or ''))
    order = (CompanyDocument.expiry_date, CompanyDocument.id) if tab in ('sap-het', 'het-han') else \
        (CompanyDocument.issued_date.desc().nulls_last(), CompanyDocument.id.desc())
    docs = session.execute(stmt.add_columns(CompanyDocFolder).order_by(*order).offset(p['offset']).limit(p['size'])).all()
    year_links = [dict(label='Tất cả', on=year is None, href=link(nam=''))] + \
        [dict(label=str(y), on=y == year, href=link(nam=y)) for y in svc.years(session, user, folder.code)]
    return render(request, 'ho_so_tu.jinja', folder=folder, can_write=lv == svc.WRITE, rows=_rows(session, docs, today),
                  tabs=tabs, tab=tab, q=q, year=year, year_links=year_links, p=p, counts=counts,
                  who=who_text(folder.code) if 'director' in user.roles else ('Bạn: xem, thêm, sửa' if lv == svc.WRITE else 'Bạn: xem'))


@router.get(BASE + '/file/{file_id}')
def open_file(request: Request, file_id: int, tai: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    path, f, inline = svc.open_file(session, user, file_id, download=tai == '1')
    return FileResponse(path, media_type=f.mime_type, filename=f.original_name,
                        content_disposition_type='inline' if inline else 'attachment',
                        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store',
                                 'X-Frame-Options': 'SAMEORIGIN'})
