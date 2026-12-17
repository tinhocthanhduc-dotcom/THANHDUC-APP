from fastapi import Depends, FastAPI, Request
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import web
from . import form_keys
from .db import get_session
from .errors import BusinessError, business_error_handler
from .routers import sales_returns, equipment_custody, part_requests, purchase_returns, supplier_debts, purchase_receipts, purchase_orders, attachments, auth, customers, products, quotes, sales_orders, sales_receipts, service_tickets, stock_docs, suppliers, warehouses

from .routers import production

app = FastAPI(title="Thành Đức Core", version="0.2.0")
form_keys.install(app)


@app.middleware("http")
async def force_https(request: Request, call_next):
    """Khách vào bằng http:// qua Cloudflare (Safari iOS cũ hay tự mở http) thì chuyển sang https.

    Cookie đăng nhập có cờ Secure nên trên http trình duyệt không lưu, đăng nhập xong lại bị đẩy về trang đăng nhập.
    Chỉ tin header Cloudflare/proxy ghi rõ http; chạy thử trên máy (không header) giữ nguyên.
    """
    from .config import get_settings
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if '"scheme":"http"' in request.headers.get("cf-visitor", "").replace(" ", ""):
        proto = "http"
    if proto == "http" and get_settings().cookie_secure:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(str(request.url.replace(scheme="https", port=None)), status_code=308)
    return await call_next(request)


@app.middleware("http")
async def renew_session_cookie(request: Request, call_next):
    """Phiên web tự gia hạn (TUẤN 11/11/2026): web_user để phiếu mới ở request.state, ở đây gắn cookie vào trả lời.
    Trả lời đã tự đặt hoặc xóa cookie đăng nhập (đăng nhập, đăng xuất, đổi mật khẩu) thì để nguyên."""
    response = await call_next(request)
    token = getattr(request.state, "renew_session", None)
    if token:
        from .web import COOKIE, set_session_cookie
        if not any(v.decode("latin-1").startswith(COOKIE + "=") for k, v in response.raw_headers if k.lower() == b"set-cookie"):
            set_session_cookie(response, token)
    return response


# Tên miền con (care.quanlythanhduc.com, TUẤN duyệt 19/11/2026): nhận site theo Host, trang ngoài phạm vi về tên miền chính.
from .web import sites as web_sites
app.middleware("http")(web_sites.middleware)


# TD1: đo tốc độ, đặt ngoài cùng để tính cả thời gian các middleware khác.
from . import perf
app.add_middleware(perf.Middleware)


app.include_router(production.router)
from .routers import ai as ai_router
app.include_router(ai_router.router)
from .routers import zalo as zalo_router
from . import awai_api, dot_api, marketing_api, marketing_publish, n8n_api, one_api
app.include_router(n8n_api.router)
app.include_router(marketing_api.router)
app.include_router(one_api.router)
app.include_router(awai_api.router)
app.include_router(dot_api.router)
app.include_router(marketing_publish.router)
app.include_router(zalo_router.router)
from .routers import recovered_parts
app.include_router(recovered_parts.router)
app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(products.router)
app.include_router(suppliers.router)
app.include_router(warehouses.router)
app.include_router(stock_docs.router)
app.include_router(service_tickets.router)
app.include_router(part_requests.router)
app.include_router(equipment_custody.router)
app.include_router(attachments.router)
app.include_router(quotes.router)
app.include_router(sales_receipts.router)
app.include_router(sales_orders.router)
app.include_router(purchase_orders.router)
app.include_router(purchase_receipts.router)
app.include_router(purchase_returns.router)
app.include_router(supplier_debts.router)
app.include_router(sales_returns.router)
from .web.repair_inspection import public_router as repair_quote_public  # noqa: E402
app.include_router(repair_quote_public)  # /bg/<mã>: link báo giá sửa cho khách, không đăng nhập
from .web.bao_gia_gop import public_router as repair_quote_group_public  # noqa: E402
app.include_router(repair_quote_group_public)  # /bgg/<mã>: link báo giá gộp nhiều máy, không đăng nhập
from .web.contract_quotes import public_router as contract_quote_public  # noqa: E402
app.include_router(contract_quote_public)  # /bgh/<mã>: link báo giá hợp đồng cho khách, không đăng nhập
from .web.quick_quotes import public_router as quick_quote_public  # noqa: E402
app.include_router(quick_quote_public)  # /hg/<mã>: link báo giá nhanh (Hỏi giá sửa) cho khách, không đăng nhập
from .web.zalo_hop_thu import public_router as zalo_file_public  # noqa: E402
app.include_router(zalo_file_public)  # /zt/<mã>/<chữ ký>: ảnh/PDF đã gửi khách qua Zalo Bot, không đăng nhập
from .web.danh_gia import public_router as review_public  # noqa: E402
app.include_router(review_public)  # /danh-gia: nút đánh giá Google trong tin ZNS hỏi thăm, không đăng nhập
app.include_router(web.router)
app.mount("/static", web.static, name="static")
app.add_exception_handler(web.LoginRequired, web.login_required_handler)
app.add_exception_handler(web.PasswordChangeRequired,web.password_change_handler)
app.add_exception_handler(StarletteHTTPException,web.get_on_post_url)


@app.exception_handler(BusinessError)
async def business_error(request: Request, exc: BusinessError):
    # Trang web hiện trang lỗi tiếng Việt; API trả JSON cho app gọi vào.
    if getattr(request.state, "web", False):
        return await web.web_error_page(request, exc)
    return await business_error_handler(request, exc)


@app.on_event("startup")
def start_push():
    from .config import get_settings
    if get_settings().push_loop:
        from . import web_push, attendance_auto, dispatch_alerts, morning_report, debt_reminder
        web_push.start()
        attendance_auto.start()
        dispatch_alerts.start()
        morning_report.start()
        debt_reminder.start()
        from . import zns_tu_gui
        zns_tu_gui.start()


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    # Service worker phải nằm ở gốc để nhận thông báo cho mọi trang.
    from fastapi.responses import FileResponse
    from pathlib import Path
    return FileResponse(Path(__file__).parent / "web" / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/zalo_verifier{code}.html", include_in_schema=False)
def zalo_verifier(code: str, session: Session = Depends(get_session)):
    # Zalo OA (11/12/2026): file xác thực domain cho app Zalo for Developers; mã do giám đốc dán ở trang Zalo OA.
    from fastapi.responses import HTMLResponse, PlainTextResponse
    from .models import ZaloOaConfig
    cfg = session.get(ZaloOaConfig, 1)
    if cfg is None or not cfg.verify_code or code != cfg.verify_code:
        return PlainTextResponse("Không tìm thấy", status_code=404)
    return HTMLResponse(f'<!doctype html><html><head><meta name="zalo-platform-site-verification" content="{cfg.verify_code}" /></head>'
                        f'<body>There Is No Limit To What You Can Accomplish Using Zalo!</body></html>')


@app.get("/health", tags=["Hệ thống"])
def health(session: Session = Depends(get_session)):
    session.execute(text("select 1"))
    return {"ok": True}
