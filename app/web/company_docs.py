"""Tủ hồ sơ công ty (TUẤN duyệt thiết kế 29/12/2026). PR 1: cửa xem/tải tệp an toàn; màn hình ở PR 2.

Mọi lượt xem/tải đi qua đây: kiểm đăng nhập + quyền hồ sơ, ghi nhật ký, không để trình duyệt đoán loại tệp.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import company_docs as svc
from ..db import get_session
from ..models import User
from . import web_user

router = APIRouter()


@router.get('/ho-so-cong-ty/file/{file_id}')
def open_file(request: Request, file_id: int, tai: str = '', user: User = Depends(web_user), session: Session = Depends(get_session)):
    path, f, inline = svc.open_file(session, user, file_id, download=tai == '1')
    return FileResponse(path, media_type=f.mime_type, filename=f.original_name,
                        content_disposition_type='inline' if inline else 'attachment',
                        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store',
                                 'X-Frame-Options': 'SAMEORIGIN'})
