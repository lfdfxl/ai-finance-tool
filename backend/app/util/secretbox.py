"""AI 厂商密钥的本地可逆加密（仅标准库，零第三方依赖）。

为什么需要它:
    管理后台要让管理员填 API Key，就必须能"存下来并取出来用"。明文入库意味着
    数据库文件（或备份、误传的 .db）一泄露，密钥就外泄；而密钥本身又必须可逆
    （调用厂商时要还原明文）。因此用 AUTH_SECRET_KEY 派生密钥做对称加解密。

实现:
    - 派生：``derived = HMAC-SHA256(AUTH_SECRET_KEY, "affin-ai-key-v1")``；
    - 加密：随机 16 字节 nonce；keystream = HMAC(derived, nonce||counter) 拼接；
      密文 = 明文 XOR keystream（CTR 风格，逐字节安全，不需分组填充）；
    - 完整性：``tag = HMAC(derived, nonce||cipher)[:16]``，解密前校验，
      密文被改动或 AUTH_SECRET_KEY 变更都能立刻发现（返回 None 而非乱码）。

局限（写清避免误解）:
    这不是 AES-GCM，而是"同一密钥体系内的对称混淆"。它能挡住"拿到 .db 文件"
    这一最常见泄露路径；但如果攻击者同时拿到数据库和 .env，仍可解密。
    内网工具取这个平衡：不引入 cryptography 依赖，也不把密钥裸存。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets as _secrets
from typing import Optional

_PREFIX = "v1"
_CONTEXT = b"affin-ai-key-v1"
_TAG_LEN = 16


def _b64e(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _derive(secret_key: str) -> bytes:
    """从应用密钥派生对称密钥（不作为口令哈希使用，所以单次 HMAC 足够）。"""
    return hmac.new(secret_key.encode("utf-8"), _CONTEXT, hashlib.sha256).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str, secret_key: str) -> str:
    """加密一段明文，返回 ``v1$nonce$cipher$tag``（均为 urlsafe-base64）。

    空明文返回空串，方便表达"未填写密钥"。
    """
    if not plaintext:
        return ""
    key = _derive(secret_key)
    nonce = _secrets.token_bytes(16)
    data = plaintext.encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(data, _keystream(key, nonce, len(data))))
    tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:_TAG_LEN]
    return f"{_PREFIX}${_b64e(nonce)}${_b64e(cipher)}${_b64e(tag)}"


def decrypt_secret(encoded: str, secret_key: str) -> Optional[str]:
    """解密；格式不符、校验失败或密钥已变更时返回 None（不抛异常）。"""
    if not encoded:
        return ""
    try:
        prefix, nonce_s, cipher_s, tag_s = encoded.split("$")
        if prefix != _PREFIX:
            return None
        key = _derive(secret_key)
        nonce = _b64d(nonce_s)
        cipher = _b64d(cipher_s)
        tag = _b64d(tag_s)
        expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:_TAG_LEN]
        if not hmac.compare_digest(tag, expected):
            return None
        data = bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))
        return data.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def mask_secret(plaintext: str) -> str:
    """生成界面回显用的末四位提示，例如 ``••••a1b2``。"""
    if not plaintext:
        return ""
    tail = plaintext[-4:]
    return "••••" + tail
