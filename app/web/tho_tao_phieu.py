"""Nút + ở màn thợ: thợ tự tạo phiếu phát sinh ngoài app (TUẤN duyệt mẫu 05/12/2026).

Một màn: chọn khách (tìm khách có trong app hoặc + Tạo mới), máy, loại việc, lỗi, khách đến từ, chụp 1 ảnh,
vuốt Tạo phiếu. Logic ở app/service_tech_create.py; màn này chỉ đọc form và gọi vào đó.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import customers as customer_svc
from .. import equipment as equipment_svc
from .. import form_keys
from .. import service_tech_create as tech_create
from .. import service_tickets as svc
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, CustomerSite, Equipment, Product, User
from ..schemas import CustomerCreate, CustomerIn, EquipmentIn, ServiceTicketIn
from . import _error_text, checked_form, render, web_user
from .technician import technician_user

router = APIRouter()


def _creator(user: User = Depends(technician_user)):
    if not tech_create.enabled():
        raise BusinessError('DISABLED', 'Giám đốc đang tắt chức năng thợ tự tạo phiếu.', status=403)
    return user


def _customer_row(c: Customer) -> dict:
    phone = next((p.phone for p in c.phones if not p.is_contact), '')
    sub = ' · '.join(x for x in (c.code, phone, (c.address or '')[:60]) if x)
    return dict(code=c.code, name=c.name, sub=sub)


def _form_page(request, session, user, form=None, error='', error_code='', status=200):
    form = form or {}
    customer = session.get(Customer, str(form.get('customer_code', ''))[:16]) if form.get('customer_code') else None
    from ..equipment_custody import ACCESSORIES
    return render(request, 'tho_phieu_moi.jinja', kinds={k: v for k, v in _kind_labels().items()}, sources=tech_create.SOURCES,
                  accessories=ACCESSORIES,
                  faults=tech_create.FAULTS, f=form, picked=_customer_row(customer) if customer and customer.status == 'DANG_DUNG' else None,
                  error=error, error_code=error_code, status=status)


def _kind_labels():
    # Khách mang tới (TUẤN 17/12/2026): thợ đang ở cửa hàng nhận máy khách mang tới, máy vào Kho kỹ thuật như nhận tại quầy.
    return {'SUA_TAI_CHO': 'Sửa tại chỗ', 'MANG_VE': 'Mang về', 'MUC_DINH_KY': 'Mực định kỳ', tech_create.WALK_IN: 'Khách mang tới'}


@router.get('/tho/phieu-moi')
def new(request: Request, user: User = Depends(_creator), session: Session = Depends(get_session)):
    return _form_page(request, session, user)


@router.get('/tho/phieu-moi/tim-khach')
def find_customer(q: str = '', user: User = Depends(_creator), session: Session = Depends(get_session)):
    q = q.strip()[:100]
    if len(q) < 2:
        return JSONResponse(dict(rows=[]))
    rows = [c for c in customer_svc.search(session, q) if c.status == 'DANG_DUNG'][:10]
    return JSONResponse(dict(rows=[_customer_row(c) for c in rows]))


@router.get('/tho/phieu-moi/may')
def machines(khach: str = '', user: User = Depends(_creator), session: Session = Depends(get_session)):
    c = session.get(Customer, khach[:16]) if khach else None
    if c is None or c.status != 'DANG_DUNG':
        return JSONResponse(dict(sites=[], machines=[]))
    sites = session.scalars(select(CustomerSite).where(CustomerSite.customer_code == c.code, CustomerSite.active.is_(True)).order_by(CustomerSite.id))
    rows = session.execute(select(Equipment, equipment_svc.name_column()).outerjoin(Product, Product.code == Equipment.product_code)
                           .where(Equipment.customer_code == c.code, Equipment.active.is_(True)).order_by(Equipment.serial))
    return JSONResponse(dict(
        sites=[dict(id=s.id, name=s.name, address=s.address or '') for s in sites],
        machines=[dict(serial=e.serial, name=name or e.model_name or '', site_id=e.site_id) for e, name in rows]))


@router.post('/tho/phieu-moi/khach')
def quick_customer(request: Request, form=Depends(checked_form), user: User = Depends(_creator), session: Session = Depends(get_session)):
    """Tạo nhanh khách cá nhân (tên + SĐT), không công nợ: khách mới thu tiền ngay."""
    try:
        body = CustomerCreate(customer=CustomerIn(kind='CA_NHAN', name=str(form.get('name', '')).strip(),
                                                  phones=[str(form.get('phone', '')).strip()] if str(form.get('phone', '')).strip() else []))
        c, _warnings = customer_svc.create(session, user, body)
    except (BusinessError, ValidationError) as exc:
        session.rollback()
        request.state.form_business_error = True
        if isinstance(exc, ValidationError):
            return JSONResponse(dict(error=_error_text(exc), form_key=form_keys.form_key()), status_code=422)
        msg = exc.message
        if exc.code in ('DUPLICATE_PHONE', 'PHONE_IN_USE') and (exc.details or {}).get('name'):
            msg = f"SĐT đã thuộc khách {exc.details['name']}. Tìm khách đó ở ô tìm khách."
        return JSONResponse(dict(error=msg, form_key=form_keys.form_key()), status_code=exc.status)
    session.refresh(c)
    return JSONResponse(dict(customer=_customer_row(c), form_key=form_keys.form_key()), status_code=201)


def _photo(form):
    from starlette.datastructures import UploadFile
    upload = form.get('photo')
    return upload if isinstance(upload, UploadFile) and upload.filename else None


@router.post('/tho/phieu-moi')
async def create(request: Request, form=Depends(checked_form), user: User = Depends(_creator), session: Session = Depends(get_session)):
    data = {k: str(form.get(k, '') or '').strip() for k in ('customer_code', 'site_id', 'serial', 'kind', 'lead_source', 'note',
                                                             'new_model', 'new_serial', 'no_serial', 'gps_lat', 'gps_lng', 'gps_accuracy',
                                                             'accessories_note', 'condition_note')}
    faults = [str(x).strip()[:60] for x in form.getlist('fault') if str(x).strip()][:10]
    data['faults'] = faults
    data['accessories'] = [str(v) for v in form.getlist('accessories')][:10]
    walk_in = data['kind'] == tech_create.WALK_IN
    try:
        upload = _photo(form)
        photo = None
        if upload is not None:
            raw = await upload.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
            if raw.startswith(b'%PDF-'):
                raise BusinessError('BAD_FILE_TYPE', 'Ảnh máy phải là ảnh.')
            photo = (upload.filename or 'anh.jpg', raw)
        symptom = ', '.join(faults) + (('. ' if faults else '') + data['note'] if data['note'] else '')
        new_machine = None
        if data['kind'] in tech_create.NO_MACHINE_KINDS and data['serial'] == '__MOI__' and not data['new_model'] and not data['new_serial']:
            # Lỡ chọn + Máy mới nhưng để trống: coi như không chọn máy (TUẤN 12/12/2026).
            data['serial'] = ''
        if data['serial'] == '__MOI__':
            if not data['new_model']:
                raise BusinessError('MODEL_REQUIRED', 'Nhập tên máy mới (vd HP M404).')
            if not data['new_serial'] and not data['no_serial']:
                raise BusinessError('SERIAL_REQUIRED', 'Nhập số serial, hoặc tick "Máy không có serial".')
            new_machine = EquipmentIn(serial=svc.TEMP_SERIAL if data['no_serial'] else data['new_serial'], model_name=data['new_model'][:160],
                                      customer_code=data['customer_code'] or None, condition='CU')
        if not data['customer_code']:
            raise BusinessError('CUSTOMER_REQUIRED', 'Chọn khách hàng.')
        if not data['serial'] and data['kind'] not in tech_create.NO_MACHINE_KINDS:
            # Mực định kỳ (12/12/2026) và Sửa tại chỗ (18/12/2026: khách mang hộp mực tới nạp lấy liền, gắn mực,
            # vệ sinh) không bắt chọn máy. Mang về / Khách mang tới vẫn phải có máy vì máy vào xưởng.
            raise BusinessError('MACHINE_REQUIRED', 'Chọn máy của khách hoặc Máy mới.')
        if not faults and len(data['note']) < 3:
            raise BusinessError('SYMPTOM_REQUIRED', 'Chọn lỗi hoặc ghi yêu cầu của khách.')
        body = ServiceTicketIn(customer_code=data['customer_code'], site_id=int(data['site_id']) if data['site_id'].isdigit() else None,
                               serial=None if new_machine else (data['serial'] or None), new_machine=new_machine,
                               kind='MANG_VE' if walk_in else (data['kind'] or None), priority='THUONG', symptom=symptom[:4000])
        gps = f"{data['gps_lat']},{data['gps_lng']} ±{data['gps_accuracy'] or '?'}m" if data['gps_lat'] and data['gps_lng'] else ''
        if walk_in:
            from .custody import _accessory_values
            t = tech_create.create_walk_in(session, user, body, _accessory_values(form), data['accessories_note'],
                                           data['condition_note'], photo, gps[:80])
        else:
            t = tech_create.create(session, user, body, data['lead_source'], photo, gps[:80])
    except (BusinessError, ValidationError) as exc:
        session.rollback()
        session.refresh(user)
        if isinstance(exc, ValidationError):
            return _form_page(request, session, user, data, _error_text(exc), 'BAD_FORM', 422)
        return _form_page(request, session, user, data, exc.message, exc.code, exc.status)
    if walk_in:
        # Máy khách mang tới vào Kho kỹ thuật chờ sửa ở xưởng, chưa giao thợ: về màn Hôm nay kèm số phiếu.
        return RedirectResponse(f'/tho?khach_toi={t.number}', status_code=303)
    # Tạo xong vào thẳng phiếu vừa tạo, mọi loại việc (TUẤN 12/12/2026).
    return RedirectResponse(f'/tho/phieu/{t.id}?da_luu=1', status_code=303)



@router.post('/dich-vu/{ticket_id}/xac-nhan-tho-tao')
def confirm(request: Request, ticket_id: int, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Điều phối xác nhận phiếu thợ tự tạo: từ đây phiếu được tính hoa hồng."""
    raw = str(form.get('version', '') or '')
    tech_create.confirm(session, user, ticket_id, int(raw) if raw.isdigit() else None)
    back = str(form.get('quay_ve', '') or '')
    if not (back.startswith('/dieu-phoi') or back.startswith('/dich-vu/')) or '//' in back or '\\' in back or len(back) > 200:
        back = f'/dich-vu/{ticket_id}'
    return RedirectResponse(back, status_code=303)
