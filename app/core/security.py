import asyncio
import jwt
import bcrypt
from datetime import datetime, timedelta, timezone
from app.core.config import settings

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verifies a plain text password against the stored bcrypt hash using native bcrypt.
    """
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8")
        )
    except Exception:
        return False

def get_password_hash(password: str) -> str:
    """
    Generates a bcrypt hash from a plain text password using native bcrypt.
    """
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")

async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """bcrypt is CPU-bound; run it off the event loop so logins don't stall other requests."""
    return await asyncio.to_thread(verify_password, plain_password, hashed_password)

async def get_password_hash_async(password: str) -> str:
    """bcrypt is CPU-bound; run it off the event loop so logins don't stall other requests."""
    return await asyncio.to_thread(get_password_hash, password)

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """
    Generates a JWT access token containing standard claims and custom shop data.
    """
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    return encoded_jwt
