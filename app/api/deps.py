import jwt
import uuid
from fastapi import Depends, HTTPException, status, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from app.core.database import get_db
from app.core.config import settings
from app.models import Staff, AdminUser

# Initialize security bearer scheme (auto_error=False to allow query fallback)
security_scheme = HTTPBearer(auto_error=False)

async def get_current_staff(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    token_query: Optional[str] = Query(None, alias="token"),
    db: AsyncSession = Depends(get_db)
) -> Staff:
    """
    Dependency that extracts the JWT from either the Authorization Bearer header or the query parameter,
    validates the signature and expiration, and fetches the associated Staff member.
    """
    token = None
    if credentials:
        token = credentials.credentials
    elif token_query:
        token = token_query

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    if not token:
        raise credentials_exception
    
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM]
        )
        staff_id: str = payload.get("staff_id")
        if staff_id is None:
            raise credentials_exception
    except jwt.InvalidTokenError:
        raise credentials_exception

    try:
        staff_uuid = uuid.UUID(staff_id)
    except ValueError:
        raise credentials_exception

    # Read the row every request: a login the admin disabled stops working at once, even with a valid token
    staff = await db.get(Staff, staff_uuid)
    if staff is None or not staff.is_active:
        raise credentials_exception
        
    return staff

async def get_optional_staff(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    token_query: Optional[str] = Query(None, alias="token"),
    db: AsyncSession = Depends(get_db)
) -> Optional[Staff]:
    """
    Like get_current_staff, but returns None instead of raising when the request carries
    no valid staff token. Used by routes that also accept another proof of access.
    """
    if not credentials and not token_query:
        return None
    try:
        return await get_current_staff(credentials=credentials, token_query=token_query, db=db)
    except HTTPException:
        return None

async def get_current_super_admin(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    token_query: Optional[str] = Query(None, alias="token"),
    db: AsyncSession = Depends(get_db)
) -> AdminUser:
    """
    Strict security dependency enforcing Super Admin RBAC role.
    Rejects student, vendor staff, or invalid tokens with 403 Forbidden.
    """
    token = None
    if credentials:
        token = credentials.credentials
    elif token_query:
        token = token_query

    auth_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    forbidden_exception = HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Forbidden: Super Admin access required",
    )

    if not token:
        raise auth_exception

    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM]
        )
        is_admin = payload.get("is_admin", False)
        admin_id: str = payload.get("admin_id")

        if not is_admin or not admin_id:
            raise forbidden_exception
    except jwt.InvalidTokenError:
        raise auth_exception

    try:
        admin_uuid = uuid.UUID(admin_id)
    except ValueError:
        raise forbidden_exception

    admin = await db.get(AdminUser, admin_uuid)
    if admin is None:
        raise forbidden_exception

    return admin
