"""Đường /awai/v1 cho trợ lý AWAI (Siêu Tốc Việt), R1 chỉ đọc. Logic và các lớp bảo vệ ở app/awai.py.

Chỉ gọi được từ trong máy chủ (yêu cầu qua Cloudflare bị chặn như mọi khóa AI). Đường nối ra AWAI (HTTPS outbound)
chưa làm vì AWAI chưa cung cấp endpoint/credential; không mở port mới.
"""
from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.orm import Session

from . import ai_agent, awai
from .db import get_session
from .errors import BusinessError
from .models import AiKey

router = APIRouter(prefix='/awai/v1', tags=['AWAI (chỉ đọc, R1)'])


def _bearer(request: Request) -> str:
    raw = request.headers.get('authorization', '')
    return raw[7:].strip() if raw.lower().startswith('bearer ') else ''


def awai_key(request: Request, session: Session = Depends(get_session)) -> AiKey:
    return awai.authenticate_key(session, _bearer(request), request.headers)


@router.get('/health')
def health(request: Request, session: Session = Depends(get_session)):
    awai.ensure_enabled()
    try:
        key = awai.authenticate_key(session, _bearer(request), request.headers)
    except BusinessError as exc:
        if exc.code == 'AI_PAUSED':  # khóa đúng nhưng giám đốc đang tạm dừng: báo trạng thái thay vì lỗi
            return dict(status='paused', version=awai.VERSION, server_time=ai_agent._now().isoformat())
        raise
    return awai.health(session, key)


@router.get('/tools')
def tools(request: Request, key: AiKey = Depends(awai_key), session: Session = Depends(get_session)):
    """Danh sách công cụ. Có X-AWAI-User thì chỉ trả công cụ nhân viên đó được dùng."""
    user = None
    if request.headers.get('x-awai-user'):
        _, user = awai.resolve_user(session, request.headers.get('x-awai-user'))
    listed = awai.tools_for(user) if user else list(awai.TOOLS.values())
    return dict(version=awai.VERSION, for_user=user.id if user else None, tools=[t.public() for t in listed])


@router.post('/tools/{name}')
def call(name: str, request: Request, args: dict | None = Body(default=None), key: AiKey = Depends(awai_key),
         session: Session = Depends(get_session)):
    return awai.call(session, key, request.headers, name, args)
