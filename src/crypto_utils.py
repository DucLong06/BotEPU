"""Replicate EPU portal's client-side AES password encryption.

The portal uses CryptoJS AES-CBC with PBKDF2 key derivation:
- IV: e84ad660c4721ae0e84ad660c4721ae0 (hex)
- Salt: "CryptographyPMT-EMS" (UTF-8 bytes)
- Key: PBKDF2(private_key, salt, iterations=1000, keySize=16 bytes)
- Mode: AES-CBC, PKCS7 padding
- Output: Base64-encoded ciphertext
"""

import base64
import hashlib
import hmac

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

_IV = bytes.fromhex("e84ad660c4721ae0e84ad660c4721ae0")
_SALT = b"CryptographyPMT-EMS"
_ITERATIONS = 1000
_KEY_SIZE = 16  # 128 bits


def encrypt_password(password: str, private_key: str) -> str:
    """Encrypt password matching portal's EncryptData() JS function.

    Args:
        password: Plain text password
        private_key: Student-specific key from GetPrivateKey AJAX call

    Returns:
        Base64-encoded AES ciphertext
    """
    # Derive key using PBKDF2 with HMAC-SHA1 (matching CryptoJS.PBKDF2)
    key = hashlib.pbkdf2_hmac(
        "sha1",
        private_key.encode("utf-8"),
        _SALT,
        _ITERATIONS,
        dklen=_KEY_SIZE,
    )

    # Encrypt with AES-CBC
    cipher = AES.new(key, AES.MODE_CBC, iv=_IV)
    padded = pad(password.encode("utf-8"), AES.block_size)
    ciphertext = cipher.encrypt(padded)

    return base64.b64encode(ciphertext).decode("utf-8")


def md5_hash(text: str) -> str:
    """MD5 hash matching portal's MD5() JS function."""
    return hashlib.md5(text.encode("utf-8")).hexdigest()
