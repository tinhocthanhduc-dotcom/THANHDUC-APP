"""Cửa Zalo gọi vào khi có tin mới. Không đăng nhập; chỉ nhận khi đúng khóa bí mật trong header."""
import json

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .. import zalo_agent, zalo_bot as svc, zalo_cong, zalo_tu_tra_loi

router = APIRouter()
MAX_BODY = 256 * 1024


@router.post('/zalo/webhook', include_in_schema=False)
async def webhook(request: Request, background: BackgroundTasks):
    if not svc.valid_secret(request.headers.get('x-bot-api-secret-token', '')):
        return JSONResponse({'ok': False}, status_code=403)
    body = await request.body()
    if len(body) > MAX_BODY:
        return JSONResponse({'ok': False}, status_code=413)
    try:
        payload = json.loads(body)
    except ValueError:
        return JSONResponse({'ok': False}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({'ok': False}, status_code=400)
    notice, message_id = await run_in_threadpool(svc.receive_event_full, payload)
    if notice:  # Trả lời Zalo trước, gửi lời báo lần đầu sau.
        background.add_task(svc.send_notice, notice)
    if message_id:  # Trợ lý Zalo (tắt thì không làm gì); chạy sau lời báo lần đầu.
        # Hộp thư đợt 1: cổng chung xét ngừng nhận / chuyển người TRƯỚC, để hai phần sau thấy trạng thái mới.
        background.add_task(zalo_cong.handle_message, message_id)
        background.add_task(zalo_agent.handle_message, message_id)
        background.add_task(zalo_tu_tra_loi.handle_message, message_id)  # Trả lời tự động (19/11/2026), sau Trợ lý Zalo
    return {'ok': True}
