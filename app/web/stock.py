"""Màn hình kho: gọi nghiệp vụ hiện có; tồn và thẻ kho chỉ đọc."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from urllib.parse import quote, urlencode
import re

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from . import checked_form, paging, render, web_user
from .. import kho_phu_trach, part_requests, products, stock_docs, stock_posting, stock_min_levels, technician_stock, stock_reservations, stock_sources
from ..customers import like_pattern
from ..db import get_session
from ..errors import BusinessError
from ..inventory_catalogs import check_writer
from ..config import get_settings
from ..models import Customer, Product, PurchaseReceipt, PurchaseOrder, StockBalance, StockDoc, StockLedger, StockMinLevel, Supplier, TechnicianReturn, TechnicianReturnLine, User, Warehouse
from ..money_words import money_words
from ..schemas import StockDocCancel, StockDocIn, StockDocPatch, StockMinLevelIn
from ..security import can_see_cost, has_role
from ..text import fold
from .. import search as tim

router = APIRouter(include_in_schema=False)
VN = ZoneInfo('Asia/Ho_Chi_Minh')
KINDS = {"PN": "Nhập", "PX": "Xuất", "CK": "Chuyển", "KK": "Kiểm kê"}
STATES = {"NHAP": "Nháp", "DA_GHI": "Đã ghi", "DA_HUY": "Đã hủy"}


def _error(exc):
    if isinstance(exc, ValidationError):
        field = str(exc.errors()[0]['loc'][-1])
        labels = {'qty': 'Số lượng', 'unit_cost': 'Đơn giá', 'product_code': 'Mã hàng',
                  'doc_date': 'Ngày phiếu', 'lines': 'Dòng hàng', 'reason': 'Lý do', 'version': 'Phiên bản', 'min_qty': 'Mức tồn tối thiểu'}
        return labels.get(field, 'Dữ liệu') + ' chưa hợp lệ, hãy kiểm tra lại.'
    if exc.code == 'NEGATIVE_STOCK':
        d = exc.details
        return f"Không đủ tồn cho {d['product']}: tồn hiện có {Decimal(d['available']):.3f}, số cần {Decimal(d['requested']):.3f}."
    if exc.code == 'BAD_PRODUCT':
        return exc.message + ' ' + ', '.join(exc.details.get('invalid_codes', []))
    return exc.message


def _version(form):
    value = str(form.get('version', ''))
    if not value.isdigit() or int(value) < 1:
        raise BusinessError('BAD_VERSION', 'Thiếu phiên bản phiếu, hãy tải lại trang.')
    return int(value)


def _blank(kind='PN'):
    return dict(id=None, number='', kind=kind if kind in KINDS else 'PN', warehouse_code='',
                to_warehouse_code=None, supplier_code=None, customer_code=None,
                doc_date=date.today().isoformat(), reason='', note='', status='NHAP', version=0,
                lines=[dict(product_code='', qty='1', unit_cost='', serial='', note='')])


def _from_form(form):
    codes, qtys = form.getlist('product_code'), form.getlist('qty')
    lines = []
    # Giữ cả dòng rỗng để người dùng thấy lỗi, không tự bỏ hàng đã nhập.
    for i in range(max(len(codes), len(qtys))):
        row = {'product_code': codes[i] if i < len(codes) else '', 'qty': qtys[i] if i < len(qtys) else ''}
        for field, key in [('unit_cost', 'unit_cost'), ('serial', 'serial'), ('note', 'line_note')]:
            values = form.getlist(key)
            row[field] = values[i] if i < len(values) else ''
        lines.append(row)
    return dict(kind=str(form.get('kind', 'PN')), warehouse_code=str(form.get('warehouse_code', '')),
                to_warehouse_code=form.get('to_warehouse_code') or None,
                supplier_code=form.get('supplier_code') or None, customer_code=form.get('customer_code') or None,
                doc_date=str(form.get('doc_date', '')), reason=str(form.get('reason', '')),
                note=str(form.get('note', '')), lines=lines)


def _body(data):
    lines = []
    for i, row in enumerate(data['lines'], 1):
        cost = str(row['unit_cost']).strip()
        if cost and not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)', cost):
            raise BusinessError('BAD_UNIT_COST', f'Đơn giá dòng {i} phải là số nguyên đồng không âm.', {'line_no': i})
        lines.append({**row, 'qty': str(row['qty']).replace(',', '.'),
                      'unit_cost': int(cost.replace('.', '')) if cost else None,
                      'serial': row['serial'] or None})
    return StockDocIn(**{**data, 'lines': lines})


def _avail(session, codes):
    """Có thể dùng của từng mã ở mọi kho (để cột Tồn đổi theo kho đang chọn, không phải tải lại)."""
    from .quotes import _quantity
    codes = sorted({c for c in codes if c})
    if not codes:
        return {}
    values = stock_reservations.quantities(session, [(w, c) for w in session.scalars(select(Warehouse.code)) for c in codes])
    out = {}
    for (warehouse, code), v in values.items():
        out.setdefault(code, {})[warehouse] = _quantity(v['available'])
    return out


def _where(exc, data):
    """Lỗi thuộc ô nào: (ô đầu phiếu, {chỉ số dòng: lời nhắn})."""
    fields, lines = {}, {}
    rows = data.get('lines', [])
    if isinstance(exc, ValidationError):
        for e in exc.errors():
            loc = e['loc']
            if loc and loc[0] == 'lines' and len(loc) > 1 and isinstance(loc[1], int): lines.setdefault(loc[1], _error(exc))
            elif loc: fields.setdefault(str(loc[0]), _error(exc))
        return fields, lines
    field = {'BAD_SUPPLIER': 'supplier_code', 'BAD_CUSTOMER': 'customer_code', 'BAD_TRANSFER': 'to_warehouse_code',
             'BAD_WAREHOUSE': 'warehouse_code', 'REASON_REQUIRED': 'reason'}.get(exc.code)
    if field: fields[field] = _error(exc)
    if 'line_no' in exc.details: lines[exc.details['line_no'] - 1] = _error(exc)
    for i, row in enumerate(rows):
        if row.get('product_code') and (row['product_code'] in exc.details.get('invalid_codes', []) or
                                        (exc.code == 'NEGATIVE_STOCK' and row['product_code'] == exc.details.get('product'))):
            lines[i] = _error(exc)
    return fields, lines


def _form(request, session, doc, error=None, status=200, action_reason='', saved=False, error_code='', where=({}, {}), sent=False):
    # Chỉ các bảng danh mục được đọc để gợi ý; không sửa tồn hoặc sổ ở tầng web.
    warehouses = list(session.scalars(select(Warehouse).order_by(Warehouse.code)))
    selected_dest = session.get(Warehouse,doc.get('to_warehouse_code')) if doc.get('to_warehouse_code') else None
    return render(request, 'phieu_form.jinja', d=doc, kinds=KINDS, states=STATES, tech_destination=selected_dest.name if selected_dest and selected_dest.kind == 'THO' else '',
                  warehouses=warehouses, error=error, error_code=error_code, status=status,
                  source=stock_sources.describe(session, stock_docs.load(session, doc['id'])) if doc.get('id') else None,
                  stock_values=stock_reservations.quantities(session,[(doc['warehouse_code'],r['product_code']) for r in doc['lines'] if r['product_code'] and doc['warehouse_code']]),
                  action_reason=action_reason, saved=saved, sent=sent, mine=kho_phu_trach.allowed(request.state.user) if has_role(request.state.user, 'warehouse') else None, is_director=has_role(request.state.user, 'director'), can_cost=can_see_cost(request.state.user),
                  product_names={code: name for code, name in session.execute(
                      select(Product.code, Product.name).where(Product.code.in_([r['product_code'] for r in doc['lines']]))
                  )},
                  can_write=has_role(request.state.user, 'warehouse'), avail=_avail(session, [r['product_code'] for r in doc['lines']]),
                  supplier=session.get(Supplier, doc['supplier_code']) if doc.get('supplier_code') else None,
                  customer=session.get(Customer, doc['customer_code']) if doc.get('customer_code') else None,
                  units={code: unit for code, unit in session.execute(select(Product.code, Product.unit).where(Product.code.in_([r['product_code'] for r in doc['lines']])))},
                  field_errors=where[0], line_errors=where[1])


@router.get('/phieu-kho')
def listing(request: Request, loai: str = '', kho: str = '', trang_thai: str = '', tu: str = '', den: str = '', q: str = '',
            trang: str = '', so: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    from . import paging
    loai, trang_thai, q = (loai if loai in KINDS else ''), (trang_thai if trang_thai in STATES else ''), q[:200]
    error = None
    found = []
    try:
        start, end = date.fromisoformat(tu) if tu else None, date.fromisoformat(den) if den else None
        found = stock_docs.search(session, loai or None, kho or None, None, start, end)
    except ValueError:
        error = 'Ngày lọc chưa hợp lệ.'
    if q.strip():
        # Số phiếu hoặc mã/tên hàng trên dòng (không dấu).
        key = fold(q)
        hit = {code for code, text in session.execute(select(Product.code, Product.search_text).where(
            Product.code.in_({l.product_code for d in found for l in d.lines}))) if key in (text or '')}
        found = [d for d in found if key in fold(d.number) or any(l.product_code in hit or key in fold(l.product_code) for l in d.lines)]
    counts = {code: sum(1 for d in found if d.status == code) for code in STATES}
    rows = [d for d in found if not trang_thai or d.status == trang_thai]
    query = dict(q=q, loai=loai, kho=kho, trang_thai=trang_thai, tu=tu, den=den)
    page, shown = paging.slice_rows(rows, trang, so, query)
    link = paging.linker('/phieu-kho', query)
    can_value = can_see_cost(user)
    values = _doc_values(session, rows) if can_value else {}
    codes = {l.product_code for d in shown for l in d.lines}
    month = datetime.now(VN).date().replace(day=1)
    month_docs = list(session.execute(select(StockDoc.kind, func.count()).where(StockDoc.status == 'DA_GHI', StockDoc.doc_date >= month).group_by(StockDoc.kind)).all())
    by_kind = dict(month_docs)
    drafts = session.scalar(select(func.count()).where(StockDoc.status == 'NHAP')) or 0
    month_iso = month.isoformat()
    tiles = [
        dict(label='Phiếu nháp', n=drafts, sub='Chưa ghi sổ' if drafts else 'Không có phiếu treo', href='/phieu-kho?trang_thai=NHAP', on=trang_thai == 'NHAP' and not loai, tone='cho' if drafts else ''),
        dict(label='Nhập tháng này', n=by_kind.get('PN', 0), sub='Phiếu nhập đã ghi', href=f'/phieu-kho?loai=PN&trang_thai=DA_GHI&tu={month_iso}', on=loai == 'PN' and tu == month_iso, tone='xong'),
        dict(label='Xuất tháng này', n=by_kind.get('PX', 0), sub='Giao đơn, cấp thợ, xuất khác', href=f'/phieu-kho?loai=PX&trang_thai=DA_GHI&tu={month_iso}', on=loai == 'PX' and tu == month_iso),
        dict(label='Chuyển · kiểm kê tháng này', n=by_kind.get('CK', 0) + by_kind.get('KK', 0), sub='Phiếu CK và KK đã ghi', href=f'/phieu-kho?trang_thai=DA_GHI&tu={month_iso}&loai=CK', on=loai in ('CK', 'KK') and tu == month_iso),
    ]
    tabs = [dict(label='Tất cả', n=len(found), href=link(trang_thai=''), on=not trang_thai)] + [
        dict(label=label, n=counts[code], href=link(trang_thai=code), on=trang_thai == code) for code, label in STATES.items()]
    chips = [dict(label=label, href=link(**{key: ''})) for key, label in (('kho', 'Kho ' + kho), ('loai', KINDS.get(loai, ''))) if query.get(key)]
    if tu or den:
        chips.append(dict(label='Ngày phiếu', href=link(tu='', den='')))
    posted = [d for d in rows if d.status == 'DA_GHI']
    return render(request, 'phieu_ds.jinja', rows=shown, page=page, tiles=tiles, tabs=tabs, chips=chips, link=link, kinds=KINDS, states=STATES,
                  warehouses=list(session.scalars(select(Warehouse).order_by(Warehouse.kind, Warehouse.code))),
                  loai=loai, kho=kho, trang_thai=trang_thai, tu=tu, den=den, q=q, error=error, values=values, can_value=can_value,
                  sources={d.id: stock_sources.describe(session, d) for d in shown},
                  in_sum=sum(values.get(d.id, 0) for d in posted if d.kind == 'PN'), out_sum=sum(values.get(d.id, 0) for d in posted if d.kind == 'PX'),
                  product_names=dict(session.execute(select(Product.code, Product.name).where(Product.code.in_(codes))).all()) if codes else {},
                  can_write=has_role(user, 'warehouse'))


def _doc_values(session, docs):
    """Giá trị phiếu theo giá vốn: phiếu đã ghi lấy từ sổ kho (chiều ra với PX/CK, chiều vào với PN), nháp lấy SL × đơn giá nếu có."""
    posted = [d.id for d in docs if d.status == 'DA_GHI' and d.kind != 'KK']
    out_kinds = {d.id: d.kind in ('PX', 'CK') for d in docs}
    values = {}
    if posted:
        for doc_id, qty_in, qty_out, amount in session.execute(select(StockLedger.doc_id, StockLedger.qty_in, StockLedger.qty_out, StockLedger.amount)
                .where(StockLedger.doc_id.in_(posted), StockLedger.is_reversal.is_(False))):
            if (qty_out > 0) if out_kinds[doc_id] else (qty_in > 0):
                values[doc_id] = values.get(doc_id, 0) + abs(int(amount))
    for d in docs:
        if d.status == 'NHAP' and all(l.unit_cost is not None for l in d.lines) and d.lines:
            values[d.id] = int(sum(l.qty * l.unit_cost for l in d.lines))
    return values


@router.get('/phieu-kho/tim-hang')
def product_picker(request: Request, q: str = '', warehouse: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    rows=products.search(session,q[:200],limit=20)
    return render(request, 'phieu_chon_hang.jinja', rows=rows,warehouse=warehouse,availability=stock_reservations.picker(session,rows,warehouse),avail=_avail(session,[p.code for p in rows]))


@router.get('/phieu-kho/san-pham')
def browse_products(request: Request, q: str = '', warehouse: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Ô "+ Tìm hàng để thêm" của phiếu kho: tên, đơn vị, có thể dùng ở từng kho."""
    rows=products.search(session,q[:200],limit=20)
    return render(request, 'phieu_san_pham.jinja', rows=rows, warehouse=warehouse, avail=_avail(session,[p.code for p in rows]))


@router.get('/phieu-kho/tim-ncc')
def pick_supplier(request: Request, q: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import inventory_catalogs
    rows=[s for s in inventory_catalogs.search(session,Supplier,q[:200]) if s.active][:20]
    return render(request, 'phieu_chon_doi_tac.jinja', rows=[dict(code=s.code,name=s.name,info=', '.join(s.phones)) for s in rows])


@router.get('/phieu-kho/tim-khach')
def pick_customer(request: Request, q: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import customers
    rows=customers.search(session,q[:200])[:20]
    return render(request, 'phieu_chon_doi_tac.jinja', rows=[dict(code=c.code,name=c.name,info=', '.join(p.phone for p in c.phones)) for c in rows])


@router.get('/phieu-kho/tim-kho-tho')
def pick_tech_warehouse(request: Request,q: str='',user: User=Depends(web_user),session: Session=Depends(get_session)):
    rows = [dict(code=w.code,name=w.name,holder=u.full_name) for w,u in session.execute(select(Warehouse,User).join(User,User.id==Warehouse.holder_id).where(
        Warehouse.kind=='THO',Warehouse.active.is_(True)).order_by(User.full_name,Warehouse.code))
        if tim.text_matches(q[:200],w.code+' '+w.name+' '+u.full_name+' '+u.username)][:20]
    return render(request,'phieu_chon_kho_tho.jinja',rows=rows)


HIST_DAYS,HIST_RECENT,HIST_PAGE=7,5,20
RETURN_STATUSES={'CHO_NHAN':'Chờ nhận','DA_NHAN':'Đã nhận','DA_HUY':'Đã hủy'}


def _recent(rows,open_status):
    # Màn chính chỉ giữ việc đang chờ + vài phiếu xong gần đây; phần còn lại ở trang lịch sử.
    since=datetime.now(timezone.utc)-timedelta(days=HIST_DAYS)
    done=[r for r in rows if r.status!=open_status and r.created_at>=since][:HIST_RECENT]
    return [r for r in rows if r.status==open_status]+done


@router.get('/hang-toi-giu')
def technician_held(request: Request,tho: int | None=None,user: User=Depends(web_user),session: Session=Depends(get_session)):
    data=technician_stock.held(session,user,tho)
    own='technician' in user.roles and (not tho or tho==user.id)
    tech_id=data['holder'].id if data['holder'] else user.id
    returns=_recent(list(session.scalars(select(TechnicianReturn).where(TechnicianReturn.technician_id==tech_id,or_(
        TechnicianReturn.status=='CHO_NHAN',TechnicianReturn.created_at>=datetime.now(timezone.utc)-timedelta(days=HIST_DAYS))).order_by(TechnicianReturn.id.desc()))),'CHO_NHAN')
    requests=_recent(part_requests.for_requester(session,user,limit=None,since_days=HIST_DAYS),'CHO_CAP') if own else []
    return render(request,'hang_toi_giu.jinja',**data,can_return=own,return_requests=returns,can_manage=has_role(user,'warehouse'),
        return_total=session.scalar(select(func.count()).select_from(TechnicianReturn).where(TechnicianReturn.technician_id==tech_id)),
        request_total=part_requests.count_for_requester(session,user) if own else 0,return_statuses=RETURN_STATUSES,
        stock_requests=requests,part_statuses=part_requests.STATUSES,saved=request.query_params.get('da_luu')=='1',
        search_rows=[fold(f'{r.product_code} {r.name}') for r in data.get('rows',[])])


@router.get('/hang-toi-giu/lich-su')
def technician_history(request: Request,loai: str='yeu-cau',thang: str='',trang: int=1,tho: int | None=None,user: User=Depends(web_user),session: Session=Depends(get_session)):
    data=technician_stock.held(session,user,tho)
    if loai not in ('yeu-cau','tra-kho'):loai='yeu-cau'
    if loai=='yeu-cau' and tho and tho!=user.id:loai='tra-kho'  # yêu cầu mang theo chỉ chính thợ xem
    tech_id=data['holder'].id if data['holder'] else user.id
    month=re.fullmatch(r'(\d{4})-(\d{2})',thang or '')
    if loai=='tra-kho':
        model,stmt=TechnicianReturn,select(TechnicianReturn).where(TechnicianReturn.technician_id==tech_id)
    else:
        from ..models import PartRequest
        model,stmt=PartRequest,select(PartRequest).where(PartRequest.requester_id==user.id,PartRequest.ticket_id.is_(None))
    if month and 1<=int(month.group(2))<=12:
        y,m=int(month.group(1)),int(month.group(2))
        start=datetime(y,m,1,tzinfo=VN);end=datetime(y+(m==12),m%12+1,1,tzinfo=VN)
        stmt=stmt.where(model.created_at>=start,model.created_at<end)
    else:
        thang=''
    total=session.scalar(select(func.count()).select_from(stmt.subquery()))
    pages=max(1,-(-total//HIST_PAGE));trang=min(max(1,trang),pages)
    rows=list(session.scalars(stmt.order_by(model.id.desc()).offset((trang-1)*HIST_PAGE).limit(HIST_PAGE)))
    today=datetime.now(VN).date()
    months=[(today.year-(today.month-i<=0),(today.month-i-1)%12+1) for i in range(6)]
    return render(request,'hang_lich_su.jinja',loai=loai,thang=thang,trang=trang,pages=pages,total=total,rows=rows,
        months=[f'{y}-{m:02d}' for y,m in months],holder=data['holder'],tho=tho,
        own='technician' in user.roles and (not tho or tho==user.id),part_statuses=part_requests.STATUSES,return_statuses=RETURN_STATUSES)


@router.get('/hang-toi-giu/phieu/{doc_id}')
def technician_transfer(request: Request,doc_id: int,tho: int | None=None,user: User=Depends(web_user),session: Session=Depends(get_session)):
    data=technician_stock.held(session,user,tho)
    doc=stock_docs.load(session,doc_id)
    if not data['warehouse'] or doc.kind!='CK' or data['warehouse'].code not in (doc.warehouse_code,doc.to_warehouse_code):
        raise BusinessError('FORBIDDEN','Bạn chỉ được xem phiếu chuyển liên quan kho của mình.',status=403)
    return render(request,'hang_phieu_ck.jinja',d=doc,**data)


@router.get('/phieu-kho/moi')
def new(request: Request, loai: str = 'PN', user: User = Depends(web_user), session: Session = Depends(get_session)):
    data = _blank(loai)
    data['warehouse_code'] = request.query_params.get('kho_nguon','')
    data['lines'] = []  # Đợt 3: bắt đầu bằng ô "+ Tìm hàng để thêm", không có dòng rỗng.
    data['to_warehouse_code'] = request.query_params.get('kho_dich') or None
    if loai == 'CK' and data['warehouse_code']:data['reason'] = 'Trả hàng từ kho thợ'
    return _form(request, session, data)


def _save_form(request, session, form, doc_id=None, posting=False):
    check_writer(request.state.user)
    data = _from_form(form)
    shown = {**(_blank() if doc_id is None else stock_docs.snapshot(stock_docs.load(session, doc_id))), **data,
             'version': form.get('version', '0')}
    try:
        body = _body(data)
        if doc_id is None:
            doc = stock_docs.create(session, request.state.user, body)
        else:
            doc = stock_docs.update(session, request.state.user, doc_id,
                                    StockDocPatch(version=_version(form), **body.model_dump()))
        # Sau khi lưu thành công, lỗi ghi sổ phải quay lại đúng phiếu và phiên bản mới.
        shown.update(id=doc.id, number=doc.number, version=doc.version)
        if posting and doc.kind == 'KK' and not has_role(request.state.user, 'director'):
            # Kiểm kê: kho chỉ lưu nháp để giám đốc duyệt ghi sổ (TUẤN 2026-10-28).
            return RedirectResponse(f'/phieu-kho/{doc.id}?da_gui=1', status_code=303)
        if posting:
            stock_posting.post(session, request.state.user, doc.id, doc.version)
    except (BusinessError, ValidationError) as exc:
        return _form(request, session, shown, error=_error(exc), status=getattr(exc, 'status', 400),
                     error_code=getattr(exc, 'code', 'BAD_FORM'), where=_where(exc, data))
    return RedirectResponse(f'/phieu-kho/{doc.id}?da_luu=1', status_code=303)


@router.post('/phieu-kho/moi')
def create(request: Request, form=Depends(checked_form), session: Session = Depends(get_session)):
    return _save_form(request, session, form, posting=form.get('action') == 'post')


def _read_view(request, session, doc, saved=False, sent=False, error=None, error_code='', status=200, action_reason=''):
    """Màn Xem phiếu (TUẤN duyệt 28/10/2026): phiếu đã ghi / đã hủy / kiểm kê chờ duyệt chỉ để đọc, cùng khung Đơn bán."""
    codes = [l.product_code for l in doc.lines]
    names = dict(session.execute(select(Product.code, Product.name).where(Product.code.in_(codes))).all()) if codes else {}
    units = dict(session.execute(select(Product.code, Product.unit).where(Product.code.in_(codes))).all()) if codes else {}
    book = {}
    if doc.kind == 'KK':
        # Tồn sổ: chưa ghi thì lấy tồn hiện tại; đã ghi (kể cả đã hủy sau khi ghi) = đếm − chênh đã vào sổ.
        moved = dict(session.execute(select(StockLedger.line_no, func.sum(StockLedger.qty_in - StockLedger.qty_out))
                                     .where(StockLedger.doc_id == doc.id, StockLedger.is_reversal.is_(False))
                                     .group_by(StockLedger.line_no)).all())
        if doc.status == 'NHAP':
            book = dict(session.execute(select(StockBalance.product_code, StockBalance.qty)
                                        .where(StockBalance.warehouse_code == doc.warehouse_code, StockBalance.product_code.in_(codes))).all()) if codes else {}
            book = {l.line_no: book.get(l.product_code, Decimal(0)) for l in doc.lines}
        elif doc.posted_at:
            book = {l.line_no: l.qty - (moved.get(l.line_no) or 0) for l in doc.lines}
    rows = []
    for l in doc.lines:
        diff = l.qty - book[l.line_no] if l.line_no in book else None
        rows.append(dict(line=l, name=names.get(l.product_code, ''), unit=units.get(l.product_code, ''),
                         amount=int((l.qty or 0) * (l.unit_cost or 0)), book=book.get(l.line_no), diff=diff))
    people = dict(session.execute(select(User.id, User.full_name).where(User.id.in_({doc.created_by, doc.posted_by or doc.created_by}))).all())
    user = request.state.user
    source = stock_sources.describe(session, doc)
    can_write = has_role(user, 'warehouse')
    is_director = has_role(user, 'director')
    can_void = (can_write and doc.status in ('NHAP', 'DA_GHI') and (not source or source['voidable'])
                and not (doc.kind == 'KK' and doc.status == 'DA_GHI' and not is_director))
    return render(request, 'phieu_xem.jinja', d=doc, kinds=KINDS, states=STATES, rows=rows, status=status,
                  warehouse=session.get(Warehouse, doc.warehouse_code),
                  to_warehouse=session.get(Warehouse, doc.to_warehouse_code) if doc.to_warehouse_code else None,
                  supplier=session.get(Supplier, doc.supplier_code) if doc.supplier_code else None,
                  customer=session.get(Customer, doc.customer_code) if doc.customer_code else None,
                  source=source, maker=people.get(doc.created_by, ''), poster=people.get(doc.posted_by, ''),
                  total_qty=sum((l.qty or 0) for l in doc.lines), total_amount=sum(r['amount'] for r in rows),
                  diff_up=sum(1 for r in rows if r['diff'] and r['diff'] > 0), diff_down=sum(1 for r in rows if r['diff'] and r['diff'] < 0),
                  show_cost=doc.kind == 'PN' or (doc.kind == 'KK' and can_see_cost(user)), can_write=can_write, is_director=is_director, can_void=can_void,
                  saved=saved, sent=sent, error=error, error_code=error_code, action_reason=action_reason)


def _editable(request, doc, sua):
    # Nháp do kho sửa tiếp trên màn lập phiếu; kiểm kê đã gửi duyệt mở màn xem, muốn sửa số đếm thì bấm "Sửa phiếu".
    return has_role(request.state.user, 'warehouse') and doc.status == 'NHAP' and (doc.kind != 'KK' or sua)


@router.get('/phieu-kho/{doc_id}')
def view(request: Request, doc_id: int, da_luu: int = 0, da_gui: int = 0, sua: int = 0, user: User = Depends(web_user), session: Session = Depends(get_session)):
    doc = stock_docs.load(session, doc_id)
    if not _editable(request, doc, sua):
        return _read_view(request, session, doc, saved=bool(da_luu), sent=bool(da_gui))
    return _form(request, session, stock_docs.snapshot(doc), saved=bool(da_luu), sent=bool(da_gui))


@router.get('/phieu-kho/{doc_id}/in')
def print_doc(request: Request, doc_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Form in phiếu kho (khuôn A4 chung). Chỉ đọc; PX/CK không in giá vốn, PN in giá nhập chưa VAT."""
    doc = stock_docs.load(session, doc_id)
    codes = [l.product_code for l in doc.lines]
    rows = session.execute(select(Product.code, Product.name, Product.unit).where(Product.code.in_(codes))).all() if codes else []
    amounts = {l.line_no: int((l.qty or 0) * (l.unit_cost or 0)) for l in doc.lines}
    people = dict(session.execute(select(User.id, User.full_name).where(User.id.in_({doc.created_by, doc.posted_by or doc.created_by}))).all())
    to_warehouse = session.get(Warehouse, doc.to_warehouse_code) if doc.to_warehouse_code else None
    holder = session.get(User, to_warehouse.holder_id).full_name if to_warehouse and to_warehouse.holder_id else ''
    receipt = session.scalar(select(PurchaseReceipt).where(PurchaseReceipt.stock_doc_id == doc.id, PurchaseReceipt.status == 'DA_GHI')) if doc.kind == 'PN' else None
    subtotal = receipt.amount if receipt else sum(amounts.values())
    return render(request, 'phieu_kho_in.jinja', d=doc, kinds=KINDS, states=STATES, company=get_settings(), back=f'/phieu-kho/{doc.id}', can_cost=can_see_cost(user),
                  warehouse=session.get(Warehouse, doc.warehouse_code), to_warehouse=to_warehouse, holder=holder,
                  supplier=session.get(Supplier, doc.supplier_code) if doc.supplier_code else None,
                  customer=session.get(Customer, doc.customer_code) if doc.customer_code else None,
                  source=stock_sources.describe(session, doc), maker=people.get(doc.created_by, ''), poster=people.get(doc.posted_by, ''),
                  product_names={code: name for code, name, _ in rows}, units={code: unit for code, _, unit in rows},
                  amounts=amounts, subtotal=subtotal, total_qty=sum((l.qty or 0) for l in doc.lines),
                  receipt=receipt, receipt_order=session.get(PurchaseOrder, receipt.order_id).number if receipt else '',
                  words=money_words(int(receipt.total if receipt else subtotal)),
                  watermark={'NHAP': 'BẢN NHÁP', 'DA_HUY': 'ĐÃ HỦY'}.get(doc.status, ''))


@router.post('/phieu-kho/{doc_id}')
def update(request: Request, doc_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    return _save_form(request, session, form, doc_id)


@router.post('/phieu-kho/{doc_id}/post')
def post(request: Request, doc_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    if form.get('approve') == '1':
        # Giám đốc duyệt kiểm kê từ màn xem: ghi sổ đúng các dòng đã lưu, không gửi lại dòng hàng.
        try:
            stock_posting.post(session, request.state.user, doc_id, _version(form))
        except (BusinessError, ValidationError) as exc:
            return _read_view(request, session, stock_docs.load(session, doc_id), error=_error(exc),
                              error_code=getattr(exc, 'code', ''), status=getattr(exc, 'status', 400))
        return RedirectResponse(f'/phieu-kho/{doc_id}?da_luu=1', status_code=303)
    return _save_form(request, session, form, doc_id, posting=True)


def _cancel(request, session, form, doc_id, posted):
    check_writer(request.state.user)
    shown = stock_docs.snapshot(stock_docs.load(session, doc_id))
    shown['version'] = form.get('version', '')
    reason = str(form.get('reason', ''))
    try:
        version = _version(form)
        if posted:
            stock_posting.void(session, request.state.user, doc_id, reason, version)
        else:
            stock_docs.cancel(session, request.state.user, doc_id, StockDocCancel(reason=reason, version=version))
    except (BusinessError, ValidationError) as exc:
        doc = stock_docs.load(session, doc_id)
        if not _editable(request, doc, False):
            return _read_view(request, session, doc, error=_error(exc), error_code=getattr(exc, 'code', ''), status=getattr(exc, 'status', 400), action_reason=reason)
        return _form(request, session, shown, error=_error(exc), error_code=getattr(exc, 'code', ''), status=getattr(exc, 'status', 400), action_reason=reason)
    return RedirectResponse(f'/phieu-kho/{doc_id}?da_luu=1', status_code=303)


@router.post('/phieu-kho/{doc_id}/cancel')
def cancel(request: Request, doc_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    return _cancel(request, session, form, doc_id, False)


@router.post('/phieu-kho/{doc_id}/void')
def void(request: Request, doc_id: int, form=Depends(checked_form), session: Session = Depends(get_session)):
    return _cancel(request, session, form, doc_id, True)


TON_SORTS = {'': 'Kho · mã hàng', 'it': 'Có thể dùng ít → nhiều', 'gia-tri': 'Giá trị tồn cao → thấp'}
TON_STATES = {'con': 'Còn hàng', 'het': 'Hết hàng', 'tat-ca': 'Cả hàng hết'}


def _has_stock(row):
    # TUẤN 11/11: mặc định chỉ hiện dòng có số lượng (tồn khác 0 hoặc đang giữ cho đơn), ẩn hàng hết.
    return row['qty'] != 0 or row.get('reserved', 0) > 0


def _stock_rows(session, user, kho='', q='', nhom='', xep='', tt='', canh_bao=False):
    """Dòng tồn theo bộ lọc của trang Tồn kho (kho, nhóm, tìm, tình trạng, sắp xếp), không phân trang.
    Dùng chung cho trang, bản in và file Excel để ba nơi luôn ra cùng một danh sách."""
    from . import nav
    # Khuôn 3: chỉ người được xem Sắp hết mới thấy mức tối thiểu và ô Sắp hết.
    can_alert = nav.allowed(user, '/ton-kho', {'canh-bao': '1'})
    # TUẤN 12/12/2026: giá vốn TB và giá trị tồn chỉ kế toán, giám đốc thấy (trang, bản in, Excel).
    can_cost = can_see_cost(user)
    if not can_cost and xep == 'gia-tri':
        xep = ''
    xep, tt = (xep if xep in TON_SORTS else ''), ('' if canh_bao or tt not in TON_STATES else tt)
    normal = select(StockBalance.warehouse_code, StockBalance.product_code, StockBalance.qty,
                  StockBalance.value, StockBalance.avg_cost, Product.name, Product.unit, Product.group_name,
                  Warehouse.kind.label('warehouse_kind'), func.coalesce(StockMinLevel.min_qty, 0).label('min_qty')).join(
        Warehouse,Warehouse.code==StockBalance.warehouse_code).join(
        Product, Product.code == StockBalance.product_code).outerjoin(StockMinLevel, (StockMinLevel.warehouse_code == StockBalance.warehouse_code)
        & (StockMinLevel.product_code == StockBalance.product_code)).order_by(StockBalance.warehouse_code, StockBalance.product_code)
    stmt, warehouse_column = (stock_min_levels.low_stock_query(), StockMinLevel.warehouse_code) if canh_bao else (normal, StockBalance.warehouse_code)
    def narrow(stmt, column):
        if kho:
            stmt = stmt.where(column == kho)
        if nhom:
            stmt = stmt.where(Product.group_name == nhom)
        if fold(q):
            stmt = stmt.where(or_(and_(*tim.like_all(Product.search_text, q)), Product.code.ilike(like_pattern(q))))
        return stmt
    def with_holds(found):
        values = stock_reservations.quantities(session, [(r['warehouse_code'], r['product_code']) for r in found])
        return [{**r, **values.get((r['warehouse_code'], r['product_code']), dict(reserved=0, available=r['qty']))} for r in found]
    rows = with_holds(list(session.execute(narrow(stmt, warehouse_column)).mappings()))
    for r in rows:
        low = can_alert and r.get('warehouse_kind', 'KHO') == 'KHO' and r['min_qty'] > 0 and r['qty'] <= r['min_qty']
        r['state'] = 'het' if r['qty'] <= 0 else 'sap' if low else 'con'
    # Ô đếm luôn tính trên tồn thường (cùng kho/nhóm/tìm), để bấm qua lại giữa các ô không đổi số.
    base = with_holds(list(session.execute(narrow(normal, StockBalance.warehouse_code)).mappings())) if canh_bao else rows
    counts = dict(all=len(base), co=sum(_has_stock(r) for r in base), con=sum(r['qty'] > 0 for r in base),
                  het=sum(r['qty'] <= 0 for r in base))
    if can_alert:
        counts['sap'] = len(rows) if canh_bao else int(session.scalar(select(func.count()).select_from(
            narrow(stock_min_levels.low_stock_query(), StockMinLevel.warehouse_code).order_by(None).subquery())))
    can_purchase = False
    if canh_bao:
        # Đợt 4: Đang về (đã đặt NCC chưa nhận), Nên đặt = tối thiểu − tồn − đang về, NCC lần trước. Chỉ đọc.
        from math import ceil
        from .purchases import incoming, last_suppliers
        coming = incoming(session, [(r['warehouse_code'], r['product_code']) for r in rows])
        suppliers = last_suppliers(session, [r['product_code'] for r in rows])
        for r in rows:
            r['incoming'] = coming.get((r['warehouse_code'], r['product_code']), 0)
            r['need'] = max(ceil(r['min_qty'] - r['qty'] - r['incoming']), 0)
            r['supplier'] = suppliers.get(r['product_code'])
        can_purchase = nav.allowed(user, '/don-mua/moi') and has_role(user, 'warehouse')
    if tt in ('con', 'het'):
        rows = [r for r in rows if (r['qty'] > 0) == (tt == 'con')]
    elif not tt and not canh_bao:
        rows = [r for r in rows if _has_stock(r)]
    if xep == 'it':
        rows.sort(key=lambda r: r['available'])
    elif xep == 'gia-tri':
        rows.sort(key=lambda r: -r['value'])
    if not can_cost:
        for r in rows:
            r['avg_cost'], r['value'] = None, 0
    return dict(rows=rows, counts=counts, can_alert=can_alert, can_purchase=can_purchase, xep=xep, tt=tt, can_cost=can_cost)


@router.get('/ton-kho')
def balances(request: Request, kho: str = '', q: str = '', phan: int = 0, nhom: str = '', xep: str = '', tt: str = '', so: str = '',
             canh_bao: bool = Query(default=False, alias='canh-bao'),
             user: User = Depends(web_user), session: Session = Depends(get_session)):
    found = _stock_rows(session, user, kho, q, nhom, xep, tt, canh_bao)
    rows, counts, can_alert, can_purchase, xep, tt, can_cost = (found[k] for k in ('rows', 'counts', 'can_alert', 'can_purchase', 'xep', 'tt', 'can_cost'))
    damage_sources=session.execute(select(TechnicianReturn,TechnicianReturnLine,User.full_name,StockDoc.to_warehouse_code).join(
        TechnicianReturnLine,TechnicianReturnLine.return_id==TechnicianReturn.id).join(User,User.id==TechnicianReturn.technician_id).join(
        StockDoc,StockDoc.id==TechnicianReturn.defect_stock_doc_id).where(TechnicianReturn.status=='DA_NHAN',StockDoc.status=='DA_GHI',
        TechnicianReturnLine.received_condition=='HU_HONG',TechnicianReturnLine.received_qty>0)).all()
    damage_sources=[r for r in damage_sources if (not kho or r.to_warehouse_code==kho) and (not fold(q) or any(
        b['product_code']==r.TechnicianReturnLine.product_code and b['warehouse_code']==r.to_warehouse_code for b in rows))]
    current = {'kho': kho, 'q': q, 'nhom': nhom, 'xep': xep, 'tt': tt, 'canh-bao': '1' if canh_bao else ''}
    def link(**changes):
        merged = {**current, **{k.replace('_', '-'): v for k, v in changes.items()}}
        return '/ton-kho?' + urlencode({k: v for k, v in merged.items() if v})
    groups = [g for g in session.scalars(select(Product.group_name).where(Product.group_name != '').distinct().order_by(Product.group_name))]
    sections = _ton_sections(request, rows, current, so, canh_bao)
    return render(request, 'ton_dong.jinja' if phan else 'ton_ds.jinja', sections=sections, so=so if paging.size_of(so) != paging.DEFAULT_SIZE else '', can_pending_transfer=has_role(user,'warehouse'),damage_sources=damage_sources,rows=rows, q=q, kho=kho, canh_bao=canh_bao,
                  warehouses=list(session.scalars(select(Warehouse).where(Warehouse.kind=='KHO') if canh_bao else select(Warehouse).order_by(Warehouse.code))),**({'total_value': sum(row['value'] for row in rows)} if can_cost else {}),
                  nhom=nhom, xep=xep, tt=tt, sorts=TON_SORTS if can_cost else {k: v for k, v in TON_SORTS.items() if k != 'gia-tri'}, can_cost=can_cost, groups=groups, counts=counts, can_alert=can_alert, link=link, can_purchase=can_purchase,
                  out_qs=urlencode({k: v for k, v in current.items() if v}))


def _out_filter(session, kho, q, nhom, xep, tt, canh_bao):
    """Mô tả bộ lọc đang chọn cho đầu bản in / file Excel, ví dụ: Kho K58 · Nhóm Mực in · Tìm "canon"."""
    parts = []
    if kho:
        w = session.get(Warehouse, kho)
        parts.append(f'Kho {kho}' + (f' · {w.name}' if w and w.name and w.name != kho else ''))
    else:
        parts.append('Tất cả kho')
    if nhom:
        parts.append(f'Nhóm {nhom}')
    if q.strip():
        parts.append(f'Tìm “{q.strip()}”')
    parts.append('Hàng sắp hết' if canh_bao else {'con': 'Còn hàng', 'het': 'Hết hàng', 'tat-ca': 'Cả hàng hết'}.get(tt, 'Đang có hàng'))
    if xep:
        parts.append('Sắp xếp: ' + TON_SORTS[xep])
    return ' · '.join(parts)


def _out_groups(rows, canh_bao):
    """Nhóm dòng theo khu như trên trang (Kho công ty / Thợ đang giữ / Kho Chờ Xử lý), kèm tổng từng khu."""
    if canh_bao:
        return [dict(label='Kho công ty', rows=rows, value=0, qty=sum(r['qty'] for r in rows))] if rows else []
    out = []
    for kind, label, _ in TON_SECTIONS:
        items = [r for r in rows if r.get('warehouse_kind', 'KHO') == kind]
        if items:
            out.append(dict(label=label, rows=items, value=sum(r['value'] for r in items), qty=sum(r['qty'] for r in items)))
    return out


@router.get('/ton-kho/in')
def balances_print(request: Request, kho: str = '', q: str = '', nhom: str = '', xep: str = '', tt: str = '',
                   canh_bao: bool = Query(default=False, alias='canh-bao'),
                   user: User = Depends(web_user), session: Session = Depends(get_session)):
    """In danh sách tồn kho (TUẤN 12/12): khuôn A4 chung, đúng bộ lọc đang chọn, mọi dòng, không phân trang."""
    found = _stock_rows(session, user, kho, q, nhom, xep, tt, canh_bao)
    rows = found['rows']
    from .lists import _today
    current = {'kho': kho, 'q': q, 'nhom': nhom, 'xep': found['xep'], 'tt': found['tt'], 'canh-bao': '1' if canh_bao else ''}
    return render(request, 'ton_kho_in.jinja', groups=_out_groups(rows, canh_bao), rows=rows, canh_bao=canh_bao, can_alert=found['can_alert'], can_cost=found['can_cost'],
                  filter_text=_out_filter(session, kho, q, nhom, found['xep'], found['tt'], canh_bao), company=get_settings(),
                  back='/ton-kho' + ('?' + urlencode({k: v for k, v in current.items() if v}) if any(current.values()) else ''),
                  today=_today(), maker=user.full_name, total_value=sum(r['value'] for r in rows), total_qty=sum(r['qty'] for r in rows))


def _num(value):
    """Số cho ô Excel: số nguyên in không phần lẻ; số lẻ dùng dấu phẩy như Excel tiếng Việt."""
    if value is None:
        return ''
    d = Decimal(value)
    if d == d.to_integral_value():
        return str(int(d))
    return format(d.normalize(), 'f')


@router.get('/ton-kho/excel')
def balances_excel(request: Request, kho: str = '', q: str = '', nhom: str = '', xep: str = '', tt: str = '',
                   canh_bao: bool = Query(default=False, alias='canh-bao'),
                   user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Xuất Excel danh sách tồn kho theo đúng bộ lọc. Cùng định dạng với Excel bảng giá (PR #372):
    "Unicode Text" UTF-16 có BOM, cách bằng tab, để Office 2010 mở đúng cột và tiếng Việt."""
    import csv
    import io
    from fastapi.responses import Response
    from .lists import _today
    found = _stock_rows(session, user, kho, q, nhom, xep, tt, canh_bao)
    rows, can_alert = found['rows'], found['can_alert']
    buf = io.StringIO()
    w = csv.writer(buf, delimiter='\t', lineterminator='\r\n')
    w.writerow(['DANH SÁCH TỒN KHO ngày ' + _today().strftime('%d/%m/%Y')])
    w.writerow([_out_filter(session, kho, q, nhom, found['xep'], found['tt'], canh_bao)])
    w.writerow([])
    head = ['Khu', 'Mã hàng', 'Tên hàng', 'Nhóm hàng', 'ĐVT', 'Kho', 'Tồn', 'Đang giữ', 'Có thể dùng']
    if can_alert:
        head.append('Tối thiểu')
    can_cost = found['can_cost']
    head += ['Số thiếu', 'Đang về', 'Nên đặt'] if canh_bao else (['Giá vốn TB', 'Giá trị'] if can_cost else [])
    head.append('Tình trạng')
    w.writerow(head)
    labels = {kind: label for kind, label, _ in TON_SECTIONS}
    for r in rows:
        line = [labels.get(r.get('warehouse_kind', 'KHO'), ''), r['product_code'], r['name'], r.get('group_name') or '', r['unit'] or '',
                r['warehouse_code'], _num(r['qty']), _num(r['reserved']), _num(r['available'])]
        if can_alert:
            line.append(_num(r['min_qty']) if r['min_qty'] else '')
        if canh_bao:
            line += [_num(r.get('shortage')), _num(r['incoming']), _num(r['need'])]
        elif can_cost:
            line += [_num(r['avg_cost']), _num(r['value'])]
        line.append({'het': 'Hết hàng', 'sap': 'Sắp hết'}.get(r['state'], 'Còn hàng'))
        w.writerow(line)
    if not canh_bao and can_cost:
        w.writerow([])
        w.writerow(['Tổng cộng', f'{len(rows)} dòng'] + [''] * (len(head) - 4) + [_num(sum(r['value'] for r in rows)), ''])
    name = f'ton-kho-{kho.lower() + "-" if kho else ""}{_today().strftime("%Y-%m-%d")}.csv'
    body = buf.getvalue()
    return Response(body.encode('utf-16'), media_type='text/csv; charset=utf-16',
                    headers={'Content-Disposition': f'attachment; filename="{quote(name)}"', 'Cache-Control': 'private, no-store'})


TON_SECTIONS = (('KHO', 'Kho công ty', 'trang'), ('THO', 'Thợ đang giữ', 'trang-tho'), ('LOI', 'Kho Chờ Xử lý', 'trang-loi'))


def _ton_sections(request, rows, current, so, canh_bao):
    """Mỗi khu (Kho công ty / Thợ đang giữ / Chờ Xử lý) phân trang riêng 25 dòng; khu ngoài Kho công ty
    mặc định thu gọn, mở khi đang xem trang của khu đó hoặc bộ lọc không còn dòng Kho công ty.
    Số dòng và giá trị từng khu tính trên mọi dòng đã lọc. Hàng sắp hết giữ một bảng đủ dòng để chọn lập đơn mua."""
    if canh_bao:
        return [dict(kind='KHO', label='Kho công ty', rows=rows, all=len(rows), value=0, page=None, open=True, fold=False)] if rows else []
    params = request.query_params
    query = {**current, 'so': so, **{key: params.get(key) for _, _, key in TON_SECTIONS}}
    grouped = {kind: [r for r in rows if r.get('warehouse_kind', 'KHO') == kind] for kind, _, _ in TON_SECTIONS}
    sections = []
    for kind, label, key in TON_SECTIONS:
        items = grouped[kind]
        if not items:
            continue
        page = paging.build(params.get(key), so, len(items), query, key)
        shown = items[page['offset']:page['offset'] + page['size']]
        folded = kind != 'KHO'
        sections.append(dict(kind=kind, label=label, rows=shown, all=len(items), value=sum(r['value'] for r in items), page=page,
                             fold=folded, open=not folded or bool(params.get(key)) or not grouped['KHO']))
    return sections


CARD_KINDS = {'PN': 'Nhập', 'PX': 'Xuất', 'CK': 'Chuyển kho', 'KK': 'Kiểm kê'}
CARD_PERIODS = {'': 'Mọi kỳ', 'thang': 'Tháng này', 'thang-truoc': 'Tháng trước'}


def _card_period(ky):
    """Kỳ của thẻ kho theo giờ Việt Nam: (từ, đến) hoặc (None, None) khi xem tất cả."""
    today = datetime.now(VN).date()
    start = today.replace(day=1)
    if ky == 'thang-truoc':
        end, start = start, (start - timedelta(days=1)).replace(day=1)
    elif ky == 'thang':
        end = (start + timedelta(days=32)).replace(day=1)
    else:
        return None, None
    return datetime(start.year, start.month, start.day, tzinfo=VN), datetime(end.year, end.month, end.day, tzinfo=VN)


def _card_desc(session, doc, kho, names):
    # Diễn giải một dòng thẻ kho: nghiệp vụ nguồn, khách/NCC, kho đi/đến, lý do.
    parts = []
    source = stock_sources.describe(session, doc)
    if source:
        parts.append(source['label'][:1].upper() + source['label'][1:])
    if doc.customer_code:
        parts.append(names['c'].get(doc.customer_code) or doc.customer_code)
    if doc.supplier_code:
        parts.append(names['s'].get(doc.supplier_code) or doc.supplier_code)
    if doc.kind == 'CK':
        parts.append(f'{doc.warehouse_code} → {doc.to_warehouse_code}' if doc.warehouse_code == kho else f'Từ {doc.warehouse_code}')
    if not source and (doc.reason or doc.note):
        parts.append(doc.reason or doc.note)
    return ' · '.join(p for p in parts if p)


def _card(request, session, kho, ma, min_qty=None, version=None, error=None, status=200, saved=False,
          loai='', ky='', trang=None, so=None):
    # Thẻ kho (TUẤN duyệt mẫu TheKhoMoi 07/11/2026): một bảng sổ, mới nhất ở trên, lọc Nhập/Xuất và kỳ, 25 dòng/trang.
    product = products.load(session, ma)
    warehouse = session.get(Warehouse, kho)
    if warehouse is None:
        raise BusinessError('NOT_FOUND', 'Không tìm thấy kho.', status=404)
    loai = loai if loai in ('nhap', 'xuat') else ''
    ky = ky if ky in CARD_PERIODS else ''
    base = [StockLedger.warehouse_code == kho, StockLedger.product_code == product.code]
    start, end = _card_period(ky)
    where = list(base)
    if start:
        where += [StockLedger.at >= start, StockLedger.at < end]
    opening = None
    if start:
        before = session.execute(select(StockLedger.balance_qty, StockLedger.balance_value)
                                 .where(*base, StockLedger.at < start).order_by(StockLedger.id.desc()).limit(1)).first()
        opening = dict(qty=before[0] if before else Decimal(0), value=before[1] if before else 0, day=start.date())
    sums = session.execute(select(func.coalesce(func.sum(StockLedger.qty_in), 0), func.coalesce(func.sum(StockLedger.qty_out), 0),
                                  func.count(StockLedger.id)).where(*where)).one()
    if loai == 'nhap':
        where.append(StockLedger.qty_in > 0)
    elif loai == 'xuat':
        where.append(StockLedger.qty_out > 0)
    total = session.scalar(select(func.count(StockLedger.id)).where(*where)) or 0
    query = dict(loai=loai, ky=ky)
    page = paging.build(trang, so, total, query)
    found = list(session.execute(select(StockLedger, StockDoc).join(StockDoc, StockDoc.id == StockLedger.doc_id)
                                 .where(*where).order_by(StockLedger.id.desc()).offset(page['offset']).limit(page['size'])))
    docs = {d.id: d for _, d in found}
    names = dict(c=dict(session.execute(select(Customer.code, Customer.name).where(Customer.code.in_({d.customer_code for d in docs.values() if d.customer_code}))).all()),
                 s=dict(session.execute(select(Supplier.code, Supplier.name).where(Supplier.code.in_({d.supplier_code for d in docs.values() if d.supplier_code}))).all()))
    descs = {i: _card_desc(session, d, kho, names) for i, d in docs.items()}
    rows = [dict(r=r, number=d.number, kind=CARD_KINDS.get(d.kind, d.kind), desc=descs[d.id]) for r, d in found]
    level = session.get(StockMinLevel, (kho, product.code))
    user = request.state.user
    link = paging.linker(f'/the-kho/{quote(kho, safe="")}/{quote(product.code, safe="")}', query)
    return render(request, 'the_kho.jinja', rows=rows, page=page, product=product, warehouse=warehouse,
                  loai=loai, ky=ky, periods=CARD_PERIODS, link=link, opening=opening,
                  sum_in=sums[0], sum_out=sums[1], all_count=sums[2],
                  stock=stock_reservations.quantities(session,[(kho,ma)]).get((kho,ma),dict(qty=0,reserved=0,available=0)),
                  balance=session.get(StockBalance, (kho, product.code)),
                  reservations=stock_reservations.held_orders(session,kho,ma),
                  level=level,
                  min_qty=min_qty if min_qty is not None else str(level.min_qty if level else 0),
                  level_version=version if version is not None else (level.version if level else 0),
                  can_value=can_see_cost(user), can_open_docs=has_role(user, 'warehouse'),
                  can_write=has_role(user, 'warehouse') and warehouse.kind=='KHO', error=error, status=status, saved=saved)


@router.get('/the-kho/{kho}/{ma}')
def ledger(request: Request, kho: str, ma: str, da_luu: int = 0, loai: str = '', ky: str = '', trang: str = '', so: str = '',
           user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _card(request, session, kho, ma, saved=bool(da_luu), loai=loai, ky=ky, trang=trang, so=so)


@router.post('/the-kho/{kho}/{ma}')
def set_minimum(request: Request, kho: str, ma: str, form=Depends(checked_form), session: Session = Depends(get_session)):
    check_writer(request.state.user)
    raw_qty, version = str(form.get('min_qty', '')), form.get('version', '')
    try:
        body = StockMinLevelIn(min_qty=raw_qty.replace(',', '.'), version=version)
        stock_min_levels.set_level(session, request.state.user, kho, ma, body)
    except (BusinessError, ValidationError) as exc:
        return _card(request, session, kho, ma, min_qty=raw_qty, version=version,
                     error=_error(exc), status=getattr(exc, 'status', 400))
    return RedirectResponse(f'/the-kho/{quote(kho, safe="")}/{quote(ma, safe="")}?da_luu=1', status_code=303)
