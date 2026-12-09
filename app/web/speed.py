"""TD1: trang Tốc độ app (chỉ đọc tệp số đo) và chỗ nhận số đo trình duyệt gửi về."""
import hmac

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from .. import perf, usage
from ..db import get_session
from sqlalchemy.orm import Session
from ..errors import BusinessError
from ..models import User
from . import render, web_user

router = APIRouter()

PERIODS = {'hom-nay': ('Hôm nay', 1), '7-ngay': ('7 ngày', 7), '14-ngay': ('14 ngày', 14)}


@router.get('/toc-do')
async def page(request: Request, ky: str = 'hom-nay', tab: str = '', user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    common = dict(target=perf.TARGET_MS, slow_ms=perf.SLOW_SQL_MS, enabled=perf.get_settings().perf_log, keep_days=perf.KEEP_DAYS)
    if tab == 'dung':
        # B1 (TUẤN duyệt mẫu 09/12/2026): tab Ai dùng gì, chỉ đọc nhật ký mở màn + audit_log.
        u = await run_in_threadpool(usage.page, session, ky)
        return render(request, 'toc_do.jinja', tab='dung', u=u, periods=usage.DAYS, ky=u['ky'], idle_days=usage.IDLE_DAYS, **common)
    ky = ky if ky in PERIODS else 'hom-nay'
    data = await run_in_threadpool(perf.summary, PERIODS[ky][1])
    return render(request, 'toc_do.jinja', tab='', d=data, ky=ky, periods=PERIODS, **common)


@router.post('/ca-nhan/toc-do')
async def beacon(request: Request, user: User = Depends(web_user)):
    # Chỉ ghi số đo của chính trang người dùng vừa mở; kiểm csrf để trang lạ không ghi được.
    form = await request.form()
    if not hmac.compare_digest(str(form.get('csrf', '')), request.state.csrf):
        raise BusinessError('BAD_CSRF', 'Trang đã cũ, hãy tải lại rồi thử lại.', status=403)
    if perf.get_settings().perf_log:
        await run_in_threadpool(perf.browser, form.get('route', ''), form)
    return Response(status_code=204)
