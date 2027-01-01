"""用户认证与 JWT 鉴权模块（阶段 4：bcrypt 加盐哈希 + PyJWT 无状态通行证）。

核心职责：
1. hash_password / verify_password：使用 bcrypt 安全加密与校验密码，绝不存明文
2. create_access_token / decode_access_token：签发与验签 HS256 JWT
3. get_current_user：FastAPI 依赖注入门禁，从 Authorization: Bearer <token> 还原当前登录用户
"""

from datetime import datetime, timedelta, timezone
import os
import re
import secrets

import anyio
import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt

import db

JWT_ALGORITHM = "HS256"
DEFAULT_EXPIRE_HOURS = 168  # 默认 7 天有效期
USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9_\u4e00-\u9fff]{3,24}$")

# 如果未在 .env 配置 JWT_SECRET_KEY，生成进程内临时随机密钥（绝不硬编码弱口令）
_EPHEMERAL_SECRET = secrets.token_urlsafe(32)
_WARNED_NO_SECRET = False

# auto_error=False 让我们自己返回更友好的中文 401 提示
_bearer_scheme = HTTPBearer(auto_error=False)


def _get_jwt_secret() -> str:
    """读取 JWT 签名密钥；未配置时退回进程级随机密钥并打印提醒。"""
    global _WARNED_NO_SECRET
    secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if secret and "请替换" not in secret:
        return secret

    if not _WARNED_NO_SECRET:
        print(
            "[auth 警告] 未配置有效的 JWT_SECRET_KEY，当前使用进程临时随机密钥（重启后登录态会失效）。"
        )
        _WARNED_NO_SECRET = True
    return _EPHEMERAL_SECRET


def _get_expire_hours() -> int:
    """读取 JWT 有效期（小时），配置异常时回退到 168 小时（7 天）。"""
    raw = os.getenv("JWT_EXPIRE_HOURS", str(DEFAULT_EXPIRE_HOURS)).strip()
    try:
        hours = int(raw)
        return max(1, hours)
    except ValueError:
        return DEFAULT_EXPIRE_HOURS


REGISTRATION_CLOSED = "当前站点已关闭注册，请使用已有账号登录"


def registration_mode() -> str:
    """缺省保持原开放模式。未知配置或邀请密钥不可用时仅允许已有账号登录。"""
    mode = os.getenv("REGISTRATION_MODE", "open").strip().lower()
    if mode == "open":
        return mode
    if mode not in {"single", "invite"}:
        return "closed"
    code = os.getenv("REGISTRATION_INVITE_CODE", "").strip()
    if not 16 <= len(code) <= 128 or "请替换" in code or code == os.getenv("JWT_SECRET_KEY", "").strip():
        return "closed"
    if mode == "single" and db.has_users():
        return "closed"
    return mode


def authorize_registration(invite_code: str) -> bool:
    """校验通过后返回是否必须为首个账号。单账号模式最终由数据库在同一事务裁决。"""
    mode = registration_mode()
    if mode == "closed":
        raise HTTPException(status_code=403, detail=REGISTRATION_CLOSED)
    if mode == "open":
        return False
    expected = os.environ["REGISTRATION_INVITE_CODE"].strip().encode("utf-8")
    if not secrets.compare_digest(invite_code.strip().encode("utf-8"), expected):
        raise HTTPException(status_code=403, detail="邀请码无效，请核对后重试")
    return mode == "single"


def validate_username(username: str) -> str:
    """规范化并校验用户名：3~24 位字母、数字、下划线或中文，统一转小写。"""
    cleaned = username.strip()
    if not USERNAME_PATTERN.match(cleaned):
        raise ValueError("用户名需为 3~24 位字母、数字、下划线或中文，且不能包含空格")
    return cleaned.lower()


def validate_password(password: str) -> str:
    """校验密码基本长度（bcrypt 内部上限 72 字节，防止超长异常）。"""
    if len(password) < 6:
        raise ValueError("密码长度至少需要 6 位")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("密码过长（请控制在 72 字节以内）")
    return password


def hash_password(plain_password: str) -> str:
    """用 bcrypt 生成带随机盐的单向密码哈希。"""
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """安全比对明文密码与数据库中的 bcrypt 哈希。"""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except ValueError:
        return False


def create_access_token(user_id: str, username: str) -> str:
    """为已认证用户签发 JWT 通行证。"""
    now = datetime.now(timezone.utc)
    expire_at = now + timedelta(hours=_get_expire_hours())
    payload = {
        "sub": user_id,
        "username": username,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """验证 JWT 签名与有效期，失败统一抛出 401 Unauthorized。"""
    try:
        return jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证已过期，请重新登录",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证无效，请重新登录",
        )


async def verify_upload_user(request):
    """上传表单解析前走与普通接口相同的登录检查。数据库读取不占用事件循环。"""
    credentials = await _bearer_scheme(request)
    await anyio.to_thread.run_sync(get_current_user, credentials)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> dict:
    """FastAPI 路由门禁依赖：校验 Bearer Token 并返回当前用户公开信息。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录后再访问",
        )

    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证缺少用户标识",
        )

    user = db.get_user_by_id(str(user_id))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或已失效，请重新登录",
        )
    return user
