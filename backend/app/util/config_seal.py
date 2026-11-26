"""配置导出的口令封装（PBKDF2 + HMAC-CTR，仅标准库）。

为什么单独一套:
    ``secretbox`` 的密钥来自 ``AUTH_SECRET_KEY``，而配置文件要跨机器恢复——
    新机器的 ``AUTH_SECRET_KEY`` 不同，密文就解不开。因此导出时改用**管理员自定口令**：
    口令不落盘，只随文件带走，恢复时再输入。

安全边界:
    - PBKDF2-HMAC-SHA256，20 万次迭代 + 16 字节随机盐，抵御离线暴力破解；
    - HMAC-CTR 生成密钥流做异或，末尾 16 字节 HMAC 校验（口令错/文件被改立刻失败）；
    - 这不是 AES-GCM，但同样不依赖第三方库，且实现面极小、易审计。

文件格式::

    affin-config$v1$<salt>$<nonce>$<cipher>$<tag>      # 均为 urlsafe-base64
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets as _secrets
from typing import Any, Dict

_PREFIX = "affin-config"
_VERSION = "v1"
_SALT_LEN = 16
_NONCE_LEN = 16
_TAG_LEN = 16
_ITERATIONS = 200_000


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _derive(passphrase: str, salt: bytes) -> bytes:
    """PBKDF2 派生 32 字节密钥。"""
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, _ITERATIONS, dklen=32)


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def seal(payload: Dict[str, Any], passphrase: str) -> str:
    """把配置字典封装成带口令的字符串。

    Args:
        payload: 可 JSON 序列化的配置内容。
        passphrase: 管理员口令（不得为空）。

    Returns:
        ``affin-config$v1$...`` 形式的字符串。

    Raises:
        ValueError: 口令为空。
    """
    if not passphrase:
        raise ValueError("缺少导出密码")
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    salt = _secrets.token_bytes(_SALT_LEN)
    nonce = _secrets.token_bytes(_NONCE_LEN)
    key = _derive(passphrase, salt)
    cipher = bytes(a ^ b for a, b in zip(raw, _keystream(key, nonce, len(raw))))
    tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:_TAG_LEN]
    return "$".join((_PREFIX, _VERSION, _b64e(salt), _b64e(nonce), _b64e(cipher), _b64e(tag)))


def unseal(token: str, passphrase: str) -> Dict[str, Any]:
    """解开口令封装的配置。

    Args:
        token: ``seal`` 生成（或写进 JSON 的 ``sealed`` 字段）的字符串。
        passphrase: 导出时使用的口令。

    Returns:
        原始配置字典。

    Raises:
        ValueError: 格式不符、口令错误或内容被篡改。
    """
    parts = (token or "").strip().split("$")
    if len(parts) != 6 or parts[0] != _PREFIX or parts[1] != _VERSION:
        raise ValueError("加密配置格式不正确")
    try:
        salt = _b64d(parts[2])
        nonce = _b64d(parts[3])
        cipher = _b64d(parts[4])
        tag = _b64d(parts[5])
    except (ValueError, TypeError) as exc:
        raise ValueError("加密配置内容损坏") from exc

    key = _derive(passphrase, salt)
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:_TAG_LEN]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("密码错误或配置文件已被修改")
    try:
        raw = bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("配置内容无法解析") from exc
    if not isinstance(data, dict):
        raise ValueError("配置内容结构不正确")
    return data
