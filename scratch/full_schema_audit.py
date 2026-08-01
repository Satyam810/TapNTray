import asyncio
from sqlalchemy import inspect
from app.core.database import engine
from app.models.base import Base
import app.models  # Import all models

async def full_schema_audit():
    print("==========================================================================")
    print("         FULL DATABASE SCHEMA AUDIT AGAINST PRODUCTION POSTGRESQL         ")
    print("==========================================================================")
    
    async with engine.begin() as conn:
        def check(sync_conn):
            inspector = inspect(sync_conn)
            missing = []
            
            for mapper in Base.registry.mappers:
                model_cls = mapper.class_
                table_name = model_cls.__tablename__
                
                if not inspector.has_table(table_name):
                    missing.append((table_name, "TABLE MISSING", []))
                    continue
                    
                db_cols = {c["name"] for c in inspector.get_columns(table_name)}
                model_cols = {c.name for c in mapper.columns}
                
                diff = model_cols - db_cols
                if diff:
                    missing.append((table_name, "COLUMNS MISSING", list(diff)))
                else:
                    print(f"  [OK] Table '{table_name}' is fully up to date ({len(model_cols)} columns)")
                    
            return missing

        missing = await conn.run_sync(check)
        
        print("\n==========================================================================")
        if not missing:
            print("         ALL TABLES AND COLUMNS ARE 100% IN SYNC WITH MODELS!            ")
        else:
            print(f"         FOUND {len(missing)} DISCREPANCIES IN PRODUCTION DATABASE:         ")
            for table_name, kind, details in missing:
                print(f"  * {table_name}: {kind} -> {details}")
        print("==========================================================================")

if __name__ == "__main__":
    asyncio.run(full_schema_audit())
