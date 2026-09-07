"""敏感字段加解密与脱敏展示。"""
import base64
import hashlib
import hmac

from cryptography.fernet import Fernet

from ..core.config import settings


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.AES_KEY.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_text(text: str | None) -> str | None:
    if not text:
        return None
    return _fernet().encrypt(text.encode("utf-8")).decode("utf-8")


def decrypt_text(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except Exception:
        return None


def digest(text: str | None) -> str | None:
    """证件号等敏感值的查重摘要。

    Fernet 每次加密带随机 IV，同一个证件号两次加密结果不同，无法用密文比较，
    因此另存一份 HMAC-SHA256 摘要：可比较、不可逆，且换密钥即失效。
    """
    if not text:
        return None
    normalized = text.strip().upper()
    if not normalized:
        return None
    return hmac.new(settings.AES_KEY.encode("utf-8"), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_id_card(no: str | None) -> str:
    if not no:
        return ""
    if len(no) >= 10:
        return f"{no[:3]}**********{no[-4:]}"
    return "***"


def mask_phone(phone: str | None) -> str:
    if not phone or len(phone) < 7:
        return phone or ""
    return f"{phone[:3]}****{phone[-4:]}"
