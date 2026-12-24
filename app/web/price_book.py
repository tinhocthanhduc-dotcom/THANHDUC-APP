"""Bảng giá chung (TUẤN duyệt mẫu 14/11/2026): /bang-gia 6 tab, sửa dịch vụ/gói, model máy, xuất cho khách, lịch sử, Excel.

Xem: kinh doanh, điều phối, lễ tân, kế toán, kho, thợ. Sửa: chỉ giám đốc. Giá vốn, % lãi: giám đốc + kế toán.
"""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import price_book as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import RepairGroup, RepairModel, User
from . import checked_form, paging, render, web_user

router = APIRouter(include_in_schema=False)


def _tab(tab: str) -> str:
    return tab if tab in svc.TABS else 'muc'


def _group_id(session, nhom) -> int:
    gs = svc.groups(session)
    ids = [g.id for g in gs]
    try:
        gid = int(nhom)
    except (TypeError, ValueError):
        gid = 0
    return gid if gid in ids else (ids[0] if ids else 0)


def _page(request, session, user, tab='muc', q='', nhom='', loc='', trang='', so='', error=None, saved='', status=200, tra=None,
          form=None):
    svc.require_view(user)
    tab = _tab(tab)
    q = q[:200]
    ctx = dict(tab=tab, tabs=svc.TABS, q=q, nhom=nhom, loc=loc, can_edit=svc.can_edit(user), can_cost=svc.can_cost(user),
               levels=svc.LEVELS, level_note=svc.LEVEL_NOTE, error=error.message if error else None, error_code=error.code if error else '', saved=saved,
               status=status, form=form or {})
    counts = svc.product_rows(session, 'muc')['counts']
    counts.update({'dich-vu': len(svc.services(session, 'PHI', active_only=True)), 'goi': len(svc.services(session, 'GOI', active_only=True)),
                   'hien-tuong': len(svc.symptoms(session))})
    ctx['counts'] = counts
    query = dict(tab=tab, q=q, nhom=nhom, loc=loc)
    link = paging.linker('/bang-gia', query)
    ctx['link'] = link
    if tab in svc.PRODUCT_TABS:
        data = svc.product_rows(session, tab, q, nhom, loc, with_cost=ctx['can_cost'])
        page, shown = paging.slice_rows(data['rows'], trang, so, query)
        ctx.update(rows=shown, page=page, groups=data['groups'], chips=data['chips'])
    elif tab == 'dich-vu':
        rows = [s for s in svc.services(session, 'PHI') if all(w in s.search_text for w in svc.fold(q).split())]
        if not ctx['can_edit']:
            rows = [s for s in rows if s.active]
        ctx.update(rows=rows, with_vat=svc.with_vat)
    elif tab == 'goi':
        gid = _group_id(session, nhom)
        ctx.update(rows=svc.package_rows(session, gid, q) if gid else [], machine_groups=svc.groups(session), gid=gid,
                   with_vat=svc.with_vat, model_count=len(svc.models(session)), packages=svc.services(session, 'GOI', active_only=True),
                   model_names=[m.name for m in svc.models(session) if m.active], tra=tra)
        if not ctx['can_edit']:
            ctx['rows'] = [r for r in ctx['rows'] if r['service'].active and not r['empty']]
    else:
        names = {s.id: s.name for s in svc.services(session, 'GOI')}
        gnames = {g.id: g.name for g in svc.groups(session, active_only=False)}
        ctx.update(rows=svc.symptoms(session, q), service_names=names, group_names=gnames,
                   packages=svc.services(session, 'GOI', active_only=True), machine_groups=svc.groups(session))
    return render(request, 'bang_gia.jinja', **ctx)


@router.get('/bang-gia')
def listing(request: Request, tab: str = 'muc', q: str = '', nhom: str = '', loc: str = '', trang: str = '', so: str = '',
            da_luu: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _page(request, session, user, tab, q, nhom, loc, trang, so, saved=da_luu)


@router.get('/bang-gia/tra-gia')
def lookup(request: Request, dv: str = '', model: str = '', cap: str = '1', ch: str = '', nhom: str = '',
           user: User = Depends(web_user), session: Session = Depends(get_session)):
    svc.require_view(user)
    tra = dict(dv=dv, model=model[:160], cap=cap, ch=ch == '1')
    if dv:
        try:
            tra['result'] = svc.lookup(session, dv, model, cap, genuine=ch == '1')
        except BusinessError as exc:
            tra['result'] = dict(ok=False, reason=exc.message)
    m = svc.find_model(session, model)
    return _page(request, session, user, 'goi', nhom=str(m.group_id) if m else nhom, tra=tra)


# ---------- dịch vụ ----------

def _service_page(request, session, user, service=None, kind='GOI', form=None, error=None, status=200, saved=''):
    svc.require_view(user)
    s = service
    kind = s.kind if s else kind
    table = svc.price_table(session, s.id) if s else {'group': {}, 'model': {}}
    models = {m.id: m for m in svc.models(session)}
    overrides = sorted(((models[mid], lv) for mid, lv in table['model'].items() if mid in models), key=lambda x: x[0].name.lower())
    opts = svc.options(session, s.id) if s else []
    known = svc.level_warranties(session, s.id) if s else {}
    level_warranty = {lv: max(v) for lv, v in known.items()}
    mixed = '; '.join(f'{svc.LEVELS.get(lv, lv)}: ' + '–'.join(str(x) for x in sorted(v)) + ' tháng' for lv, v in sorted(known.items()) if len(v) > 1)
    has_genuine = any(r.price_genuine for key in ('group', 'model') for lvls in table[key].values() for r in lvls.values())
    return render(request, 'bang_gia_dich_vu.jinja', s=s, kind=kind, form=form, machine_groups=svc.groups(session, active_only=False),
                  level_warranty=level_warranty, warranty_mixed=mixed, has_genuine=has_genuine,
                  table=table, overrides=overrides, options=opts, levels=svc.LEVELS, level_note=svc.LEVEL_NOTE, can_edit=svc.can_edit(user),
                  model_names=[m.name for m in models.values() if m.active], with_vat=svc.with_vat,
                  sample_name=svc.customer_name(s, 'Canon LBP 2900') if s else '', saved=saved,
                  error=error.message if error else None, error_code=error.code if error else '', status=status)


@router.get('/bang-gia/dich-vu/moi')
def new_service(request: Request, kind: str = 'GOI', user: User = Depends(web_user), session: Session = Depends(get_session)):
    svc.require_edit(user)
    return _service_page(request, session, user, kind='PHI' if kind.upper() == 'PHI' else 'GOI')


@router.get('/bang-gia/dich-vu/{service_id}')
def show_service(request: Request, service_id: int, da_luu: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _service_page(request, session, user, svc.load_service(session, service_id), saved=da_luu)


@router.post('/bang-gia/dich-vu/luu')
def save_service(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    try:
        s = svc.save_service(session, user, data)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        sid = str(data.get('id') or '')
        service = svc.load_service(session, sid) if sid.isdigit() else None
        return _service_page(request, session, user, service, kind=str(data.get('kind', 'GOI')).upper(), form=data, error=exc, status=exc.status)
    return RedirectResponse(f'/bang-gia/dich-vu/{s.id}?da_luu=1', status_code=303)


@router.post('/bang-gia/dich-vu/{service_id}/xoa')
def delete_service(request: Request, service_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    try:
        kind = svc.delete_service(session, user, service_id)
    except BusinessError as exc:
        session.rollback()
        if exc.status in (403, 404):
            raise
        return _service_page(request, session, user, svc.load_service(session, service_id), error=exc, status=exc.status)
    nhom = str(form.get('nhom', '') or '')
    back = f'&nhom={int(nhom)}' if kind == 'GOI' and nhom.isdigit() else ''
    return RedirectResponse(f'/bang-gia?tab={"goi" if kind == "GOI" else "dich-vu"}{back}&da_luu=xoa', status_code=303)


# ---------- gói theo từng nhóm máy (TUẤN 06/12/2026) ----------

def _group_package_page(request, session, user, group_id, service=None, form=None, error=None, status=200, open_delete=False):
    svc.require_edit(user)
    g = svc.load_group(session, group_id)
    s = service
    table = svc.price_table(session, s.id) if s else {'group': {}, 'model': {}}
    names = {x.id: x.name for x in svc.groups(session, active_only=False)}
    in_groups = svc.package_groups(session, s.id) if s else set()
    pickable = []
    if not s:
        for p in svc.services(session, 'GOI', active_only=True):
            where = svc.package_groups(session, p.id)
            if g.id not in where:
                pickable.append(dict(id=p.id, name=p.name, where=', '.join(names[i] for i in sorted(where) if i in names)))
    known = svc.level_warranties(session, s.id) if s else {}
    return render(request, 'bang_gia_goi_nhom.jinja', g=g, s=s, in_group=g.id in in_groups, cur=table['group'].get(g.id, {}),
                  other_groups=[names[i] for i in sorted(in_groups - {g.id}) if i in names], pickable=pickable,
                  default_bh={lv: max(v) for lv, v in known.items()}, levels=svc.LEVELS, level_note=svc.LEVEL_NOTE, with_vat=svc.with_vat, form=form, open_delete=open_delete,
                  error=error.message if error else None, error_code=error.code if error else '', status=status)


@router.get('/bang-gia/nhom/{group_id}/goi/moi')
def new_group_package(request: Request, group_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _group_package_page(request, session, user, group_id)


@router.get('/bang-gia/nhom/{group_id}/goi/{service_id}')
def edit_group_package(request: Request, group_id: int, service_id: int, xoa: str = '', user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    return _group_package_page(request, session, user, group_id, svc.load_service(session, service_id), open_delete=xoa == '1')


@router.post('/bang-gia/nhom/{group_id}/goi/luu')
def save_group_package(request: Request, group_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    adding = 'nguon' in data
    if adding:
        if data.get('nguon') == 'moi':
            data['id'] = ''
        else:
            data['name'] = ''
            if not str(data.get('id') or '').isdigit():
                return _group_package_page(request, session, user, group_id, form=data, status=400,
                                           error=BusinessError('PICK_SERVICE', 'Chọn một gói có sẵn, hoặc chọn Gói mới.'))
            data['version'] = svc.load_service(session, data['id']).version
    try:
        s = svc.save_group_package(session, user, group_id, data)
    except BusinessError as exc:
        session.rollback()
        if exc.status in (403, 404):
            raise
        sid = str(data.get('id') or '')
        service = svc.load_service(session, sid) if sid.isdigit() and not adding else None
        return _group_package_page(request, session, user, group_id, service, form=data, error=exc, status=exc.status)
    return RedirectResponse(f'/bang-gia?tab=goi&nhom={int(group_id)}&da_luu=1#goi-{s.id}', status_code=303)


@router.post('/bang-gia/nhom/{group_id}/goi/{service_id}/xoa')
def remove_group_package(request: Request, group_id: int, service_id: int, form=Depends(checked_form),
                         session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    try:
        svc.remove_group_package(session, user, group_id, service_id)
    except BusinessError as exc:
        session.rollback()
        if exc.status in (403, 404):
            raise
        return _group_package_page(request, session, user, group_id, svc.load_service(session, service_id), error=exc, status=exc.status,
                                   open_delete=True)
    return RedirectResponse(f'/bang-gia?tab=goi&nhom={int(group_id)}&da_luu=xoa', status_code=303)


@router.post('/bang-gia/dich-vu/{service_id}/gia-model')
def save_model_price(request: Request, service_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    try:
        if data.get('xoa_model'):
            svc.delete_model_price(session, user, service_id, data['xoa_model'])
        else:
            svc.save_model_price(session, user, service_id, str(data.get('model', '')), data)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _service_page(request, session, user, svc.load_service(session, service_id), form=data, error=exc, status=exc.status)
    return RedirectResponse(f'/bang-gia/dich-vu/{service_id}?da_luu=model#gia-model', status_code=303)


# ---------- giá theo model (TUẤN duyệt mẫu 16/11/2026) ----------

def _sheet_page(request, session, user, model='', q='', loc='', trang='', so='', saved='', form=None, error=None, status=200):
    svc.require_view(user)
    m = svc.find_model(session, model)
    loc = loc if loc in svc.SHEET_FILTERS else ''
    q = q[:200]
    query = dict(model=m.name if m else '', q=q, loc=loc)
    link = paging.linker('/bang-gia/gia-model', query)
    ctx = dict(m=m, model=model[:160], q=q, loc=loc, filters=svc.SHEET_FILTERS, link=link, can_edit=svc.can_edit(user),
               levels=svc.LEVELS, level_note=svc.LEVEL_NOTE, with_vat=svc.with_vat, form=form, saved=saved, query=query,
               error=error.message if error else None, error_code=error.code if error else '', status=status,
               all_models=[(x.name, x.search_text, x.group_id) for x in svc.models(session) if x.active],
               group_names={g.id: g.name for g in svc.groups(session, active_only=False)})
    if m:
        sheet = svc.model_sheet(session, m)
        needle = svc.fold(q).split()
        rows = [r for r in sheet['packages'] + sheet['services']
                if (not loc or r['status'] == loc) and all(w in r['service'].search_text for w in needle)]
        page, shown = paging.slice_rows(rows, trang, so, query)
        ctx.update(counts=sheet['counts'], page=page, packages=[r for r in shown if r['service'].kind == 'GOI'],
                   services=[r for r in shown if r['service'].kind == 'PHI'],
                   has_genuine=any(x.price_genuine for r in rows for x in r['own'].values()))
    return render(request, 'bang_gia_theo_model.jinja', **ctx)


@router.get('/bang-gia/gia-model')
def model_sheet(request: Request, model: str = '', q: str = '', loc: str = '', trang: str = '', so: str = '', da_luu: str = '',
                user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _sheet_page(request, session, user, model, q, loc, trang, so, saved=da_luu)


@router.post('/bang-gia/gia-model/luu')
def save_model_sheet(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    back = dict(q=str(data.get('q', ''))[:200], loc=str(data.get('loc', '')), trang=str(data.get('trang', '')))
    try:
        m = svc.load_model(session, data.get('model_id'))
        reset = str(data.get('ve_nhom', ''))
        if reset.isdigit():  # nút "Về giá nhóm" của một dòng: xóa trắng ô giá dòng đó rồi lưu cùng các ô khác
            for lv in svc.LEVELS:
                for key in (f's{reset}_p{lv}', f's{reset}_ch{lv}'):
                    if key in data:
                        data[key] = ''
        changed = svc.save_model_sheet(session, user, m.id, data)
    except BusinessError as exc:
        session.rollback()
        if exc.status in (403, 404):
            raise
        m = svc.load_model(session, data.get('model_id'))
        return _sheet_page(request, session, user, m.name, back['q'], back['loc'], back['trang'], form=data, error=exc, status=exc.status)
    query = {k: v for k, v in dict(model=m.name, **back, da_luu=str(changed)).items() if v}
    return RedirectResponse('/bang-gia/gia-model?' + urlencode(query), status_code=303)


# ---------- model máy ----------

def _models_page(request, session, user, q='', nhom='', form=None, error=None, status=200, saved=''):
    svc.require_view(user)
    gid = int(nhom) if str(nhom).isdigit() else None
    rows = svc.models(session, q[:200], gid)
    gnames = {g.id: g.name for g in svc.groups(session, active_only=False)}
    counts = {}
    for m in svc.models(session):
        counts[m.group_id] = counts.get(m.group_id, 0) + 1
    return render(request, 'bang_gia_model.jinja', rows=rows, q=q, nhom=nhom, machine_groups=svc.groups(session), group_names=gnames,
                  all_groups=svc.groups(session, active_only=False), group_counts=counts,
                  suggestions=svc.known_model_names(session) if svc.can_edit(user) else [], can_edit=svc.can_edit(user), form=form or {},
                  saved=saved, error=error.message if error else None, error_code=error.code if error else '', status=status)


@router.get('/bang-gia/model-may')
def models_page(request: Request, q: str = '', nhom: str = '', da_luu: str = '', ten: str = '', user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _models_page(request, session, user, q, nhom, saved=da_luu, form={'name': ten[:160]} if ten else None)


@router.post('/bang-gia/nhom-may/luu')
def save_group(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    gid = str(data.get('id', ''))
    try:
        svc.save_group(session, user, data.get('name', ''), int(gid) if gid.isdigit() else None,
                       active=str(data.get('active', '1')) == '1')
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _models_page(request, session, user, form={f'g_{k}': v for k, v in data.items()}, error=exc, status=exc.status)
    return RedirectResponse('/bang-gia/model-may?da_luu=nhom#nhom-may', status_code=303)


@router.post('/bang-gia/model-may/luu')
def save_model(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    mid = str(data.get('id', ''))
    try:
        svc.save_model(session, user, str(data.get('name', '')), data.get('group_id'), str(data.get('note', '')),
                       int(mid) if mid.isdigit() else None, active=str(data.get('active', '1')) == '1')
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _models_page(request, session, user, form=data, error=exc, status=exc.status)
    return RedirectResponse('/bang-gia/model-may?da_luu=1', status_code=303)


# ---------- hiện tượng ----------

@router.post('/bang-gia/hien-tuong/luu')
def save_symptom(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    data = {k: form.get(k) for k in form.keys()}
    try:
        svc.save_symptom(session, user, data)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _page(request, session, user, 'hien-tuong', error=exc, status=exc.status, form=data)
    return RedirectResponse('/bang-gia?tab=hien-tuong&da_luu=1', status_code=303)


# ---------- xuất cho khách, lịch sử, Excel ----------

@router.get('/bang-gia/in')
def print_page(request: Request, tab: str = 'muc', nhom: str = '', q: str = '', vat: str = '1', user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    """Bảng giá gửi khách: chỉ tên, đơn vị, giá, bảo hành. Không có mã kho, tồn, giá vốn (máy chủ không gửi)."""
    svc.require_view(user)
    tab = _tab(tab)
    show_vat = vat != '0'
    title, rows, cols = svc.TABS[tab], [], 3
    if tab in svc.PRODUCT_TABS:
        for r in svc.product_rows(session, tab, q, nhom)['rows']:
            rows.append(dict(name=r['name'], unit=r['unit'], warranty=r['warranty'], prices=[r['vat'] if show_vat else r['price']]))
    elif tab == 'dich-vu':
        for s in svc.services(session, 'PHI', active_only=True):
            rows.append(dict(name=svc.customer_name(s), unit=s.unit, warranty=s.warranty_months, note=s.description,
                             prices=[svc.with_vat(s.price) if show_vat else s.price]))
    elif tab == 'goi':
        gid = _group_id(session, nhom)
        g = session.get(RepairGroup, gid) if gid else None
        title = f'Bảng giá sửa chữa máy {g.name[0].lower() + g.name[1:]}' if g else title
        for r in (svc.package_rows(session, gid) if gid else []):
            if r['empty'] or not r['service'].active:
                continue
            prices = [(svc.with_vat(lv.price) if show_vat else lv.price) if lv else None for lv in (r['levels'].get(i) for i in svc.LEVELS)]
            months = [str(r['levels'][i].warranty_months) if i in r['levels'] else '—' for i in svc.LEVELS]
            rows.append(dict(name=svc.customer_name(r['service']), note=r['service'].description, prices=prices,
                             warranty_text=' · '.join(months)))
        cols = 4
    else:
        raise BusinessError('BAD_TAB', 'Tab Hiện tượng không xuất cho khách.', status=404)
    return render(request, 'bang_gia_in.jinja', title=title, rows=rows, tab=tab, show_vat=show_vat, cols=cols, today=_today(), nhom=nhom)


def _today():
    from .lists import _today as today
    return today()


@router.get('/bang-gia/lich-su')
def history(request: Request, trang: str = '', so: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    svc.require_view(user)
    page = paging.build(trang, so, 0, {})
    rows, total = svc.history(session, page['offset'], page['size'])
    page = paging.build(trang, so, total, {})
    rows, _ = svc.history(session, page['offset'], page['size'])
    return render(request, 'bang_gia_lich_su.jinja', rows=rows, page=page)


@router.get('/bang-gia/excel')
def export(request: Request, tab: str = 'muc', user: User = Depends(web_user), session: Session = Depends(get_session)):
    svc.require_edit(user)
    tab = _tab(tab)
    # TUẤN 15/11: Office 2010 mở CSV UTF-8 dấu phẩy bị dồn một cột / lỗi dấu (máy đặt dấu phân cách ";").
    # Xuất "Unicode Text": UTF-16 có BOM, cách bằng tab; Excel 2010 trở lên mở đúng cột, đúng tiếng Việt, mọi cài đặt vùng.
    body = svc.export_csv(session, tab, delimiter='\t').lstrip('\ufeff')
    return Response(body.encode('utf-16'), media_type='text/csv; charset=utf-16',
                    headers={'Content-Disposition': f'attachment; filename="bang-gia-{tab}.csv"', 'Cache-Control': 'private, no-store'})


@router.post('/bang-gia/nhap-excel')
async def import_preview(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    user = request.state.user
    svc.require_edit(user)
    tab = _tab(str(form.get('tab', '')))
    upload = form.get('file')
    content = form.get('content')
    try:
        if isinstance(upload, UploadFile) and upload.filename:
            raw = await upload.read(2_000_001)
        elif content:
            raw = str(content).encode('utf-8')
        else:
            raise BusinessError('FILE_REQUIRED', 'Chọn file CSV đã sửa.')
        if form.get('ap_dung') == '1':
            n = svc.apply_import(session, user, tab, raw)
            return RedirectResponse('/bang-gia?' + urlencode(dict(tab=tab, da_luu=f'excel-{n}')), status_code=303)
        plan = svc.plan_import(session, tab, raw)
    except BusinessError as exc:
        session.rollback()
        if exc.status == 403:
            raise
        return _page(request, session, user, tab, error=exc, status=exc.status)
    return render(request, 'bang_gia_nhap.jinja', tab=tab, tabs=svc.TABS, plan=plan, content=svc.decode_text(raw))


# Điều kiện bảo hành in trên báo giá sửa chữa (TUẤN duyệt mẫu Hc9Cnfxxq5MJh2fFps8xfN 20/11/2026): 5 dòng chuẩn, sửa được.
@router.get('/bang-gia/dieu-kien-bao-hanh')
def terms_page(request: Request, da_luu: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import repair_quotes as rqs
    svc.require_edit(user)
    return render(request, 'bang_gia_dieu_kien.jinja', lines=rqs.terms(session), saved=bool(da_luu), error=None,
                  defaults=rqs.DEFAULT_TERMS)


@router.post('/bang-gia/dieu-kien-bao-hanh')
def terms_save(request: Request, form=Depends(checked_form), user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import repair_quotes as rqs
    text = str(form.get('text', '') or '')
    try:
        rqs.save_terms(session, user, text)
    except BusinessError as exc:
        session.rollback()
        return render(request, 'bang_gia_dieu_kien.jinja', lines=text.splitlines(), saved=False, error=exc.message,
                      defaults=rqs.DEFAULT_TERMS, status=exc.status)
    return RedirectResponse('/bang-gia/dieu-kien-bao-hanh?da_luu=1', status_code=303)
