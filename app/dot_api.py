"""Cửa /dot/v1 cho trợ lý Dot (TUẤN 05/12/2026). Dot chạy bên ngoài (hạ tầng OpenAI), gọi qua tên miền app.

Ba lớp: công tắc TD_DOT_ENABLED (mặc định tắt) → khóa "dot" (tạo/tạm dừng/thu hồi ở Trợ lý AI, hết hạn 90 ngày)
→ chữ ký HMAC từng yêu cầu (dot_sign). Sau đó mỗi cửa kiểm một quyền trong bảng Quyền của Dot (mặc định tắt);
cửa ghi bắt buộc Idempotency-Key. Không mở cổng mới, không mở SSH/database. Xem docs/dot-api.md.
"""
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from . import ai_agent, dot, dot_sign
from .config import get_settings
from .db import get_session
from .errors import BusinessError
from .models import AiKey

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
    return JSONResponse(result, status_code=200 if result['lap_lai'] else 201)
