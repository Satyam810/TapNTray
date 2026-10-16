from pydantic import BaseModel, Field

class AdminLoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str = Field(..., description="6-digit TOTP code from Google Authenticator or single-use recovery code")

class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class VerifyPinRequest(BaseModel):
    master_pin: str = Field(..., min_length=4, max_length=10)
    totp_code: str | None = None

class CreateAdminAccountRequest(BaseModel):
    username: str
    password: str
    master_pin: str
    admin_phone: str | None = None
    auth_master_pin: str
    auth_totp_code: str
