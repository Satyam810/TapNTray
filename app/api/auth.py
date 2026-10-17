from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models import Staff
from app.core.security import verify_password_async, create_access_token
from app.core.rate_limiter import enforce_and_record_login_attempt, clear_login_attempt
from app.schemas.auth import LoginRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])

@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """
    Endpoint that validates username and password, then returns a JWT
    containing staff_id and shop_id claims expiring in 24 hours.
    Includes persistent DB-backed lockout protection per IP address and per username.
    """
    client_ip = request.client.host if request.client else "unknown"
    attempts = await enforce_and_record_login_attempt(
        db=db,
        client_ip=client_ip,
        username=payload.username,
        endpoint="/auth/login",
        action_name="staff login",
        max_attempts=5,
        window_minutes=15
    )

    # Query staff by username
    stmt = select(Staff).where(Staff.username == payload.username)
    staff = (await db.execute(stmt)).scalar_one_or_none()

    # A disabled login gets the same answer as a wrong password
    if not staff or not staff.is_active or not await verify_password_async(payload.password, staff.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password"
        )

    # Successful login: drop this attempt so only failures count toward the lockout
    await clear_login_attempt(db, attempts)

    token_data = {
        "staff_id": str(staff.id),
        "shop_id": str(staff.shop_id)
    }

    token = create_access_token(token_data)
    return TokenResponse(access_token=token, token_type="bearer")
