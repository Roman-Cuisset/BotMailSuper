"""
Crypto Utilities
Handles password encryption and decryption for multi-account support
"""
import base64
from functools import lru_cache
import os
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from dotenv import load_dotenv

load_dotenv("secrets.env")

_STATIC_SALT = b"telegram_mail_bot_static_salt"


@lru_cache(maxsize=4)
def _derive_fernet(secret_key: str) -> Fernet:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_STATIC_SALT,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret_key.encode()))
    return Fernet(key)


def get_fernet():
    """
    Derive a Fernet key from the SECRET_KEY.
    Cached per SECRET_KEY value to avoid repeated PBKDF2 derivation overhead.
    """
    secret_key = os.getenv("SECRET_KEY")
    if not secret_key:
        raise ValueError("SECRET_KEY must be set in secrets.env")
    return _derive_fernet(secret_key)


def encrypt_password(password):
    """Encrypt a password string"""
    if not password:
        return None
    return get_fernet().encrypt(password.encode()).decode()


def decrypt_password(encrypted_password):
    """Decrypt a password string"""
    if not encrypted_password:
        return None
    return get_fernet().decrypt(encrypted_password.encode()).decode()
