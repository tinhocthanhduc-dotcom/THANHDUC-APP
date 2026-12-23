"""Màn công việc và hoàn thành gộp cho kỹ thuật viên."""
import re
from collections import defaultdict
from decimal import Decimal
from datetime import datetime, time
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import attachments, attendance, equipment as equipment_svc, my_work, service_appointments, service_tickets, technician_stock, work_watch
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import Customer, CustomerSite, Employee, Equipment, Product, SalesOrder, ServiceTicket, User
from . import checked_form, next_steps, render, watch_response, web_user

router = APIRouter()

# Báo cáo sửa chữa gọn: thợ chọn kết quả, lỗi gặp và việc đã làm bằng nút; server ghép thành chữ cho phiếu.
REPAIR_RESULTS={'XONG':'Đã sửa xong','MOT_PHAN':'Xong một phần'}
FAULT_CHIPS=('Kẹt giấy','Lỗi nguồn','Hết mực','Mòn trục ép','Hỏng drum','Lỗi kết nối','Bản in mờ, sọc','Lỗi do khách dùng','Lỗi linh kiện đã thay')
WORK_CHIPS=('Vệ sinh máy','Thay drum','Thay trục ép','Nạp mực','Thay gạt mực','Cài lại driver','Chỉnh cài đặt','Thay lại linh kiện')
# Phương án A TUẤN chọn 27/10/2026: mỗi loại dịch vụ 2 nhóm ngắn Lỗi gặp / Đã làm (việc khác ghi vào Ghi thêm). Mang về xưởng dùng chung bộ sửa thường.
REPAIR_CHIPS=dict(fault=('Kẹt giấy','Mòn trục ép','Hỏng drum','Lỗi nguồn','Bản in mờ, sọc'),work=('Thay trục ép','Vệ sinh máy','Thay drum','Nạp mực','Cài lại driver'))
REPORT_CHIPS={'SUA_TAI_CHO':REPAIR_CHIPS,'MANG_VE':REPAIR_CHIPS,
    'BAO_HANH':dict(fault=('Kẹt giấy','Lỗi linh kiện đã thay','Lỗi do khách dùng'),work=('Thay lại linh kiện','Vệ sinh máy','Chỉnh cài đặt'))}
INK_GROUPS=('Hộp mực','Mực nạp / Mực nước')  # Mực định kỳ: tách "Mực giao" khỏi "Vật tư dùng" theo nhóm hàng.


def report_fields(form):
    """Trả (lỗi gặp, cách xử lý, dữ liệu vẽ lại form). Form cũ gửi thẳng fault_found/fix_done vẫn nhận."""
    result=str(form.get('repair_result','')).strip()
    faults=[v for v in form.getlist('fault') if v in FAULT_CHIPS]
    work=[v for v in form.getlist('work') if v in WORK_CHIPS]
    extra=str(form.get('fix_extra','')).strip()
    shown=dict(repair_result=result,fault=faults,work=work,fix_extra=extra)
    if not result and not faults and not work and not extra:
        return str(form.get('fault_found','')),str(form.get('fix_done','')),shown
    if result not in REPAIR_RESULTS:return ', '.join(faults),'',shown  # lõi báo FIX_REQUIRED, form giữ lựa chọn
    done=', '.join(work+([extra] if extra else []))
    return ', '.join(faults),REPAIR_RESULTS[result]+(': '+done if done else ''),shown


def technician_user(user: User = Depends(web_user)):
    if 'technician' not in user.roles:
        raise BusinessError('FORBIDDEN','Chỉ kỹ thuật viên được vào màn thợ.',status=403)
    return user


def owned(session, user, ticket_id):
    technician_user(user)
    ticket = session.get(ServiceTicket,ticket_id)
    if ticket is None: raise BusinessError('NOT_FOUND','Không tìm thấy phiếu.',status=404)
    if ticket.assignee_id != user.id:
        raise BusinessError('FORBIDDEN','Phiếu không được giao cho bạn.',status=403)
    return ticket


def after_post(request, session, user, ticket_id, fallback):
    # Đợt 3 (TUẤN duyệt mẫu 17/11/2026): Nhận việc ngay trên thẻ màn Hôm nay thì ở lại màn Hôm nay.
    if getattr(request.state,'technician_return',False) and request.query_params.get('ve')=='hom-nay':
        number=session.scalar(select(ServiceTicket.number).where(ServiceTicket.id==ticket_id)) or ''
        return RedirectResponse(f'/tho?nhan={number}#sap-toi',status_code=303)
    if getattr(request.state,'technician_return',False):
        ticket = session.get(ServiceTicket,ticket_id)
        if ticket is None or ticket.assignee_id!=user.id: return RedirectResponse('/tho',status_code=303)
        target = f'/tho/phieu/{ticket.id}?da_luu=1' if ticket.status in service_tickets.OPEN or next_steps.service(session,user,ticket) else '/tho'
        return RedirectResponse(target,status_code=303)
    return RedirectResponse(fallback,status_code=303)


def contact(customer, site=None, address=None, phone=''):
    location = (address if address is not None else (site.address if site else '') or customer.address).strip()
    phones = sorted(customer.phones,key=lambda p:(not p.is_contact,p.phone))
    # phone: SĐT người nhận trên đơn bán (23/12/2026) thắng số của địa điểm/khách.
    number = phone or (site.contact_phone if site else '') or (phones[0].phone if phones else '')
    number = re.sub(r'[^+0-9]','',number)
    return dict(address=location,phone=number,maps='https://www.google.com/maps/search/?'+urlencode({'api':1,'query':location}) if location else '')


def _warranty_info(session,ticket,eq):
    """Khung hạn bảo hành ở phiếu Bảo hành: còn hạn (miễn phí, giữ hạn cũ) hay hết hạn (tính như sửa thường)."""
    from .. import service_warranty
    from ..models import ServiceTicket as _T
    void=service_warranty.void_text(eq)
    if void and ticket.warranty_basis=='HET_HAN':
        return dict(valid=False,end=eq.warranty_until,source='',void=void)
    if ticket.warranty_basis=='PHIEU_TRUOC' and ticket.warranty_of_id:
        parent=session.get(_T,ticket.warranty_of_id)
        return dict(valid=True,end=service_warranty.warranty_end(session,parent) if parent else None,source='Theo phiếu '+parent.number if parent else '')
    if ticket.warranty_basis=='MAY_CON_HAN':
        return dict(valid=True,end=eq.warranty_until if eq else None,source='Bảo hành theo máy')
    end=eq.warranty_until if eq else None
    if ticket.warranty_basis=='HET_HAN' or end:
        return dict(valid=False,end=end,source='')
    return dict(valid=None,end=None,source='')


def detail_context(session, user, ticket, ctx):
    owned(session,user,ticket.id)
    warehouse = technician_stock.own_warehouse(session,user)
    ctx['charge_warehouses'] = [warehouse] if warehouse else []
    ctx['charge_default_warehouse'] = warehouse.code if warehouse else ''
    ctx.update(can_assign=False,can_hide=False,can_relink=False,can_decide=False,can_void=False,can_view_receipt_receivables=False)
    eq = session.get(Equipment,ticket.serial) if ticket.serial else None
    product = session.get(Product,eq.product_code) if eq and eq.product_code else None
    from .. import technician_work
    from ..config import get_settings
    from ..vat import current as vat_now
    from ..models import StockBalance
    shown=ctx.get('completion_form') or {}
    fee=sum(line.amount+line.vat_amount for line in ticket.lines)
    if ctx.get('charge_unsaved'):
        from decimal import InvalidOperation
        from ..service_charges import _round
        try:
            fee=sum(_round(Decimal(str(line['qty']).replace(',','.'))*int(str(line['unit_price']).replace('.','')))+_round(Decimal(_round(Decimal(str(line['qty']).replace(',','.'))*int(str(line['unit_price']).replace('.',''))))*int(line['vat_rate'])/100) for line in ctx['charges']['lines'])
        except (ValueError,InvalidOperation,KeyError):pass
    mode=shown.get('collection_mode','FREE' if ticket.billing=='MIEN_PHI' or (ticket.billing is None and ticket.warranty_basis in ('PHIEU_TRUOC','MAY_CON_HAN')) else '')
    if ctx.get('charge_unsaved') and ctx['charges']['billing']=='MIEN_PHI':mode='FREE'
    amount=shown.get('customer_amount',f'{fee:,}'.replace(',','.') if fee else '')
    reason=shown.get('free_reason',(ctx['charges'].get('free_reason','') if ctx.get('charge_unsaved') else '') or ticket.free_reason or ('Bảo hành '+ticket.warranty_basis if ticket.warranty_basis in ('PHIEU_TRUOC','MAY_CON_HAN') else ''))
    try:actual=sum(technician_work.net_from_gross(technician_work.money(amount)))
    except BusinessError:actual=0
    held=list(session.execute(select(Product,StockBalance.qty).join(StockBalance,StockBalance.product_code==Product.code).where(StockBalance.warehouse_code==warehouse.code if warehouse else False,StockBalance.qty>0,Product.active.is_(True)).order_by(Product.code)))
    selected={line.product_code:str(line.qty) for line in ticket.lines if line.kind=='VAT_TU' and line.stock_doc_id is None and warehouse and line.warehouse_code==warehouse.code}
    if 'materials' in shown:selected={line['product_code']:line['qty'] for line in shown['materials']}
    if 'materials' in ctx.get('workshop_form',{}):
        selected={line['product_code']:line['qty'] for line in ctx['workshop_form']['materials']}
    from . import quantity
    for code,value in selected.items():
        try:selected[code]=quantity(str(value).replace(',','.'))
        except (ValueError,ArithmeticError):pass
    # UX5a: chỉ hiện sẵn mã đã cấp cho phiếu này hoặc đã chọn; mã khác thợ tìm thêm.
    from ..models import PartRequest
    issued=defaultdict(Decimal)
    for code,qty in session.execute(select(PartRequest.product_code,PartRequest.qty).where(PartRequest.ticket_id==ticket.id,PartRequest.status=='DA_CAP',PartRequest.to_warehouse_code==warehouse.code if warehouse else False)):issued[code]+=qty
    def chosen(value):
        try:return Decimal(str(value).replace(',','.') or '0')>0
        except ArithmeticError:return True
    # Mực định kỳ: điều phối cấp sẵn hộp mực cho phiếu, màn thợ điền sẵn số đã cấp (TUẤN 27/10/2026).
    if ticket.kind=='MUC_DINH_KY' and 'materials' not in shown:
        for code,qty in issued.items():selected.setdefault(code,qty)
    materials=[dict(code=p.code,name=p.name,held=qty,qty=selected.get(p.code,'0'),issued=issued.get(p.code,0),extra=not issued.get(p.code) and not chosen(selected.get(p.code,'0')),ink=p.group_name in INK_GROUPS) for p,qty in held]
    materials.sort(key=lambda item:(item['extra'],item['code']))
    ctx.update(tech_money=dict(customer_amount=amount,actual=actual,mode=mode,chosen='collection_mode' in shown or (ticket.kind=='MUC_DINH_KY' and fee>0 and mode==''),contract=ticket.kind=='MUC_DINH_KY' and any(l.description==service_tickets.INK_FEE_DESCRIPTION for l in ticket.lines),reason=reason,partial=shown.get('partial_amount',shown.get('amount','')),method=shown.get('method','TIEN_MAT')),tech_materials=materials,fee_suggestions=list(session.scalars(select(Product).where(Product.active.is_(True),Product.group_name==get_settings().service_fee_group).order_by(Product.code))),tech_vat=vat_now(),transfer_technicians=list(session.scalars(select(User).where(User.active.is_(True),User.roles.contains(['technician']),User.id!=user.id).order_by(User.full_name))),can_tech_transfer=ticket.status in ('DA_GIAO','DA_NHAN','DA_HEN'))
    from .. import service_charges
    return_job=service_charges.return_locked(ticket)
    machine_held=bool(eq and eq.custody_ticket_id==ticket.id and eq.custody_location in ('THO_GIU','KHO_KY_THUAT'))
    workshop_repair=bool(ticket.status=='DANG_LAM' and machine_held and not return_job)
    can_bring=bool(ticket.status=='DANG_LAM' and ticket.kind in (None,'SUA_TAI_CHO','BAO_HANH','MANG_VE') and not return_job and
        (not eq or (eq.custody_location=='TAI_KHACH' and not ctx.get('custody_pending'))))
    billing_ready=(mode=='FREE' and len(reason.strip())>=3) or (mode!='FREE' and actual>0)
    if workshop_repair:billing_ready=billing_ready and mode in ('FULL','FREE')
    # Đơn giao cùng chuyến còn phải thu: để thợ nhập "Khách trả tổng" rồi app tự chia (đơn hàng trước, dư vào phiếu).
    from .. import sales_receipts
    trips=[]
    for order in session.scalars(select(SalesOrder).where(SalesOrder.service_ticket_id==ticket.id,SalesOrder.delivery_assignee_id==user.id,
            SalesOrder.status.in_(('DA_CHOT','GIAO_MOT_PHAN','DA_GIAO'))).order_by(SalesOrder.id)):
        due=sales_receipts.balance(order)['available']
        if due>0:trips.append(dict(id=order.id,number=order.number,due=due,delivered=order.status=='DA_GIAO',href=f'/giao-don/{order.id}?return_to=tho'))
    ctx['trip_orders']=trips
    from ..models import ServiceDraft
    draft=session.get(ServiceDraft,(ticket.id,user.id)) if ticket.status=='DANG_LAM' and not ctx.get('completion_form') else None
    ctx['tech_draft']=draft.data if draft else None
    # Kết quả đã chọn (form vừa gửi) hoặc đã lưu trên phiếu (chữ bắt đầu bằng nhãn kết quả).
    result=shown.get('repair_result') or next((k for k,v in REPAIR_RESULTS.items() if (ticket.fix_done or '').startswith(v)),'')
    shown=dict(shown,repair_result=result)
    ctx['completion_form']=dict(ctx.get('completion_form') or {},repair_result=result)
    report_ok=result in REPAIR_RESULTS
    ink=ticket.kind=='MUC_DINH_KY'
    ctx.update(repair_results=REPAIR_RESULTS,fault_chips=FAULT_CHIPS,work_chips=WORK_CHIPS,report_chips=REPORT_CHIPS.get(ticket.kind,REPAIR_CHIPS),
        report_picked=set(shown.get('fault') or [])|set(shown.get('work') or []),ink_job=ink,warranty_info=_warranty_info(session,ticket,eq) if ticket.kind=='BAO_HANH' else None)
    # Mực định kỳ (mẫu LoaiDvTho): không báo cáo sửa, không bảo hành sau sửa; TUẤN 18/12 bắt buộc ảnh phiếu giao.
    checks = [dict(key='kind',label='Đã chọn loại dịch vụ',ok=ticket.kind is not None)]
    if not ink:checks.append(dict(key='report',label='Đã chọn kết quả sửa',ok=report_ok))
    checks.append(dict(key='photo',label='Có ảnh phiếu giao mực' if ink else 'Có ảnh nghiệm thu',
        ok=attachments.has_visible(session,'service_ticket',ticket.id,'SAU')))
    checks+=[
        dict(key='billing',label='Đã nhập tiền thu khách hoặc chọn Miễn phí' if billing_ready else 'Chưa nhập tiền thu khách hoặc chọn Miễn phí',ok=billing_ready)]
    if not workshop_repair and (ticket.kind=='MANG_VE' or (eq and eq.custody_location!='TAI_KHACH')):
        checks.append(dict(key='machine',label='Máy đã trả khách',ok=not eq or (eq.custody_location=='TAI_KHACH' and not ctx.get('custody_pending'))))
    checks.append(dict(key='warehouses',label='Vật tư đã chọn kho của bạn',ok=all(line.get('stock_doc_id') or (warehouse and line.get('warehouse_code')==warehouse.code) or any(x.kind=='VAT_TU' and x.product_code==line.get('product_code') and x.warehouse_code==line.get('warehouse_code') for x in ticket.lines) for line in ctx['charges']['lines'] if line['kind']=='VAT_TU')))
    target = {'DA_GIAO':'DA_NHAN','DA_NHAN':'DA_HEN','DA_HEN':'DANG_LAM','DANG_LAM':'HOAN_THANH',
              'CHO_LINH_KIEN':'DANG_LAM','TAM_DUNG':'DANG_LAM'}.get(ticket.status)
    if ticket.status=='TAM_DUNG' and ticket.hold_reason=='SUA_XONG_CHO_TRA':target=None
    if ticket.status=='DA_NHAN' and ticket.appointment_at: target='DANG_LAM'
    labels={'DA_GIAO':'Nhận đơn','DA_NHAN':'Hẹn khách','DA_HEN':'Đã đến khách','DANG_LAM':'Hoàn thành','CHO_LINH_KIEN':'Tiếp tục làm','TAM_DUNG':'Tiếp tục làm'}
    if workshop_repair:labels['DANG_LAM']='Bàn giao máy về xưởng'
    if ticket.status=='DA_NHAN' and ticket.appointment_at: labels['DA_NHAN']='Đã đến khách'
    primary = dict(form='service-complete' if ticket.status=='DANG_LAM' else 'service-'+target,label=labels[ticket.status]) if target else (ctx.get('next_step') or {}).get('primary')
    exceptions=[s for s in ctx['transitions'] if s!=target and s in (
        ('DA_HEN','TAM_DUNG','KHONG_LAM_DUOC','DA_HUY') if ticket.status=='DANG_LAM'
        else ('DA_HUY','KHONG_LAM_DUOC') if ticket.status in ('CHO_LINH_KIEN','TAM_DUNG') else ())]
    if ticket.kind=='MUC_DINH_KY':ctx['can_request_parts']=False  # thợ không xin linh kiện, điều phối cấp sẵn mực
    if return_job:
        ctx['can_request_parts']=False
        ctx['can_tech_transfer']=False
        exceptions=[s for s in exceptions if s!='KHONG_LAM_DUOC']
    if return_job and ticket.status in ('DA_HEN','DANG_LAM'):
        returned=bool(eq and eq.custody_location=='TAI_KHACH' and not ctx.get('custody_pending'))
        checks=[dict(key='return-photo',label='Có ảnh trả máy',ok=returned or any(x.tag=='TRA_MAY' for x in ctx.get('files',[])+ctx.get('custody_files',[]))),
            dict(key='holder',label='Đã nhận máy để trả khách',ok=returned or bool(ctx.get('can_custody_return')))]
    if return_job and ticket.status=='DA_HEN':
        # TUẤN 24/10: Đã hẹn trả và Trả máy gộp một màn; vuốt Hoàn thành ghi luôn đã đến khách.
        primary=dict(form='service-complete',label='Hoàn thành');target=None
    # Phiếu Mang về, máy còn ở chỗ khách: bước này là nhận máy về xưởng, chưa báo cáo/thu tiền.
    bring_stage=bool(can_bring and ticket.kind=='MANG_VE')
    if bring_stage:
        checks=[dict(key='machine',label='Chọn máy trước khi mang về',ok=bool(ticket.serial))]
        primary=dict(form='workshop-bring' if ticket.serial else None,label='Mang máy về xưởng')
    # MM1: phiếu tách cùng chuyến (cùng thợ, đang làm, máy còn ở khách) nhận về xưởng chung một lần vuốt.
    trip_machines=[]
    if can_bring and ticket.serial:
        # TUẤN 13/11/2026: mọi máy cùng chỗ (phiếu gốc + phiếu tách) còn ở khách, đang làm, cùng thợ; thợ tick máy nào mang về.
        for child in [x for x in service_tickets.family(session,ticket) if x.id!=ticket.id and x.status=='DANG_LAM'
                and x.assignee_id==ticket.assignee_id and x.kind in (None,'SUA_TAI_CHO','BAO_HANH','MANG_VE')]:
            ceq=session.get(Equipment,child.serial) if child.serial else None
            if ceq is None or ceq.custody_location!='TAI_KHACH':continue
            cp=session.get(Product,ceq.product_code) if ceq.product_code else None
            trip_machines.append(dict(t=child,eq=ceq,name=equipment_svc.display_name(ceq,cp),
                files=attachments.list_for(session,user,'service_ticket',str(child.id))+attachments.list_for(session,user,'equipment_custody',str(child.id))))
    if workshop_repair:
        primary=dict(form='workshop-handover',label='Bàn giao máy về xưởng')
        checks=[]
    if ticket.status=='TAM_DUNG' and ticket.hold_reason=='CHO_SUA_XUONG':primary=None;target=None
    # Phiếu trả máy đã sửa: không có bước nhận máy về; chỉ trả khách ở màn Trả máy sau khi đến khách (TUẤN 27/10/2026, DV-26-00008).
    return_lock=dict(can_custody_receive=False,can_custody_photo_receive=False)
    if ticket.status not in ('DA_HEN','DANG_LAM'):return_lock.update(can_custody_return=False,can_custody_photo_return=False)
    issued_rows=[dict(product=x.product_code,name=x.description or x.product_code,warehouse=x.warehouse_code,qty=x.qty) for x in ticket.lines if x.stock_doc_id is not None]
    stage = {'DA_GIAO':0,'DA_NHAN':1,'DA_HEN':2,'DANG_LAM':2,'CHO_LINH_KIEN':2,'TAM_DUNG':2}.get(ticket.status,3)
    if ticket.appointment_at: stage = 0 if ticket.status=='DA_GIAO' else (1 if ticket.status in service_tickets.OPEN else 2)
    goods=ctx.get('goods') or {}
    from .. import service_workshop
    ws_repair=None
    if ticket.status=='TAM_DUNG' and ticket.hold_reason=='CHO_SUA_XUONG' and service_workshop.can_report(user,ticket):
        from .. import repair_inspection as rinsp
        from ..models import PriceService
        row=rinsp.inspection(session,ticket.id)
        items=[f'{(session.get(PriceService,i.service_id).name if session.get(PriceService,i.service_id) else "Gói sửa")} · Cấp {i.level}'
               +(': '+', '.join(str(o) for o in i.options) if i.options else '') for i in (row.items if row else [])]
        codes=[x for i in (row.items if row else []) for x in (i.parts or [])]
        pnames=dict(session.execute(select(Product.code,Product.name).where(Product.code.in_({x.get('code') for x in codes}))).all()) if codes else {}
        parts=[dict(code=x.get('code'),name=pnames.get(x.get('code'),x.get('code')),qty=x.get('qty')) for x in codes]
        step=service_workshop.tech_state(session,[ticket.id]).get(ticket.id)
        from ..models import Warehouse
        whs=[w for w in session.scalars(select(Warehouse).where(Warehouse.active.is_(True),Warehouse.kind.in_(('KHO','THO'))).order_by(Warehouse.kind,Warehouse.code))
             if w.kind=='KHO' or w.holder_id==user.id]
        own=next((w for w in whs if w.kind=='THO'),None)
        # Mẫu 18/11: vật tư phát sinh chọn từ Hàng tôi giữ + kho công ty (còn hàng), dòng − số + như màn Sửa tại chỗ.
        stock=session.execute(select(Product.code,Product.name,StockBalance.warehouse_code,StockBalance.qty).join(StockBalance,StockBalance.product_code==Product.code)
                              .where(StockBalance.warehouse_code.in_([x.code for x in whs]),StockBalance.qty>0,Product.active.is_(True)).order_by(Product.name)).all() if whs else []
        kinds={x.code:x for x in whs}
        mats=[dict(code=c,name=n,wh=wc,held=q,where='Hàng tôi giữ còn' if kinds[wc].kind=='THO' else f'{kinds[wc].name} còn') for c,n,wc,q in stock]
        mats.sort(key=lambda m:(kinds[m['wh']].kind!='THO',m['name']))
        ws_repair=dict(packs=items,parts=parts,note=row.note if row else '',step=step,promised=ticket.promised_return_on,
                       open=not (step and step.action in ('repair_reported','repair_failed')),materials=mats,
                       sources=[dict(code=x.code,label='Hàng tôi giữ' if x.kind=='THO' else x.name) for x in sorted(whs,key=lambda x:x.kind!='THO') if any(m['wh']==x.code for m in mats)],
                       reasons=service_workshop.FAIL_REASONS,can_extra=ticket.quote_approved_at is not None)
    from .. import service_return_trip
    trip_n=len(service_return_trip.trip_for(session,user,ticket)) if return_job else 0
    return dict(return_trip_n=trip_n,ws_repair=ws_repair,goods_locked=bool(target=='DANG_LAM' and goods.get('required') and goods.get('step') is None),technician_view=True,return_job=return_job,workshop_repair=workshop_repair,can_bring_workshop=can_bring and not bring_stage,bring_stage=bring_stage,**({'can_custody_receive':False} if bring_stage else {}),**({'can_custody_handover':False} if workshop_repair else {}),**(return_lock if return_job else {}),workshop_materials=materials,issued_materials=issued_rows,trip_machines=trip_machines,checks=checks,completion_ready=all(c['ok'] for c in checks),
        tech_primary=primary,current_target=target,exception_targets=exceptions,step_index=stage,
        machine_name=equipment_svc.display_name(eq,product) if eq else '',**contact(ctx['customer'],ctx['site']))


def _schedule(appointment,status,now):
    local = appointment.astimezone(service_tickets.service_sla.TZ) if appointment else None
    if status in ('DA_NHAN','DA_HEN') and local and local.date()<=now.astimezone(service_tickets.service_sla.TZ).date(): return (0,local)
    if status in ('DANG_LAM','CHO_LINH_KIEN','TAM_DUNG'):return (1,local or now)
    return (2 if local else 3,local or now)


@router.get('/tho')
def today(request:Request,user:User=Depends(technician_user),session:Session=Depends(get_session)):
    return _today(request,user,session)


def _claim_rows(session,now):
    """Phiếu chờ thợ tự nhận (TUẤN 04/11/2026): mọi thợ thấy, hết giờ thì ẩn."""
    from .. import service_self_claim
    out=[]
    for ticket,customer,site,machine in session.execute(select(ServiceTicket,Customer,CustomerSite,equipment_svc.name_column()).join(Customer,Customer.code==ServiceTicket.customer_code)
            .outerjoin(CustomerSite,CustomerSite.id==ServiceTicket.site_id).outerjoin(Equipment,Equipment.serial==ServiceTicket.serial)
            .outerjoin(Product,Product.code==Equipment.product_code).where(service_self_claim.claimable(now)).order_by(ServiceTicket.self_claim_until,ServiceTicket.id)):
        out.append(dict(id=ticket.id,number=ticket.number,customer=customer.name,service_kind=ticket.kind,priority=ticket.priority,symptom=ticket.symptom,
            machine=machine or '',serial=ticket.serial or '',created=ticket.created_at,left=service_self_claim.minutes_left(ticket,now),
            appointment=ticket.appointment_at,appointment_slot=ticket.appointment_slot,**contact(customer,site)))
    return out


@router.post('/tho/nhan-don/{order_id}')
def claim_order(request:Request,order_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """Thợ tự nhận đơn Thợ giao (TUẤN 07/11/2026): ai bấm trước người đó giao."""
    from .. import delivery_claim
    try:
        order=delivery_claim.claim(session,user,order_id)
    except BusinessError as exc:
        session.rollback()
        return _today(request,user,session,claim_error=exc.message,status=exc.status)
    return RedirectResponse(f'/tho?nhan={order.number}#sap-toi',status_code=303)


@router.post('/tho/nhan/{ticket_id}')
def claim(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .. import service_self_claim
    try:
        t=service_self_claim.claim(session,user,ticket_id)
    except BusinessError as exc:
        session.rollback()
        return _today(request,user,session,claim_error=exc.message,status=exc.status)
    # Đợt 3 tối ưu thao tác (TUẤN duyệt mẫu 17/11/2026): "Nhận và đi" = nhận + ghi đang đi tới khách trong một lần bấm.
    if form.get('di')=='1':
        from .. import service_suggest
        try:
            service_suggest.depart(session,user,t.id)
        except BusinessError:
            session.rollback()  # phiếu chưa có hẹn: đã nhận xong, chỉ không ghi "đang đi"
        else:
            return RedirectResponse(f'/tho?nhan={t.number}&hen=di#sap-toi',status_code=303)
    return RedirectResponse(f'/tho?nhan={t.number}#sap-toi',status_code=303)


def _today(request,user,session,claim_error=None,status=200):
    from .. import service_self_claim
    now=service_tickets._now(); jobs=[]
    rows=session.execute(select(ServiceTicket,Customer,CustomerSite,equipment_svc.name_column()).join(Customer,Customer.code==ServiceTicket.customer_code)
        .outerjoin(CustomerSite,CustomerSite.id==ServiceTicket.site_id).outerjoin(Equipment,Equipment.serial==ServiceTicket.serial)
        .outerjoin(Product,Product.code==Equipment.product_code).where(ServiceTicket.assignee_id==user.id,ServiceTicket.status.in_(service_tickets.OPEN),~service_self_claim.off_tech())).all()
    for ticket,customer,site,machine in rows:
        action=next_steps.service(session,user,ticket)
        if action and ticket.status=='DA_GIAO':action={**action,'primary':{**action['primary'],'label':'Nhận đơn'}}
        jobs.append(dict(kind='service',service_kind=ticket.kind,id=ticket.id,number=ticket.number,priority=ticket.priority,customer=customer.name,
            machine=machine or '',serial=ticket.serial or '',symptom=ticket.symptom,appointment=ticket.appointment_at,
            appointment_slot=ticket.appointment_slot, overdue=(ticket.status in ('DA_HEN','DA_NHAN') and ticket.appointment_at is not None and service_appointments.end(ticket.appointment_at,ticket.appointment_slot)<now) or (ticket.due_at is not None and ticket.due_at<now),
            href=f'/tho/phieu/{ticket.id}',action=action['primary'] if action else None,status=ticket.status,created=ticket.created_at,version=ticket.version,
            tech_pending=ticket.tech_created and ticket.confirmed_at is None,
            group='active' if ticket.status in ('DANG_LAM','CHO_LINH_KIEN','TAM_DUNG') else 'upcoming',
            sort=_schedule(ticket.appointment_at,ticket.status,now),**contact(customer,site)))
    orders=session.scalars(select(SalesOrder).where(SalesOrder.delivery_assignee_id==user.id,SalesOrder.fulfillment=='THO_GIAO',SalesOrder.status.in_(('DA_CHOT','GIAO_MOT_PHAN'))))
    by_ticket={job['id']:job for job in jobs if job['kind']=='service'}
    for order in orders:
        action=next_steps.delivery(session,user,order)
        cancel_asked=action['primary']['label'].startswith('Đã đề nghị hủy')
        if order.service_ticket_id in by_ticket:
            # Đơn giao cùng chuyến với phiếu của thợ: gộp vào thẻ phiếu, không thành dòng riêng.
            by_ticket[order.service_ticket_id].setdefault('trips',[]).append(dict(number=order.number,href=f'/giao-don/{order.id}?return_to=tho',action=action['primary']))
            continue
        customer=session.get(Customer,order.customer_code)
        appointment=datetime.combine(order.promised_date,time.min,service_tickets.service_sla.TZ) if order.promised_date else None
        jobs.append(dict(kind='delivery',id=order.id,number=order.number,priority='',customer=customer.name,machine='',serial='',
            symptom='Chờ bán hàng hủy đơn' if cancel_asked else 'Giao đơn bán',appointment=appointment,overdue=bool(order.promised_date and order.promised_date<now.astimezone(service_tickets.service_sla.TZ).date()),
            href=f'/giao-don/{order.id}?return_to=tho',action=action['primary'],status='CHO_HUY' if cancel_asked else 'GIAO_DON',created=order.created_at,group='upcoming',sort=_schedule(appointment,'DA_HEN',now),**contact(customer,address=order.delivery_address,phone=order.recipient_phone)))
    jobs.sort(key=lambda row:(row['sort'],row['kind'],row['id']))
    day=now.astimezone(service_tickets.service_sla.TZ).date()
    # Chỉ nhắc, không chặn: thợ có hồ sơ nhân sự thì gợi ý Vào ca (trước ca 30 phút) hoặc Ra ca (từ cuối ca) theo giờ làm việc.
    punch_hint=attendance.punch_hint(session,user.id,now) if session.scalar(select(Employee.id).where(Employee.user_id==user.id)) is not None else None
    # Phiếu đã xong còn tiền chưa báo: cùng điều kiện nhóm service_unreported của Việc của tôi (với thợ).
    # TUẤN 27/10: phiếu đã đóng thì phần khách còn thiếu đã là công nợ, văn phòng thu qua Công nợ khách hàng; không treo ở màn thợ.
    t=ServiceTicket;due=my_work._available(t)
    unreported=[dict(id=row.id,number=row.number,status=row.status,customer=row.name,due=int(row.due),href=f'/tho/phieu/{row.id}#thu-tien')
        for row in session.execute(select(t.id,t.number,t.status,Customer.name,due.label('due')).join(Customer,Customer.code==t.customer_code).where(
            t.assignee_id==user.id,t.status=='HOAN_THANH',t.billing=='THU_TIEN',t.priced_at.is_not(None),due>0).order_by(t.id))]
    # Đợt 2 nối liền máy về xưởng (TUẤN 17/11/2026): máy khách đồng ý giao mình sửa ở xưởng, chưa báo sửa xong.
    from .. import service_workshop
    mine=[x for x in session.scalars(select(t).where(t.assignee_id==user.id,service_self_claim.at_workshop()).order_by(t.promised_return_on.nulls_last(),t.id))
          if service_workshop.can_report(user,x)]
    done={k:v.action for k,v in service_workshop.tech_state(session,[x.id for x in mine]).items() if v.action!='repair_extra'}
    names=dict(session.execute(select(Customer.code,Customer.name).where(Customer.code.in_({x.customer_code for x in mine}))).all()) if mine else {}
    workshop_jobs=[dict(id=x.id,number=x.number,customer=names.get(x.customer_code,''),promised=x.promised_return_on,reported={'repair_reported':'Đã báo sửa xong','repair_failed':'Báo không sửa được'}.get(done.get(x.id),''),
        late=bool(x.promised_return_on and x.promised_return_on<day),href=f'/tho/phieu/{x.id}#sua-xuong') for x in mine]
    from ..models import ProductionOrder
    from .. import production
    production_jobs=list(session.execute(select(ProductionOrder,Product.name+production.title_extra()).join(Product,Product.code==ProductionOrder.product_code).where(ProductionOrder.technician_id==user.id,ProductionOrder.status.in_(('MOI','DANG_LAM'))).order_by(ProductionOrder.id)))
    from .. import production_stale
    production_stale_items=production_stale.stale_map(session,[r for r,_ in production_jobs],production._now())
    claims=_claim_rows(session,now) if service_self_claim.minutes()>0 else []
    from .. import delivery_claim
    order_claims=delivery_claim.claim_rows(session,now) if delivery_claim.enabled() else []
    claim_trips=delivery_claim.linked_orders(session,[c['id'] for c in claims])
    claimed=str(request.query_params.get('nhan',''))[:32]
    # Nhắc sắp tới hẹn (TUẤN 05/11/2026): thợ chưa bấm Đi / Đã đến khách.
    from .. import service_suggest
    soon=service_suggest.at_risk(session,now,level='tech',assignee_id=user.id)
    soon_customers=dict(session.execute(select(Customer.code,Customer.name).where(Customer.code.in_({i['ticket'].customer_code for i in soon}))).all()) if soon else {}
    flash={'di':'Đã ghi bạn đang đi tới khách. Điều phối thấy ngay.','tre':'Đã báo trễ. Điều phối sẽ gọi khách.'}.get(str(request.query_params.get('hen','')),'')
    from .. import service_return_trip
    return_trips=service_return_trip.trips(session,user)
    return render(request,'tho_hom_nay.jinja',return_trips=return_trips,tra_chuyen=str(request.query_params.get('tra_chuyen','')),workshop_jobs=workshop_jobs,soon=soon,soon_customers=soon_customers,soon_label=service_suggest.risk_label,vn_tz=service_suggest.TZ,late_choices=service_suggest.LATE_CHOICES,late_flash=flash,production_jobs=production_jobs,production_stale=production_stale_items,jobs=jobs,today=day,punch_hint=punch_hint,lunch_label=attendance.lunch_label(),unreported=unreported,
        claims=claims,order_claims=order_claims,claim_trips=claim_trips,claim_busy=bool(claims or order_claims) and not service_self_claim.can_claim_more(session,user.id),claim_limit=get_settings().self_claim_max_open,
        claim_error=claim_error,claimed=claimed if claimed and any(j['number']==claimed or any(x['number']==claimed for x in j.get('trips',[])) for j in jobs) else '',status=status,
        can_tao_phieu=_can_tao_phieu(user),tao=_created_flash(request,jobs),
        watch=dict(url='/tho/moi',stamp=work_watch.technician(session,user)))


def _can_tao_phieu(user):
    from .. import service_tech_create
    return service_tech_create.can_create(user)


def _created_flash(request,jobs):
    # Thợ vừa tự tạo phiếu (nút +): chỉ báo khi phiếu đúng là của mình đang mở.
    number=str(request.query_params.get('tao',''))[:32]
    return number if number and any(j['number']==number for j in jobs) else ''


@router.post('/tho/phieu/{ticket_id}/di')
def depart(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .. import service_suggest
    owned(session,user,ticket_id)
    try:
        service_suggest.depart(session,user,ticket_id)
    except BusinessError as exc:
        session.rollback()
        return _today(request,user,session,claim_error=exc.message,status=exc.status)
    return RedirectResponse('/tho?hen=di',status_code=303)


@router.post('/tho/phieu/{ticket_id}/bao-tre')
def report_late(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .. import service_suggest
    owned(session,user,ticket_id)
    try:
        service_suggest.report_late(session,user,ticket_id,str(form.get('tre','')))
    except BusinessError as exc:
        session.rollback()
        return _today(request,user,session,claim_error=exc.message,status=exc.status)
    return RedirectResponse('/tho?hen=tre',status_code=303)


@router.get('/tho/moi')
def today_stamp(user:User=Depends(technician_user),session:Session=Depends(get_session)):
    return watch_response(work_watch.technician(session,user))


@router.get('/tho/phieu/{ticket_id}')
def ticket(request:Request,ticket_id:int,user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .services import _detail
    owned(session,user,ticket_id)
    return _detail(request,session,user,ticket_id,technician_view=True)


# B2 làm sạch lãi (TUẤN duyệt mẫu 09/12/2026): Mực định kỳ phải ghi hộp mực đã giao, hoặc chọn lý do (không chặn cứng).
def _ink_check(session, ticket_id, shown):
    from decimal import Decimal, InvalidOperation
    from ..models import ServiceLine
    t = session.get(ServiceTicket, ticket_id)
    if t.kind != 'MUC_DINH_KY':
        return shown['note']
    def qty(v):
        try:
            return Decimal(str(v).replace(',', '.') or 0)
        except InvalidOperation:
            return Decimal(0)
    if any(qty(m['qty']) > 0 for m in shown['materials']):
        return shown['note']
    if session.scalar(select(ServiceLine.id).where(ServiceLine.ticket_id == t.id, ServiceLine.kind == 'VAT_TU', ServiceLine.qty > 0).limit(1)):
        return shown['note']
    reason = shown.get('khong_hop_muc', '')
    if len(reason) < 3:
        raise BusinessError('INK_REQUIRED', 'Chưa ghi hộp mực đã giao khách. Ghi số hộp mực, hoặc chọn lý do không có hộp mực.')
    tag = 'Không ghi hộp mực: ' + reason
    return f"{shown['note']}. {tag}" if shown['note'].strip() else tag


def _invoice(form):
    """Nhắc xuất hóa đơn (TUẤN duyệt 17/12/2026): tích thì trả ghi chú (có thể rỗng), không tích trả None."""
    if form.get('need_invoice')!='1':return None
    from ..invoice_requests import clean_note
    return clean_note(form.get('invoice_note',''))


def _notify_invoice(background, session, ticket_id):
    from .. import invoice_requests
    from ..models import InvoiceRequest
    ident=session.scalar(select(InvoiceRequest.id).where(InvoiceRequest.ticket_id==ticket_id,InvoiceRequest.notified_at.is_(None)))
    if ident:background.add_task(invoice_requests.notify,ident)


@router.post('/tho/phieu/{ticket_id}/hoan-thanh')
def complete(request: Request, ticket_id: int, background: BackgroundTasks, form=Depends(checked_form),
             user: User = Depends(technician_user), session: Session = Depends(get_session)):
    from pydantic import ValidationError
    from .. import service_completion
    from ..schemas import SalesReceiptReport, ServiceTransition
    from .charges import _raw, _body
    from .. import service_charges
    from .services import _detail, _message, _version
    owned(session, user, ticket_id)
    request.state.technician_return = True
    from .. import technician_work
    if service_charges.return_locked(session.get(ServiceTicket,ticket_id)):
        shown={key:str(form.get(key,'')) for key in ('customer_amount','collection_mode','partial_amount','method','note','need_invoice','invoice_note')}
        shown['materials']=[dict(product_code=str(code),qty=str(qty)) for code,qty in zip(form.getlist('material_product'),form.getlist('material_qty'))]
        try:
            from .custody import _accessory_values
            from ..schemas import CustodyIntake
            body=CustodyIntake(version=form.get('machine_version'),accessories=_accessory_values(form),accessories_note=str(form.get('accessories_note',''))) if form.get('return_machine')=='1' else None
            if form.getlist('material_product') or form.getlist('line_kind'):
                raise BusinessError('CHARGES_LOCKED','Tiền và vật tư đã chốt, không sửa khi trả máy.',status=409)
            version=_version(form)
            # TUẤN 24/10: trả máy là một màn; vuốt Hoàn thành ghi luôn Đã đến khách (vị trí lúc đến) rồi trả và thu, cùng một transaction.
            arrive=dict(note='Đến khách trả máy',lat=form.get('gps_lat'),lng=form.get('gps_lng'),accuracy=form.get('gps_accuracy'))
            technician_work.complete(session,user,ticket_id,version,shown['customer_amount'],shown['collection_mode'],str(form.get('free_reason','')),[],shown['partial_amount'],shown['method'],shown['note'],return_machine=body,arrive=arrive,invoice=_invoice(form))
        except (BusinessError,ValidationError) as exc:
            message,code,status=_message(exc)
            return _detail(request,session,user,ticket_id,form=form,error=message,error_code=code,status=status,completion_form=shown,technician_view=True)
        _notify_invoice(background,session,ticket_id)
        return after_post(request,session,user,ticket_id,'/tho')
    if 'customer_amount' in form:
        from .. import technician_work
        shown={key:str(form.get(key,'')) for key in ('customer_amount','collection_mode','free_reason','partial_amount','method','note','fault_found','fix_done','warranty_months','need_invoice','invoice_note')}
        shown['materials']=[dict(product_code=str(code),qty=str(qty)) for code,qty in zip(form.getlist('material_product'),form.getlist('material_qty'))]
        try:
            shown['fault_found'],shown['fix_done'],report=report_fields(form);shown.update(report)
            # Mực định kỳ không có báo cáo sửa (mẫu LoaiDvTho TUẤN duyệt 27/10/2026): phiếu ghi sẵn việc đã làm.
            if session.get(ServiceTicket,ticket_id).kind=='MUC_DINH_KY' and not shown['fix_done']:shown['fix_done']='Đã giao mực định kỳ'
            if len(form.getlist('material_product'))!=len(form.getlist('material_qty')):raise BusinessError('BAD_FORM','Dòng vật tư chưa đủ dữ liệu.')
            shown['khong_hop_muc']=str(form.get('khong_hop_muc','')).strip()[:200]
            shown['note']=_ink_check(session,ticket_id,shown)
            months=shown['warranty_months']
            if months and not (months.isascii() and months.isdigit() and len(months)<=2):raise BusinessError('WARRANTY_REQUIRED','Chọn số tháng bảo hành: 0, 1, 2, 3, 6 hoặc 12.')
            technician_work.complete(session,user,ticket_id,_version(form),shown['customer_amount'],shown['collection_mode'],shown['free_reason'],shown['materials'],shown['partial_amount'],shown['method'],shown['note'],shown['fault_found'],shown['fix_done'],warranty_months=int(months) if months else None,invoice=_invoice(form))
        except (BusinessError,ValidationError) as exc:
            message,code,status=_message(exc)
            return _detail(request,session,user,ticket_id,error=message,error_code=code,status=status,completion_form=shown,technician_view=True)
        _notify_invoice(background,session,ticket_id)
        # TUẤN 13/11/2026: nhiều máy cùng chỗ, chọn Chưa thu thì sang Thu chung cả chỗ để thu một lần.
        if shown['collection_mode']=='' and len(service_tickets.family(session,session.get(ServiceTicket,ticket_id)))>1:
            return RedirectResponse(f'/tho/phieu/{ticket_id}/thu-chung',status_code=303)
        return after_post(request,session,user,ticket_id,'/tho')
    raw = _raw(form)
    shown = {key: str(form.get(key, '')) for key in ('note', 'amount', 'method', 'fault_found', 'fix_done')}
    try:
        shown['fault_found'], shown['fix_done'], report = report_fields(form); shown.update(report)
        version = _version(form)
        charges = _body(raw, version)
        normalized=[]
        for line in charges.lines:
            if line.kind=='VAT_TU':
                normalized.append(line.model_copy(update={'unit_price':0,'vat_rate':0}))
                if line.unit_price:
                    normalized.append(dict(kind='PHI',description='Phí dịch vụ (gồm công và vật tư)',qty=1,unit_price=service_charges._round(line.qty*line.unit_price),vat_rate=line.vat_rate))
            else:normalized.append(line)
        charges=type(charges)(**{**charges.model_dump(),'lines':normalized})
        note = ServiceTransition(to_status='HOAN_THANH', version=version, note=shown['note']).note
        amount = shown['amount'].strip()
        if amount and not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)', amount):
            raise BusinessError('BAD_AMOUNT', 'Số tiền phải là số nguyên đồng, có thể dùng dấu chấm hàng nghìn.')
        digits = amount.replace('.', '').lstrip('0') or '0'
        if len(digits) > 19:
            raise BusinessError('BAD_AMOUNT', 'Số tiền vượt giới hạn lưu trữ.')
        receipt = SalesReceiptReport(version=version, method=shown['method'], amount=int(digits), note=note) if int(digits) else None
        service_completion.complete(session, user, ticket_id, charges, note, receipt, shown['fault_found'], shown['fix_done'])
    except (BusinessError, ValidationError) as exc:
        message, code, status = _message(exc)
        return _detail(request, session, user, ticket_id, error=message, error_code=code, status=status,
                       charge_shown=raw, completion_form=shown, technician_view=True)
    return after_post(request, session, user, ticket_id, '/tho')


@router.post('/tho/phieu/{ticket_id}/chuyen-tho')
def transfer_ticket(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .services import _detail,_message,_version
    from .. import technician_work
    from pydantic import ValidationError
    owned(session,user,ticket_id);request.state.technician_return=True
    try:
        ident=str(form.get('assignee_id',''))
        if not ident.isascii() or not ident.isdigit() or len(ident)>18:raise BusinessError('BAD_ASSIGNEE','Chọn thợ nhận.')
        technician_work.transfer(session,user,ticket_id,int(ident),_version(form),str(form.get('reason','')),form.get('failed')=='1')
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=dict(form),failed_action='tech-transfer',error=message,error_code=code,status=status,technician_view=True)
    return RedirectResponse('/tho?da_luu=1',status_code=303)


@router.post('/tho/phieu/{ticket_id}/du-hang')
def confirm_goods(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """TUẤN 30/10/2026: Đã nhận đủ hàng / Báo thiếu hàng trước khi Đã đến khách."""
    from .services import _detail,_message,_version
    from .. import service_goods
    from pydantic import ValidationError
    owned(session,user,ticket_id);request.state.technician_return=True
    try:
        short=[str(k) for k in form.getlist('short')] if form.get('action')=='short' else []
        if form.get('action')=='short' and not short:raise BusinessError('ITEMS_REQUIRED','Bấm vào dòng hàng còn thiếu trước khi gửi.')
        service_goods.confirm(session,user,ticket_id,_version(form),short,str(form.get('reason','')),str(form.get('note','')))
    except (BusinessError,ValidationError) as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=form,failed_action='goods',error=message,error_code=code,status=status,technician_view=True)
    return RedirectResponse(f'/tho/phieu/{ticket_id}?da_luu=1#hang-mang-theo',status_code=303)


@router.post('/tho/phieu/{ticket_id}/chi-phi')
def add_expense(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """TUẤN 30/10/2026: chi phí phát sinh thợ tự trả theo phiếu (mua ngoài, không nhập kho)."""
    from ..config import get_settings
    from .. import service_expenses
    from .services import _detail,_message
    owned(session,user,ticket_id);request.state.technician_return=True
    from .chi_phi import fields,read_photo
    try:
        f=fields(form)
        row=service_expenses.create(session,user,ticket_id,f['kind'],f['description'],f['place'],f['amount'],read_photo(form),payer=f['payer'],vat_rate=f['vat_rate'])
    except BusinessError as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,form=form,failed_action='expense',error=message,error_code=code,status=status,technician_view=True)
    return RedirectResponse(f'/tho/phieu/{ticket_id}?da_luu=1#chi-phi-phat-sinh',status_code=303)


@router.post('/tho/chi-phi/{expense_id}/xoa')
def delete_expense(request:Request,expense_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from .. import service_expenses
    from ..models import ServiceExpense
    from .services import _detail,_message,_version
    row=session.get(ServiceExpense,expense_id)
    if row is None:raise BusinessError('NOT_FOUND','Không tìm thấy khoản chi phí.',status=404)
    ticket_id=row.ticket_id;owned(session,user,ticket_id);request.state.technician_return=True
    try:service_expenses.cancel(session,user,expense_id,_version(form))
    except BusinessError as exc:
        message,code,status=_message(exc)
        return _detail(request,session,user,ticket_id,error=message,error_code=code,status=status,technician_view=True)
    return RedirectResponse(f'/tho/phieu/{ticket_id}?da_luu=1#chi-phi-phat-sinh',status_code=303)


@router.post('/tho/phieu/{ticket_id}/bao-sua-xong')
async def report_repaired(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """Thợ sửa ở xưởng báo sửa xong (ảnh sau sửa + đã sửa gì); kho chốt tiền, vật tư, bảo hành rồi giao trả."""
    from starlette.datastructures import UploadFile
    from ..config import get_settings
    from .. import service_workshop
    from .services import _detail
    owned(session,user,ticket_id)
    version=str(form.get('version','') or '')
    # TUẤN 18/11: báo cáo = các gói khách đồng ý đã làm (tick) + Ghi thêm; form cũ gửi thẳng fix vẫn nhận.
    done=[str(x).strip() for x in form.getlist('done') if str(x).strip()]
    extra=str(form.get('fix_extra','') or '').strip()
    note=str(form.get('fix','') or '') or '; '.join(done+([extra] if extra else []))
    codes,qtys,whs=form.getlist('extra_code'),form.getlist('extra_qty'),form.getlist('extra_wh')
    one_wh=str(form.get('extra_wh','') or '')
    extras=[(str(c).split(' ')[0],whs[i] if len(whs)==len(codes) else one_wh,q) for i,(c,q) in enumerate(zip(codes,qtys))
            if str(c).strip() and str(q).strip() not in ('','0')]
    try:
        upload=form.get('photo')
        if isinstance(upload,UploadFile) and upload.filename:
            data=await upload.read(get_settings().max_upload_mb*1024*1024+1)
            if data:
                if data.startswith(b'%PDF-'):raise BusinessError('BAD_FILE_TYPE','Ảnh sau sửa phải là ảnh.')
                attachments.add(session,user,'service_ticket',str(ticket_id),'SAU',upload.filename or 'sau-sua.jpg',data)
        service_workshop.report_repaired(session,user,ticket_id,int(version) if version.isdigit() else None,note,extras)
    except BusinessError as exc:
        session.rollback()
        session.refresh(user)
        return _detail(request,session,user,ticket_id,technician_view=True,error=exc.message,error_code=exc.code,
                       failed_action='ws-report',form=form,status=exc.status)
    return RedirectResponse('/tho?sua_xong=1',status_code=303)


@router.post('/tho/phieu/{ticket_id}/phat-sinh')
def report_extra(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """Phát sinh · báo lại khách (TUẤN duyệt 17/11/2026)."""
    return _report_other(request,ticket_id,'phat-sinh',form,user,session)


@router.post('/tho/phieu/{ticket_id}/khong-sua-duoc')
def report_failed(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """Không sửa được (TUẤN duyệt 17/11/2026)."""
    return _report_other(request,ticket_id,'khong-sua-duoc',form,user,session)


def _report_other(request,ticket_id,action,form,user,session):
    from .. import service_workshop
    from .services import _detail
    owned(session,user,ticket_id)
    version=str(form.get('version','') or '');version=int(version) if version.isdigit() else None
    note=str(form.get('note','') or '');reason=str(form.get('reason','') or '')
    try:
        if action=='phat-sinh':service_workshop.report_extra(session,user,ticket_id,version,note)
        else:service_workshop.report_failed(session,user,ticket_id,version,reason,note)
    except BusinessError as exc:
        session.rollback()
        session.refresh(user)
        return _detail(request,session,user,ticket_id,technician_view=True,error=exc.message,error_code=exc.code,
                       failed_action='ws-'+action,form=dict(note=note,reason=reason),status=exc.status)
    return RedirectResponse('/tho?'+('phat_sinh=1' if action=='phat-sinh' else 'khong_sua=1'),status_code=303)


@router.post('/tho/phieu/{ticket_id}/anh')
async def upload_photo(request:Request,ticket_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from starlette.datastructures import UploadFile
    from fastapi.responses import JSONResponse
    from ..config import get_settings
    from .. import form_keys
    t=owned(session,user,ticket_id)
    t=service_tickets._get(session,user,ticket_id,lock=True)
    if t.status not in service_tickets.OPEN:raise BusinessError('BAD_STATUS','Phiếu đã hoàn thành hoặc đóng.',status=409)
    tag=form.get('tag') if form.get('tag') in ('TRUOC','BIEN_BAN','NHAN_MAY','TRA_MAY','HOA_DON') else 'SAU'
    upload=form.get('file')
    try:
        if not isinstance(upload,UploadFile):raise BusinessError('EMPTY_FILE','Chọn ảnh cần tải.')
        data=await upload.read(get_settings().max_upload_mb*1024*1024+1)
        if data.startswith(b'%PDF-'):raise BusinessError('BAD_FILE_TYPE','Ảnh nghiệm thu phải là ảnh.')
        a=attachments.add(session,user,'service_ticket',str(t.id),tag,upload.filename or 'anh.jpg',data)
    except BusinessError as exc:
        request.state.form_business_error=True
        return JSONResponse(dict(error=exc.message,code=exc.code),status_code=exc.status)
    return JSONResponse(dict(id=a.id,version=a.version,url=f'/attachments/{a.id}/file',form_key=form_keys.form_key()),status_code=201)


@router.post('/tho/phieu/{ticket_id}/anh/{attachment_id}/xoa')
def delete_photo(request:Request,ticket_id:int,attachment_id:int,form=Depends(checked_form),user:User=Depends(technician_user),session:Session=Depends(get_session)):
    from fastapi.responses import JSONResponse
    from .services import _version
    from ..models import Attachment
    t=owned(session,user,ticket_id)
    t=service_tickets._get(session,user,ticket_id,lock=True)
    a=session.get(Attachment,attachment_id)
    if not a or a.entity!='service_ticket' or a.entity_id!=str(t.id):raise BusinessError('NOT_FOUND','Không tìm thấy ảnh của phiếu.',status=404)
    if a.created_by!=user.id:raise BusinessError('FORBIDDEN','Chỉ xóa ảnh do chính mình tải.',status=403)
    if t.status not in service_tickets.OPEN:raise BusinessError('BAD_STATUS','Không xóa ảnh sau khi hoàn thành.',status=409)
    attachments.hide(session,user,a.id,'Thợ xóa trước khi hoàn thành',_version(form))
    return JSONResponse(dict(hidden=True))


@router.post('/tho/phieu/{ticket_id}/nhap')
async def save_draft(request:Request,ticket_id:int,user:User=Depends(technician_user),session:Session=Depends(get_session)):
    """Thẻ B: tự lưu nháp báo cáo. Lưu lại cùng nội dung không sao nên không cần mã gửi một lần."""
    import hmac, json
    from fastapi.responses import JSONResponse
    from .. import technician_work
    form=await request.form()
    if not hmac.compare_digest(str(form.get('csrf','')),request.state.csrf):
        return JSONResponse(dict(error='Trang đã cũ, hãy tải lại rồi thử lại.',code='BAD_CSRF'),status_code=403)
    try:
        owned(session,user,ticket_id)
        try:data=json.loads(str(form.get('data','')))
        except ValueError:raise BusinessError('BAD_DRAFT','Nháp không hợp lệ.')
        technician_work.save_draft(session,user,ticket_id,data)
    except BusinessError as exc:
        return JSONResponse(dict(error=exc.message,code=exc.code),status_code=exc.status)
    return JSONResponse(dict(ok=True))
