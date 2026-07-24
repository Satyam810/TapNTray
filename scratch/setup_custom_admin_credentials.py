import asyncio
import sys
import json
import secrets
import pyotp
import qrcode
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select

from app.core.config import settings
from app.core.security import get_password_hash
from app.models import AdminUser

async def setup_admin():
    sys.stdout.reconfigure(encoding='utf-8')
    print("=" * 65)
    print(" TAP N TRAY -- SUPER ADMIN SECURITY & 2FA SETUP WIZARD")
    print("=" * 65)
    print("Configuring Super Admin Account with Bcrypt & TOTP 2FA...\n")

    username = "admin"
    
    # Allow interactive input if run from terminal
    if sys.stdin.isatty():
        in_pass = input("Enter new Super Admin Password (press Enter to keep default): ").strip()
        password = in_pass if in_pass else "Admin@TapNTray2026"
        
        in_pin = input("Enter new 6-digit Master PIN (press Enter to keep default): ").strip()
        master_pin = in_pin if in_pin else "810810"

        in_phone = input("Enter Admin Phone Number for WhatsApp alerts [e.g. +91XXXXXXXXXX]: ").strip()
        admin_phone = in_phone if in_phone else "+917842832369"
    else:
        password = "Admin@TapNTray2026"
        master_pin = "810810"
        admin_phone = "+917842832369"

    print(f"Username:     {username}")
    print(f"Admin Phone:  {admin_phone}\n")

    print("[1/3] Generating Bcrypt hashes for password & Master Security PIN...")
    password_hash = get_password_hash(password)
    master_pin_hash = get_password_hash(master_pin)

    print("[2/3] Generating TOTP 2FA secret key & single-use emergency recovery codes...")
    totp_secret = pyotp.random_base32()
    totp = pyotp.TOTP(totp_secret)
    otpauth_uri = totp.provisioning_uri(name=f"{username}@tapntray.com", issuer_name="Tap N Tray Super Admin")

    # Generate 3 single-use recovery codes
    raw_recovery_codes = [secrets.token_hex(4).upper() for _ in range(3)]
    hashed_recovery_codes = [get_password_hash(c) for c in raw_recovery_codes]

    print("[3/3] Saving Super Admin account to Neon PostgreSQL database...")
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as db:
        # Create tables if not present
        from app.models.base import Base
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        stmt = select(AdminUser).where(AdminUser.username == username)
        admin = (await db.execute(stmt)).scalar_one_or_none()

        if admin:
            admin.password_hash = password_hash
            admin.master_pin_hash = master_pin_hash
            admin.totp_secret = totp_secret
            admin.recovery_codes_hash = json.dumps(hashed_recovery_codes)
            admin.admin_phone = admin_phone
            print(f"SUCCESS: Existing admin user '{username}' updated in database.")
        else:
            admin = AdminUser(
                username=username,
                password_hash=password_hash,
                master_pin_hash=master_pin_hash,
                totp_secret=totp_secret,
                recovery_codes_hash=json.dumps(hashed_recovery_codes),
                admin_phone=admin_phone,
                role="super_admin"
            )
            db.add(admin)
            print(f"SUCCESS: New Super Admin user '{username}' created in database.")

        await db.commit()

    print("\n" + "=" * 65)
    print(" SCAN THIS QR CODE IN GOOGLE AUTHENTICATOR / AUTHY APP")
    print("=" * 65)
    
    # Render ASCII QR Code in terminal
    qr = qrcode.QRCode(version=1, box_size=1, border=2)
    qr.add_data(otpauth_uri)
    qr.make(fit=True)
    qr.print_ascii(invert=True)

    print("\n" + "-" * 65)
    print(f"  TOTP Secret Key (Manual Entry):  {totp_secret}")
    print(f"  OTPAuth URI:                    {otpauth_uri}")
    print("-" * 65)
    print("\n EMERGENCY RECOVERY CODES (SHOWN ONLY ONCE -- SAVE THEM SAFELY!):")
    for idx, code in enumerate(raw_recovery_codes, 1):
        print(f"   Code #{idx}: {code}")
    print("-" * 65)
    print(f"  Current 6-Digit Live TOTP Code:    {totp.now()}")
    print("=" * 65)
    print(" SETUP COMPLETE! Super Admin security is active.")

if __name__ == "__main__":
    asyncio.run(setup_admin())
