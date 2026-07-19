import jwt
import uuid
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import settings
from app.models import Staff

# Initialize security bearer scheme
security_scheme = HTTPBearer()

async def get_current_staff(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db)
) -> Staff:
    """
    Dependency that extracts the JWT from the Authorization Bearer header,
    validates the signature and expiration, and fetches the associated Staff member.
    """
    token = credentials.credentials
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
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

    # Retrieve staff details from database
    staff = await db.get(Staff, staff_uuid)
    if staff is None:
        raise credentials_exception
        
    return staff
