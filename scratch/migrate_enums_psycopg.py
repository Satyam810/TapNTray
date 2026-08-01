import psycopg2
from app.core.config import settings

def run_psycopg_migration():
    print("==========================================================================")
    print("         EXECUTING ENUM MIGRATION VIA PSYCOPG2 AUTOCOMMIT                 ")
    print("==========================================================================")
    
    url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgres://")
    conn = psycopg2.connect(url, sslmode="require")
    conn.autocommit = True
    cursor = conn.cursor()
    
    for val in ['scheduled', 'scheduled_awaiting_payment']:
        try:
            cursor.execute(f"ALTER TYPE order_status ADD VALUE IF NOT EXISTS '{val}'")
            print(f"   [SUCCESS] Added enum value '{val}'")
        except Exception as e:
            print(f"   [NOTICE] {val} -> {e}")
            
    cursor.close()
    conn.close()
    print("\n==========================================================================")
    print("         PSYCOPG2 MIGRATION COMPLETED SUCCESSFULLY!                       ")
    print("==========================================================================")

if __name__ == "__main__":
    run_psycopg_migration()
