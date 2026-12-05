"""Các thao tác vận hành của Dot (TUẤN 05/12/2026, PR 2): mỗi hàm kiểm một quyền trong bảng Quyền của Dot rồi gọi
đúng hàm nghiệp vụ sẵn có. Đọc: không trả giá vốn, lương. Ghi: chỉ lập nháp hoặc thao tác điều phối; việc đổi tồn kho
hay tiền thật (chốt đơn, ghi sổ kho, thu chi, hóa đơn) vẫn do người làm trên app.

Thao tác ghi đi qua dot.run_once: bắt buộc Idempotency-Key, cùng một transaction với việc ghi mã chống trùng.
"""
from datetime import date, datetime
from decimal import Decimal

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, select

from . import ai_agent, customers, dot, quotes, sales_orders, service_tickets, stock_docs
from .errors import BusinessError
from .models import AiKey, Employee, Product, Quote, ServiceTicket, StockBalance, User, Warehouse
from .schemas import (CustomerCreate, CustomerPatch, QuoteIn, QuoteOut, SalesOrderIn, SalesOrderOut,
                      ServiceTicketIn, ServiceTicketOut, StockDocIn, StockDocOut)
from .service_appointments import bounds
from .service_sla import TZ

PAGE = 50


def _json(value):
    return jsonable_encoder(value, custom_encoder={Decimal: lambda d: int(d) if d == d.to_integral_value() else float(d)})


def _ticket_by_number(session, actor, number: str, lock=False) -> ServiceTicket:
    t = session.scalar(select(ServiceTicket).where(ServiceTicket.number == number.strip()))
    if t is None:
        raise BusinessError('NOT_FOUND', f'Không có phiếu dịch vụ {number}.', status=404)
    return service_tickets._get(session, actor, t.id, lock=lock)


def _appointment(day: date | None, slot: str | None):
    if day is None and slot is None:
        return None, None
    if day is None or slot not in ('SANG', 'CHIEU'):
        raise BusinessError('BAD_APPOINTMENT', 'Hẹn phải có cả ngày và ca SANG / CHIEU.')
    return datetime.combine(day, bounds(slot)[0], TZ), slot


def _ticket_out(t) -> dict:
    return _json(ServiceTicketOut.model_validate(t, from_attributes=True).model_dump())


# ---------- Dịch vụ, lịch, phân công ----------

def list_tickets(session, status=None, q=None, overdue=False, unassigned=False, page=1):
    dot.require(session, 'dich_vu.xem')
    actor = dot.dot_user(session)
    rows = service_tickets.search(session, actor, status=status or None, q=q or None, overdue=overdue, unassigned=unassigned,
                                  limit=PAGE, offset=(max(page, 1) - 1) * PAGE)
    return dict(trang=max(page, 1), phieu=[_ticket_out(t) for t in rows])


def get_ticket(session, number):
    dot.require(session, 'dich_vu.xem')
    return _ticket_out(_ticket_by_number(session, dot.dot_user(session), number))


def technicians(session):
    dot.require(session, 'dich_vu.xem')
    counts = service_tickets.open_counts(session)
    rows = session.scalars(select(User).where(User.active.is_(True)).order_by(User.full_name))
    return dict(tho=[dict(id=u.id, ten=u.full_name, phieu_dang_mo=counts.get(u.id, 0)) for u in rows if 'technician' in (u.roles or [])])


class TicketIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ma_khach: str = Field(min_length=1, max_length=16)
    loai: str = Field(pattern='^(SUA_TAI_CHO|MANG_VE|BAO_HANH)$')
    mo_ta: str = Field(min_length=3, max_length=4000)
    uu_tien: str = 'THUONG'
    dia_diem_id: int | None = Field(default=None, ge=1)
    serial: str | None = Field(default=None, max_length=64)
    bao_hanh_cua_phieu_id: int | None = Field(default=None, ge=1)
    ngay_hen: date | None = None
    ca_hen: str | None = None


def create_ticket(session, key: AiKey, rid: str, body: TicketIn):
    def work(actor):
        at, slot = _appointment(body.ngay_hen, body.ca_hen)
        t = service_tickets.create_in_tx(session, actor, ServiceTicketIn(
            customer_code=body.ma_khach, kind=body.loai, symptom=body.mo_ta, priority=body.uu_tien, site_id=body.dia_diem_id,
            serial=body.serial, warranty_of_id=body.bao_hanh_cua_phieu_id, appointment_at=at, appointment_slot=slot))
        session.flush()
        return 'service_ticket', t.id, dict(ma_phieu=t.number, phieu=_ticket_out(t))
    return dot.run_once(session, key, rid, 'dich_vu.lap', body.model_dump(mode='json'), work)


class RescheduleIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    ngay: date
    ca: str = Field(pattern='^(SANG|CHIEU)$')
    phien_ban: int = Field(ge=1)
    ghi_chu: str = Field(default='', max_length=500)


def reschedule(session, key: AiKey, rid: str, number: str, body: RescheduleIn):
    def work(actor):
        t = _ticket_by_number(session, actor, number)
        at, slot = _appointment(body.ngay, body.ca)
        t = service_tickets.reschedule_in_tx(session, actor, t.id, body.phien_ban, at, slot, body.ghi_chu or 'Dot dời hẹn')
        session.flush()
        return 'service_ticket', t.id, dict(ma_phieu=t.number, phieu=_ticket_out(t))
    return dot.run_once(session, key, rid, 'lich.sua', dict(body.model_dump(mode='json'), phieu=number), work)


class AssignIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    tho_id: int = Field(ge=1)
    phien_ban: int = Field(ge=1)
    ghi_chu: str = Field(default='', max_length=500)


def assign(session, key: AiKey, rid: str, number: str, body: AssignIn):
    def work(actor):
        t = _ticket_by_number(session, actor, number)
        t = service_tickets.assign_in_tx(session, actor, t.id, body.tho_id, body.phien_ban, body.ghi_chu or 'Dot giao thợ')
        session.flush()
        return 'service_ticket', t.id, dict(ma_phieu=t.number, phieu=_ticket_out(t))
    return dot.run_once(session, key, rid, 'phan_cong.giao', dict(body.model_dump(mode='json'), phieu=number), work)


# ---------- Khách hàng ----------

def _customer_out(c) -> dict:
    return _json(customers.to_out(c).model_dump())


def search_customers(session, q):
    dot.require(session, 'khach_hang.xem')
    if len((q or '').strip()) < 2:
        raise BusinessError('QUERY_SHORT', 'Gõ ít nhất 2 ký tự (tên, SĐT, MST hoặc mã khách).')
    return dict(khach=[_customer_out(c) for c in customers.search(session, q)[:PAGE]])


def get_customer(session, code):
    dot.require(session, 'khach_hang.xem')
    return _customer_out(customers.load(session, code))


def create_customer(session, key: AiKey, rid: str, body: CustomerCreate):
    def work(actor):
        c, warnings = customers.create(session, actor, body, commit=False)
        return 'customer', c.code, dict(ma_khach=c.code, khach=_customer_out(c), canh_bao=[w.model_dump() for w in warnings])
    return dot.run_once(session, key, rid, 'khach_hang.sua', dict(body.model_dump(mode='json'), _op='tao'), work)


def update_customer(session, key: AiKey, rid: str, code: str, body: CustomerPatch):
    def work(actor):
        c, warnings = customers.update(session, actor, code, body, commit=False)
        return 'customer', c.code, dict(ma_khach=c.code, khach=_customer_out(c), canh_bao=[w.model_dump() for w in warnings])
    return dot.run_once(session, key, rid, 'khach_hang.sua', dict(body.model_dump(mode='json', exclude_unset=True), _op='sua', ma=code), work)


# ---------- Bán hàng ----------

def list_orders(session, q='', status=None):
    dot.require(session, 'ban_hang.xem')
    rows = sales_orders.search(session, dot.dot_user(session), q or '', status or None)[:PAGE]
    return dict(don_ban=[_json(SalesOrderOut.model_validate(o, from_attributes=True).model_dump()) for o in rows])


def get_order(session, order_id):
    dot.require(session, 'ban_hang.xem')
    return _json(SalesOrderOut.model_validate(sales_orders.load(session, dot.dot_user(session), order_id), from_attributes=True).model_dump())


def list_quotes(session, q='', status=None):
    dot.require(session, 'ban_hang.xem')
    rows = quotes.search(session, dot.dot_user(session), q or '', status or None)[:PAGE]
    return dict(bao_gia=[_json(QuoteOut.model_validate(r, from_attributes=True).model_dump()) for r in rows])


def get_quote(session, quote_id):
    dot.require(session, 'ban_hang.xem')
    return _json(QuoteOut.model_validate(quotes.load(session, dot.dot_user(session), quote_id), from_attributes=True).model_dump())


def create_order(session, key: AiKey, rid: str, body: SalesOrderIn):
    """Đơn bán NHÁP. Chốt đơn (giữ hàng, ghi nợ) vẫn do kinh doanh / giám đốc bấm trên app."""
    def work(actor):
        sales_orders.check_writer(actor)
        o = sales_orders._new(session, actor, body)
        session.flush()
        return 'sales_order', o.id, dict(ma_don=o.number, don_ban=_json(SalesOrderOut.model_validate(o, from_attributes=True).model_dump()))
    return dot.run_once(session, key, rid, 'ban_hang.lap', dict(body.model_dump(mode='json'), _op='don'), work)


def create_quote(session, key: AiKey, rid: str, body: QuoteIn):
    """Báo giá NHÁP. Gửi khách vẫn do kinh doanh bấm trên app."""
    def work(actor):
        quotes.check_writer(actor)
        r = quotes._new(session, actor, body)
        session.flush()
        return 'quote', r.id, dict(ma_bao_gia=r.number, bao_gia=_json(QuoteOut.model_validate(r, from_attributes=True).model_dump()))
    return dot.run_once(session, key, rid, 'ban_hang.lap', dict(body.model_dump(mode='json'), _op='bao_gia'), work)


class PublishQuoteIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    phien_ban: int = Field(strict=True, ge=1)


def publish_quote(session, key: AiKey, rid: str, quote_id: int, body: PublishQuoteIn):
    """Phát hành báo giá nháp đã lưu → Đã gửi, đúng hàm của nút "Gửi" trên app. Không nhắn khách, không tạo đơn hay
    hóa đơn. Báo giá hết hiệu lực thì không phát hành (sửa ngày hiệu lực trên app trước)."""
    def work(actor):
        row = session.get(Quote, quote_id)
        if row is not None and row.status == 'NHAP' and row.valid_until < quotes._today():
            raise BusinessError('QUOTE_EXPIRED', 'Báo giá đã hết hiệu lực, sửa ngày hiệu lực trên app trước khi phát hành.', status=409)
        r = quotes.send_in_tx(session, actor, quote_id, body.phien_ban)
        session.flush()
        return 'quote', r.id, dict(ma_bao_gia=r.number, ma_phieu=r.number, trang_thai=r.status, phien_ban=r.version,
                                  tong_cong=int(r.total))
    return dot.run_once(session, key, rid, 'bao_gia.phat_hanh', dict(body.model_dump(), bao_gia_id=quote_id), work)


def quote_pdf(session, key: AiKey, quote_id: int):
    """PDF báo giá đã phát hành, đúng mẫu A4 của app. Ghi nhật ký mỗi lần Dot xuất."""
    dot.require(session, 'bao_gia.pdf')
    from . import audit, quote_pdf as pdf
    actor = dot.dot_user(session)
    row = quotes.load(session, actor, quote_id)
    data = pdf.render_pdf(session, row)
    audit.record(session, actor, 'dot.bao_gia.pdf', 'quote', str(row.id), None,
                 dict(key=key.prefix, ma_phieu=row.number, trang_thai=row.status, bytes=len(data)))
    session.commit()
    return pdf.filename(row), data


# ---------- Kho ----------

def stock(session, q='', warehouse=None):
    """Tồn theo kho: số tồn, đang giữ cho đơn, khả dụng. Không có giá vốn."""
    dot.require(session, 'kho.xem')
    from .stock_reservations import quantities
    from . import search as tim
    stmt = (select(StockBalance.warehouse_code, StockBalance.product_code, Product.name, Warehouse.kind)
            .join(Product, Product.code == StockBalance.product_code).join(Warehouse, Warehouse.code == StockBalance.warehouse_code)
            .where(StockBalance.qty > 0, Warehouse.active.is_(True)))
    if warehouse:
        stmt = stmt.where(StockBalance.warehouse_code == warehouse)
    if (q or '').strip():
        stmt = stmt.where(and_(*tim.like_all(Product.search_text, q)) | (Product.code == q.strip()))
    rows = session.execute(stmt.order_by(StockBalance.product_code, StockBalance.warehouse_code).limit(200)).all()
    qty = quantities(session, {(r.warehouse_code, r.product_code) for r in rows})
    return dict(ton=[_json(dict(kho=r.warehouse_code, loai_kho=r.kind, ma_hang=r.product_code, ten=r.name,
                                ton=qty[(r.warehouse_code, r.product_code)]['qty'],
                                dang_giu=qty[(r.warehouse_code, r.product_code)]['reserved'],
                                kha_dung=qty[(r.warehouse_code, r.product_code)]['available'])) for r in rows])


def create_stock_doc(session, key: AiKey, rid: str, body: StockDocIn):
    """Phiếu kho NHÁP (nhập / xuất / chuyển). Tồn chỉ đổi khi thủ kho bấm Ghi sổ trên app."""
    def work(actor):
        stock_docs.check_writer(actor)
        doc = stock_docs.insert(session, actor, body)
        session.flush()
        return 'stock_doc', doc.id, dict(ma_phieu=doc.number, phieu_kho=_json(StockDocOut.model_validate(doc, from_attributes=True).model_dump()))
    return dot.run_once(session, key, rid, 'kho.phieu', body.model_dump(mode='json'), work)


# ---------- Báo cáo, chấm công ----------

def operations_report(session):
    """Báo cáo vận hành không có số tiền: phiếu dịch vụ đang mở theo thợ, việc từng người, chấm công hôm nay."""
    dot.require(session, 'bao_cao.xem')
    return _json(ai_agent.snapshot(session))


def attendance(session, month: date):
    dot.require(session, 'cham_cong.xem')
    from . import attendance as att
    start = att.month_day(month)
    end = att.month_end(start)
    people = session.execute(select(User.id, User.full_name, Employee.code).join(Employee, Employee.user_id == User.id).where(
        Employee.start_date <= end, (Employee.end_date.is_(None)) | (Employee.end_date >= start)).order_by(Employee.code)).all()
    totals = att.month_summary(session, [p.id for p in people], start) if people else {}
    return dict(thang=start.isoformat()[:7], nhan_vien=[_json(dict(ma_nv=p.code, ten=p.full_name, tong=totals.get(p.id, {}))) for p in people])
