"""
Public website (v5, docs/design/site-v5/DESIGN-SPEC.md): home, how it works, the shop list
(/shops), the page for shop owners with the lead form (/for-shops), the shop login (/shop-login),
legal pages, robots.txt, sitemap.xml.

- Server-rendered with Jinja2 (autoescape on). Motion is CSS keyframes only (and off with
  prefers-reduced-motion); one same-origin script (static/site/js/site.js) runs the shop filters,
  the lead form's thank-you state and the shop login. The CSP allows only this site's own files:
  no inline scripts or styles, no third-party hosts.
- Shops, areas, open or closed, the next pickup time and how full it is come from the database
  (app/site/shops.py). When it can't be read, the shop sections show an empty state.
- The lead form is a plain HTML POST (urlencoded, read here without a multipart parser); with
  "Accept: application/json" (the page's script) it answers in JSON instead of a redirect. Spam:
  a hidden "website" field (filled = a bot: answered like success, nothing stored) and a limit of
  LEAD_RATE_LIMIT_PER_HOUR per IP in the database (app/core/rate_limiter.py).
- /shop-login posts to the existing staff login (POST /auth/login) and opens /dashboard.html with
  the token where the dashboard keeps it.
- Old URLs (/terms.html, /refunds.html, /privacy.html, /contact.html) redirect to the new ones.
"""
import logging
import re
import uuid
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.logging_utils import mask_phone
from app.core.rate_limiter import enforce_and_record_login_attempt
from app.models import VendorLead
from app.site.content import page_context
from app.site.shops import load_areas, open_summary, ring

logger = logging.getLogger("app.site")
router = APIRouter(include_in_schema=False)

templates = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                        autoescape=select_autoescape(["html", "xml"]), trim_blocks=True, lstrip_blocks=True)
templates.globals["ring"] = ring

# Only this site's own script files, no inline scripts or styles, no frames; forms post only to this site
SITE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
LEGAL_PAGES = {"terms": "Terms of use", "refunds": "Refund and cancellation policy", "privacy": "Privacy policy",
               "contact": "Contact and grievance officer"}
FIELD_MAX = {"name": 80, "shop_name": 100, "phone": 20, "area": 80, "message": 1000}
PHONE = re.compile(r"^(?:\+?91)?[6-9]\d{9}$")
SENT_URL = "/for-shops?lead=sent#join"
HOME_SHOPS = 4      # "Open right now" on the home page


def render(name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    html = templates.get_template(name).render(**page_context(**ctx))
    return HTMLResponse(html, status_code=status_code, headers={"Content-Security-Policy": SITE_CSP})


@router.get("/", response_class=HTMLResponse)
async def home(db: AsyncSession = Depends(get_db)):
    areas = await load_areas(db)
    live = open_summary(areas) if areas is not None else None
    return render("home.html", page="home", live=live, open_now=live["shops"][:HOME_SHOPS] if live else [])


@router.get("/how-it-works", response_class=HTMLResponse)
async def how_it_works():
    return render("how.html", page="how-it-works", title="How it works")


@router.get("/shops", response_class=HTMLResponse)
async def shops(db: AsyncSession = Depends(get_db)):
    areas = await load_areas(db)
    return render("shops.html", page="shops", title="Shops", areas=areas,
                  live=open_summary(areas) if areas is not None else None)


@router.get("/shop-login", response_class=HTMLResponse)
async def shop_login():
    return render("shop_login.html", page="shop-login", title="Shop login")


def _for_shops(*, status_code: int = 200, form: dict | None = None, errors: dict | None = None,
               sent: bool = False) -> HTMLResponse:
    return render("for_shops.html", status_code=status_code, page="for-shops", title="For shop owners",
                  form=form or {}, errors=errors or {}, sent=sent)


@router.get("/for-shops", response_class=HTMLResponse)
async def for_shops(request: Request):
    return _for_shops(sent=request.query_params.get("lead") == "sent")


def validate_lead(form: dict) -> dict:
    errors = {}
    for field, label in (("name", "your name"), ("shop_name", "the shop's name"), ("area", "where the shop is")):
        if not form.get(field):
            errors[field] = f"Enter {label}."
    for field, limit in FIELD_MAX.items():
        if len(form.get(field, "")) > limit:
            errors[field] = f"Keep it under {limit} characters."
    phone = re.sub(r"[\s-]", "", form.get("phone", ""))
    if not PHONE.match(phone):
        errors["phone"] = "Enter a 10-digit Indian mobile number."
    return errors


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


@router.post("/vendors/lead")
async def submit_lead(request: Request, db: AsyncSession = Depends(get_db)):
    as_json = _wants_json(request)
    body = (await request.body())[:8192].decode("utf-8", errors="replace")
    raw = parse_qs(body, keep_blank_values=True)
    form = {k: " ".join((raw.get(k, [""])[0]).split()) for k in FIELD_MAX}
    form["message"] = (raw.get("message", [""])[0]).strip()
    if (raw.get("website", [""])[0]).strip():          # honeypot: people never see this field
        logger.info("Vendor lead form: honeypot filled, ignored")
        return JSONResponse({"ok": True}) if as_json else RedirectResponse(SENT_URL, status_code=303)

    errors = validate_lead(form)
    if errors:
        if as_json:
            return JSONResponse({"ok": False, "errors": errors}, status_code=422)
        return _for_shops(status_code=422, form=form, errors=errors)
    try:
        await enforce_and_record_login_attempt(
            db=db, client_ip=request.client.host if request.client else "unknown", username=None,
            endpoint="/vendors/lead", action_name="vendor lead",
            max_attempts=settings.LEAD_RATE_LIMIT_PER_HOUR, window_minutes=60)
    except HTTPException as err:
        if err.status_code != 429:
            raise
        errors = {"form": "Too many requests from this network. Try again in an hour."}
        if as_json:
            return JSONResponse({"ok": False, "errors": errors}, status_code=429)
        return _for_shops(status_code=429, form=form, errors=errors)
    digits = re.sub(r"\D", "", form["phone"])[-10:]
    db.add(VendorLead(id=uuid.uuid4(), name=form["name"], shop_name=form["shop_name"], phone=f"91{digits}",
                      area=form["area"], message=form["message"] or None))
    await db.commit()
    logger.info(f"Vendor lead from {mask_phone('91' + digits)}")
    return JSONResponse({"ok": True}) if as_json else RedirectResponse(SENT_URL, status_code=303)


@router.get("/terms", response_class=HTMLResponse)
@router.get("/refunds", response_class=HTMLResponse)
@router.get("/privacy", response_class=HTMLResponse)
@router.get("/contact", response_class=HTMLResponse)
async def legal(request: Request):
    page = request.url.path.strip("/")
    return render(f"{page}.html", page=page, title=LEGAL_PAGES[page])


def _redirect(to: str):
    async def go():
        return RedirectResponse(to, status_code=301)
    return go


# The old static pages, linked from Razorpay and elsewhere
for _old, _new in {"/index.html": "/", "/terms.html": "/terms", "/refunds.html": "/refunds",
                   "/privacy.html": "/privacy", "/contact.html": "/contact"}.items():
    router.add_api_route(_old, _redirect(_new), methods=["GET"], include_in_schema=False)


@router.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    site = settings.SITE_URL.rstrip("/")
    return ("User-agent: *\nDisallow: /admin\nDisallow: /dashboard\nDisallow: /orders/\nDisallow: /webhook\n"
            f"Allow: /\n\nSitemap: {site}/sitemap.xml\n")


@router.get("/sitemap.xml")
async def sitemap():
    site = settings.SITE_URL.rstrip("/")
    xml = templates.get_template("sitemap.xml").render(
        urls=[f"{site}{p}" for p in ("/", "/how-it-works", "/shops", "/for-shops", "/shop-login")]
        + [f"{site}/{p}" for p in LEGAL_PAGES],
        lastmod=settings.LEGAL_LAST_UPDATED)
    return Response(xml, media_type="application/xml")


@router.get("/favicon.ico")
async def favicon():
    return RedirectResponse("/favicon.svg", status_code=301)
