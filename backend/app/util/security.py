"""本地工具用的口令哈希与签名令牌（零第三方依赖）。

不使用 JWT 库：这里只需要「谁、什么角色、何时过期」三个字段，
HMAC-SHA256 足够，且避免为一个内网工具引入额外依赖与配置。
令牌只放在前端 sessionStorage，关闭标签页即失效；服务端仍校验签名与过期时间。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Dict, Optional

ITERATIONS = 200_000
TOKEN_TTL_SECONDS = 8 * 60 * 60


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    """生成 ``pbkdf2_sha256$iterations$salt$hash`` 格式的口令串。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64e(salt)}${_b64e(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """校验口令；格式异常或哈希不匹配一律返回 False。"""
    try:
        scheme, iters, salt, digest = encoded.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _b64d(salt), int(iters)
        )
        return hmac.compare_digest(actual, _b64d(digest))
    except (ValueError, TypeError):
        return False


def password_fingerprint(encoded: str) -> str:
    """口令哈希的短指纹，写进令牌用来让改密后的旧令牌立即失效。

    Args:
        encoded: ``hash_password`` 产出的口令串。

    Returns:
        16 位十六进制指纹。
    """
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


#: 常见弱口令（小写比较）。不追求覆盖全量字典，只挡「一眼就能猜到」的那些。
WEAK_PASSWORDS = frozenset({
    "12345678", "123456789", "1234567890", "password", "password1", "password123",
    "passw0rd", "qwertyui", "qwerty123", "abc12345", "admin123", "admin1234",
    "admin@123", "root1234", "1qaz2wsx", "iloveyou", "letmein1", "welcome1",
})

MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 128


def password_problem(password: str, username: Optional[str] = None) -> Optional[str]:
    """检查口令强度，返回问题描述；合规返回 None。

    只挡四类：太短/太长、与账号相同、字符种类单一（纯数字/纯字母）、
    以及常见弱口令。不强制大小写+符号混排 —— 那会把用户推向 ``Password1!``
    这类可预测写法，反而降低实际强度。

    Args:
        password: 明文口令。
        username: 所属账号；给定时额外校验「口令不能与账号相同」。

    Returns:
        问题描述（可直接回给前端），或 None。
    """
    text = password or ""
    if len(text) < MIN_PASSWORD_LEN:
        return f"密码至少 {MIN_PASSWORD_LEN} 位"
    if len(text) > MAX_PASSWORD_LEN:
        return f"密码最长 {MAX_PASSWORD_LEN} 位"
    if username and text.lower() == username.strip().lower():
        return "密码不能与账号相同"
    if text.lower() in WEAK_PASSWORDS:
        return "该密码过于常见，请换一个"
    kinds = sum((
        any(c.islower() for c in text),
        any(c.isupper() for c in text),
        any(c.isdigit() for c in text),
        any(not c.isalnum() for c in text),
    ))
    if kinds < 2:
        return "密码需包含大小写字母、数字、符号中的至少两类"
    return None


def make_token(claims: Dict[str, Any], secret: str, ttl: int = TOKEN_TTL_SECONDS) -> str:
    """签发短时令牌。"""
    payload = dict(claims)
    payload["exp"] = int(time.time()) + ttl
    body = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64e(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    return body + "." + sig


def decode_token(token: str, secret: str) -> Optional[Dict[str, Any]]:
    """验签并解析令牌；过期或签名不符返回 None。"""
    try:
        body, sig = token.split(".", 1)
        expected = _b64e(
            hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64d(body))
        if not isinstance(payload, dict) or int(payload.get("exp", 0)) <= int(time.time()):
            return None
        return payload
    except (ValueError, TypeError, KeyError):
        return None
