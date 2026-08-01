from app.main import app

print("==========================================================================")
print(" COMPLETE UNFILTERED LIST OF REGISTERED FASTAPI ROUTES (app.openapi())     ")
print("==========================================================================")

openapi_schema = app.openapi()
paths = openapi_schema.get("paths", {})

count = 0
for path, methods in sorted(paths.items()):
    for method, details in sorted(methods.items()):
        count += 1
        summary = details.get("summary", details.get("operationId", ""))
        print(f"{count:02d}. [{method.upper()}] {path} -> summary='{summary}'")
