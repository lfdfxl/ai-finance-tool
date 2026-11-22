"""厂商密钥加密工具测试：往返、随机性、篡改检测、密钥变更。"""

from __future__ import annotations

from app.util.secretbox import decrypt_secret, encrypt_secret, mask_secret

KEY = "test-secret-key-for-unit-test"


class TestSecretBox:
    def test_roundtrip(self) -> None:
        plain = "sk-abcdef1234567890"
        enc = encrypt_secret(plain, KEY)
        assert enc != plain
        assert enc.startswith("v1$")
        assert decrypt_secret(enc, KEY) == plain

    def test_same_plaintext_different_cipher(self) -> None:
        a = encrypt_secret("sk-same", KEY)
        b = encrypt_secret("sk-same", KEY)
        assert a != b, "每次加密应使用新 nonce，避免密文可比对"

    def test_wrong_key_returns_none(self) -> None:
        enc = encrypt_secret("sk-secret", KEY)
        assert decrypt_secret(enc, "another-key") is None

    def test_tampered_cipher_detected(self) -> None:
        enc = encrypt_secret("sk-secret", KEY)
        parts = enc.split("$")
        cipher = parts[2]
        parts[2] = ("A" if cipher[0] != "A" else "B") + cipher[1:]
        assert decrypt_secret("$".join(parts), KEY) is None

    def test_empty_values(self) -> None:
        assert encrypt_secret("", KEY) == ""
        assert decrypt_secret("", KEY) == ""

    def test_garbage_input_returns_none(self) -> None:
        assert decrypt_secret("not-a-valid-format", KEY) is None
        assert decrypt_secret("v2$a$b$c", KEY) is None

    def test_mask_keeps_last_four(self) -> None:
        assert mask_secret("sk-1234567890abcd") == "••••abcd"
        assert mask_secret("") == ""
        assert mask_secret("ab") == "••••ab"

    def test_unicode_roundtrip(self) -> None:
        plain = "密钥-中文-🚀"
        assert decrypt_secret(encrypt_secret(plain, KEY), KEY) == plain
