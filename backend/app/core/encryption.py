"""Encryption utilities for secure token storage."""

import base64
import logging
import os
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

logger = logging.getLogger(__name__)


def get_encryption_key() -> bytes:
    """
    Get or generate the encryption key.
    
    Returns:
        Fernet-compatible encryption key
    """
    key = getattr(settings, 'ENCRYPTION_KEY', None) or os.getenv('ENCRYPTION_KEY')
    
    if key:
        # Ensure key is properly formatted
        if isinstance(key, str):
            # Check if it's a valid Fernet key (32 bytes, base64 encoded = 44 chars)
            if len(key) == 44:
                return key.encode()
            # Otherwise, derive a key from the provided string
            key_bytes = key.encode()
            # Pad or truncate to 32 bytes and base64 encode
            key_bytes = key_bytes[:32].ljust(32, b'\0')
            return base64.urlsafe_b64encode(key_bytes)
    
    # Fallback: use SECRET_KEY to derive encryption key
    secret = settings.SECRET_KEY.encode()
    key_bytes = secret[:32].ljust(32, b'\0')
    return base64.urlsafe_b64encode(key_bytes)


def get_fernet() -> Fernet:
    """Get Fernet instance for encryption/decryption."""
    return Fernet(get_encryption_key())


def encrypt_token(token: str) -> str:
    """
    Encrypt a token for secure storage.
    
    Args:
        token: Plain text token
        
    Returns:
        Encrypted token string (base64 encoded)
    """
    if not token:
        return ""
    
    try:
        fernet = get_fernet()
        encrypted = fernet.encrypt(token.encode())
        return encrypted.decode()
    except Exception as e:
        logger.error(f"Failed to encrypt token: {e}")
        raise ValueError("Token encryption failed")


def decrypt_token(encrypted_token: str) -> str:
    """
    Decrypt a stored token.
    
    Args:
        encrypted_token: Encrypted token string
        
    Returns:
        Decrypted plain text token
    """
    if not encrypted_token:
        return ""
    
    try:
        fernet = get_fernet()
        decrypted = fernet.decrypt(encrypted_token.encode())
        return decrypted.decode()
    except InvalidToken:
        logger.error("Invalid token - decryption failed (possibly wrong key)")
        raise ValueError("Token decryption failed - invalid token")
    except Exception as e:
        logger.error(f"Failed to decrypt token: {e}")
        raise ValueError("Token decryption failed")


def generate_encryption_key() -> str:
    """
    Generate a new Fernet encryption key.
    
    Use this to generate ENCRYPTION_KEY for .env file.
    
    Returns:
        Base64 encoded Fernet key
    """
    return Fernet.generate_key().decode()

