from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models import Staff
from app.core.security import verify_password, create_access_token
from app.schemas.auth import LoginRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])

@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    """
    Endpoint that validates username and password, then returns a JWT
    containing staff_id and shop_id claims expiring in 24 hours.
    """
    # Query staff by username
    stmt = select(Staff).where(Staff.username == payload.username)
    staff = (await db.execute(stmt)).scalar_one_or_none()
    
    if not staff or not verify_password(payload.password, staff.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password"
        )
        
    token_data = {
        "staff_id": str(staff.id),
        "shop_id": str(staff.shop_id)
    }
    
    token = create_access_token(token_data)
    return TokenResponse(access_token=token, token_type="bearer")
