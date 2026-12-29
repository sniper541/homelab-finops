"""Password hashing for FinOps-managed credentials."""

from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.profiles import RFC_9106_LOW_MEMORY

# Bound Argon2 memory across enrollment and login in the same API process.
PASSWORD_SLOT = BoundedSemaphore(1)

_hasher = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)


def hash_password(password: str) -> str:
    """Create a salted Argon2id hash for storage."""
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify an Argon2id hash loaded from FinOps credential storage."""
    if not stored_hash.startswith("$argon2id$"):
        return False
    try:
        return _hasher.verify(stored_hash, password)
    except (InvalidHashError, VerificationError):
        return False
