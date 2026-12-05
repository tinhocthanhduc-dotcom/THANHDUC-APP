"""Cửa /dot/v1 cho trợ lý Dot (TUẤN 05/12/2026). Dot chạy bên ngoài (hạ tầng OpenAI), gọi qua tên miền app.

Ba lớp: công tắc TD_DOT_ENABLED (mặc định tắt) → khóa "dot" (tạo/tạm dừng/thu hồi ở Trợ lý AI, hết hạn 90 ngày)
→ chữ ký HMAC từng yêu cầu (dot_sign). Sau đó mỗi cửa kiểm một quyền trong bảng Quyền của Dot (mặc định tắt);
cửa ghi bắt buộc Idempotency-Key. Không mở cổng mới, không mở SSH/database. Xem docs/dot-api.md.
"""
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from . import ai_agent, dot, dot_auto, dot_ops, dot_sign
from .config import get_settings
from .db import get_session
from .errors import BusinessError
from .models import AiKey
from .schemas import CustomerCreate, CustomerPatch, QuoteIn, SalesOrderIn, StockDocIn

router = APIRouter(prefix='/dot/v1', tags=['Dot · Tích hợp'])


async def dot_key(request: Request, session: Session = Depends(get_session)) -> AiKey:
    if not get_settings().dot_enabled:
        raise BusinessError('DOT_DISABLED', 'Cửa Dot đang tắt trên máy chủ.', status=503)
    raw = request.headers.get('authorization', '')
    key = ai_agent.authenticate(session, raw[7:].strip() if raw.lower().startswith('bearer ') else '', request.headers, 'dot',
                                remote_ok=True)
    dot_sign.verify(key.key_hash, request.headers, request.method, request.url.path, await request.body())
    return key


@router.get('/quyen')
def permissions(_: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    """Dot tự xem mình đang được bật những thao tác nào."""
    return dict(quyen=[dict(ma=i['code'], nhom=g['group'], ten=i['label'], nhay_cam=i['sensitive'], da_co=i['ready'], bat=i['enabled'])
                       for g in dot.table(session) for i in g['items']])


@router.post('/muc-dinh-ky')
def create_ink(body: dot.InkTicketIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
               session: Session = Depends(get_session)):
    result = dot.create_ink_ticket(session, key, idempotency_key.strip(), body)
    result = _then_assign(session, key, idempotency_key.strip(), result, 'PHIEU_DV', result.get('ma_phieu'))
    return JSONResponse(result, status_code=200 if result['lap_lai'] else 201)


# ---------- PR 2: các nhóm vận hành (mỗi cửa kiểm quyền riêng trong dot_ops) ----------

def _done(result):
    return JSONResponse(result, status_code=200 if result['lap_lai'] else 201)


def _rid(value: str) -> str:
    return value.strip()


@router.get('/phieu-dich-vu')
def tickets(trang_thai: str = '', q: str = '', qua_han: bool = False, chua_giao: bool = False, trang: int = 1,
            _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.list_tickets(session, trang_thai, q, qua_han, chua_giao, trang)


@router.get('/phieu-dich-vu/{so}')
def ticket(so: str, _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.get_ticket(session, so)


@router.get('/tho')
def technicians(_: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.technicians(session)


@router.post('/phieu-dich-vu')
def create_ticket(body: dot_ops.TicketIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                  session: Session = Depends(get_session)):
    result = dot_ops.create_ticket(session, key, _rid(idempotency_key), body)
    return _done(_then_assign(session, key, _rid(idempotency_key), result, 'PHIEU_DV', result.get('ma_phieu')))


@router.post('/phieu-dich-vu/{so}/hen')
def reschedule(so: str, body: dot_ops.RescheduleIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
               session: Session = Depends(get_session)):
    return _done(dot_ops.reschedule(session, key, _rid(idempotency_key), so, body))


@router.post('/phieu-dich-vu/{so}/giao-tho')
def assign(so: str, body: dot_ops.AssignIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
           session: Session = Depends(get_session)):
    return _done(dot_ops.assign(session, key, _rid(idempotency_key), so, body))


@router.get('/khach-hang')
def customers(q: str = '', _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.search_customers(session, q)


@router.get('/khach-hang/{ma}')
def customer(ma: str, _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.get_customer(session, ma)


@router.post('/khach-hang')
def create_customer(body: CustomerCreate, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                    session: Session = Depends(get_session)):
    return _done(dot_ops.create_customer(session, key, _rid(idempotency_key), body))


@router.post('/khach-hang/{ma}/sua')
def update_customer(ma: str, body: CustomerPatch, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                    session: Session = Depends(get_session)):
    return _done(dot_ops.update_customer(session, key, _rid(idempotency_key), ma, body))


@router.get('/don-ban')
def orders(q: str = '', trang_thai: str = '', _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.list_orders(session, q, trang_thai)


@router.get('/don-ban/{don_id}')
def order(don_id: int, _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.get_order(session, don_id)


@router.post('/don-ban')
def create_order(body: SalesOrderIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                 session: Session = Depends(get_session)):
    return _done(dot_ops.create_order(session, key, _rid(idempotency_key), body))


@router.get('/bao-gia')
def quote_list(q: str = '', trang_thai: str = '', _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.list_quotes(session, q, trang_thai)


@router.get('/bao-gia/{bg_id}')
def quote(bg_id: int, _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.get_quote(session, bg_id)


@router.post('/bao-gia')
def create_quote(body: QuoteIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                 session: Session = Depends(get_session)):
    return _done(dot_ops.create_quote(session, key, _rid(idempotency_key), body))


@router.post('/bao-gia/{bg_id}/phat-hanh')
def publish_quote(bg_id: int, body: dot_ops.PublishQuoteIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                  session: Session = Depends(get_session)):
    return _done(dot_ops.publish_quote(session, key, _rid(idempotency_key), bg_id, body))


@router.get('/bao-gia/{bg_id}/pdf')
def quote_pdf(bg_id: int, key: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    """Tệp PDF trả thẳng qua kết nối đã ký; không lưu, không link tải công khai."""
    name, data = dot_ops.quote_pdf(session, key, bg_id)
    return Response(data, media_type='application/pdf', headers={
        'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/ton-kho')
def stock(q: str = '', kho: str = '', _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.stock(session, q, kho or None)


@router.post('/phieu-kho')
def create_stock_doc(body: StockDocIn, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                     session: Session = Depends(get_session)):
    return _done(dot_ops.create_stock_doc(session, key, _rid(idempotency_key), body))


@router.get('/bao-cao/van-hanh')
def report(_: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    return dot_ops.operations_report(session)


@router.get('/cham-cong')
def attendance(thang: str = '', _: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    from datetime import date
    try:
        month = date.fromisoformat((thang or '') + '-01') if thang else ai_agent._now().date().replace(day=1)
    except ValueError:
        raise BusinessError('BAD_MONTH', 'thang phải dạng YYYY-MM.')
    return dot_ops.attendance(session, month)


# ---------- Tự chốt đơn, tự giao việc (công tắc bật riêng) ----------

def _then_assign(session, key, rid, result, kind, ident, ma_tin_zalo=None):
    """Đơn / phiếu đã lưu xong: nếu giám đốc bật Tự giao việc thì giao người trong transaction riêng."""
    if ident and dot_auto.tu_giao_on(session):
        try:
            result = dict(result, giao_viec=dot_auto.auto_assign(session, key, dot_auto.follow_rid(rid), kind, ident, ma_tin_zalo))
        except BusinessError as exc:  # giao lỗi không làm hỏng việc đã lưu
            session.rollback()
            result = dict(result, giao_viec=dict(ket_qua='LOI', ly_do=exc.message))
    return result


@router.post('/don-ban/{don_id}/tu-chot')
def auto_confirm(don_id: int, body: dot_auto.AutoConfirmIn, idempotency_key: str = Header(default=''),
                 key: AiKey = Depends(dot_key), session: Session = Depends(get_session)):
    rid = _rid(idempotency_key)
    result = dot_auto.auto_confirm(session, key, rid, don_id, body)
    if result['ket_qua'] == 'DA_CHOT':
        result = _then_assign(session, key, rid, result, 'DON_BAN', don_id, body.ma_tin_zalo)
    return _done(result)


@router.post('/don-ban/{don_id}/tu-giao')
def auto_assign_order(don_id: int, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                      session: Session = Depends(get_session)):
    return _done(dot_auto.auto_assign(session, key, _rid(idempotency_key), 'DON_BAN', don_id))


@router.post('/phieu-dich-vu/{so}/tu-giao')
def auto_assign_ticket(so: str, idempotency_key: str = Header(default=''), key: AiKey = Depends(dot_key),
                       session: Session = Depends(get_session)):
    return _done(dot_auto.auto_assign(session, key, _rid(idempotency_key), 'PHIEU_DV', so))
