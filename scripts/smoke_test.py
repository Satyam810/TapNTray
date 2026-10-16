"""
Read-only smoke test of a running deployment (docs/runbooks/launch.md).

    python scripts/smoke_test.py https://tapntray.onrender.com

Checks /health, /ready, the home page, the legal pages, the admin and vendor login pages, and
that the WhatsApp webhook verify endpoint answers (it must refuse a wrong token with 403).
Needs no secrets and changes nothing. Exit code 0 = all passed, 1 = something failed.
"""
import asyncio
import secrets
import sys
from dataclasses import dataclass

import httpx

LEGAL_PAGES = ("/terms", "/refunds", "/privacy", "/contact")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


async def _get(client: httpx.AsyncClient, path: str, **params) -> httpx.Response | str:
    try:
        return await client.get(path, params=params or None, follow_redirects=True)
    except httpx.HTTPError as err:
        return f"{type(err).__name__}: {err}"


async def run_checks(client: httpx.AsyncClient) -> list[Check]:
    checks: list[Check] = []

    def add(name: str, resp, want: int = 200, contains: str | None = None, json_key=None):
        if isinstance(resp, str):
            checks.append(Check(name, False, resp))
            return
        ok = resp.status_code == want
        detail = f"HTTP {resp.status_code}"
        if ok and contains is not None and contains.lower() not in resp.text.lower():
            ok, detail = False, f"HTTP {resp.status_code}, page lacks {contains!r}"
        if ok and json_key is not None:
            key, value = json_key
            try:
                got = resp.json().get(key)
            except ValueError:
                got = None
            if got != value:
                ok, detail = False, f"HTTP {resp.status_code}, {key}={got!r}"
        if not ok and resp.status_code == 503 and resp.headers.get("content-type", "").startswith("application/json"):
            detail += f" {resp.text[:200]}"
        checks.append(Check(name, ok, detail))

    add("health", await _get(client, "/health"), json_key=("status", "ok"))
    add("ready (database + migrations)", await _get(client, "/ready"), json_key=("status", "ready"))
    add("home page", await _get(client, "/"), contains="Tap N Tray")
    for path in LEGAL_PAGES:
        add(f"legal page {path}", await _get(client, path), contains="<h1")
    add("admin login page", await _get(client, "/admin.html"), contains='id="login"')
    add("vendor login page", await _get(client, "/dashboard.html"), contains='id="login"')
    # A random token: the endpoint must exist and refuse it. The real token is never needed here.
    add("WhatsApp webhook verify (refuses a wrong token)",
        await _get(client, "/webhook/whatsapp", **{"hub.mode": "subscribe", "hub.verify_token": secrets.token_hex(8),
                                                   "hub.challenge": "smoke"}), want=403)
    return checks


async def main(base_url: str) -> int:
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=30.0) as client:
        checks = await run_checks(client)
    for c in checks:
        print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}  ({c.detail})")
    failed = [c for c in checks if not c.ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].startswith(("http://", "https://")):
        print("usage: python scripts/smoke_test.py BASE_URL   (e.g. https://tapntray.onrender.com)")
        sys.exit(2)
    sys.exit(asyncio.run(main(sys.argv[1])))
