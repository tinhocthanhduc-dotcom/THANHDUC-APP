"""Đăng nhập và phân quyền theo vai trò."""
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_session
from .errors import BusinessError
from .models import User

_hasher = PasswordHasher()
_oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)
# Giám đốc có mọi quyền nghiệp vụ; admin chỉ quản lý tài khoản.
_ALL_BUSINESS = "director"


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise BusinessError("WEAK_PASSWORD", "Mật khẩu phải có ít nhất 10 ký tự.")
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def issue_token(user: User, *, minutes: int | None = None, login_at: int | None = None, csrf: str | None = None) -> str:
    """Phiếu đăng nhập. `lat` = lúc nhập mật khẩu (giữ nguyên khi gia hạn), `cs` = mã chống form giả của phiên web
    (giữ nguyên khi gia hạn để trang đang mở ở tab khác vẫn gửi được)."""
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"tv": user.token_version, "sub": str(user.id), "iat": now,
               "exp": now + timedelta(minutes=s.token_minutes if minutes is None else minutes),
               "lat": int(now.timestamp()) if login_at is None else int(login_at), "cs": csrf or secrets.token_hex(16)}
    return jwt.encode(payload, s.secret_key, algorithm="HS256")


def web_token_minutes() -> int:
    return get_settings().web_idle_days * 24 * 60


def reissue(payload: dict, csrf: str, minutes: int | None = None) -> str:
    """Ký lại phiếu đã kiểm (cùng người, cùng token_version), giữ lúc đăng nhập và mã chống form giả, hạn mới tính từ bây giờ."""
    s = get_settings()
    now = datetime.now(UTC)
    login_at = payload.get("lat") if type(payload.get("lat")) is int else int(payload.get("iat", now.timestamp()))
    data = {"tv": payload["tv"], "sub": str(payload["sub"]), "iat": now,
            "exp": now + timedelta(minutes=web_token_minutes() if minutes is None else minutes), "lat": login_at, "cs": csrf}
    return jwt.encode(data, s.secret_key, algorithm="HS256")


def current_user(token: str | None = Depends(_oauth2), session: Session = Depends(get_session)) -> User:
    if not token:
        raise BusinessError("UNAUTHENTICATED", "Cần đăng nhập.", status=401)
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise BusinessError("UNAUTHENTICATED", "Phiên đăng nhập không hợp lệ hoặc đã hết hạn.", status=401)
    user = session.get(User, user_id)
    if not user or not user.active or type(payload.get("tv")) is not int or payload["tv"] != user.token_version:
        raise BusinessError("UNAUTHENTICATED", "Tài khoản đã bị khóa.", status=401)
    if user.must_change_password:
        raise BusinessError("PASSWORD_CHANGE_REQUIRED","Phải đổi mật khẩu trước khi tiếp tục.",status=403)
    return user


def has_role(user: User, *roles: str) -> bool:
    if "admin" in roles and "admin" in user.roles:
        return True
    return any(r in user.roles for r in roles) or (_ALL_BUSINESS in user.roles and "admin" not in roles)


def can_see_cost(user: User) -> bool:
    """Giá vốn, giá trị tồn, chi phí vật tư theo giá vốn và lãi: chỉ kế toán và giám đốc (TUẤN 12/12/2026).
    Kho, điều phối, bán hàng, lễ tân, thợ không thấy. Giá nhập NCC trên đơn mua/phiếu nhập không phải giá vốn."""
    return bool(user is not None and user.active and has_role(user, "finance"))


def require(*roles: str):
    def dependency(user: User = Depends(current_user)) -> User:
        if not has_role(user, *roles):
            raise BusinessError("FORBIDDEN", "Tài khoản không có quyền thao tác này.", status=403)
        return user

    return dependency
