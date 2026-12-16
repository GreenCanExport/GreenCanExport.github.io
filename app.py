"""Protected enquiry backend and static site server for GreenCanExport."""

from __future__ import annotations

import hashlib
import hmac
import html
import logging
import os
import secrets
import smtplib
import sqlite3
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Deque, Dict, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

logger = logging.getLogger("greencan")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "enquiries.db"

# Ephemeral fallback keeps dev/test runs working while requiring .env in multi-worker prod.
_RUNTIME_SECRET = os.getenv("FORM_SECRET", "").strip() or secrets.token_hex(32)

security = HTTPBasic(auto_error=False)


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def get_settings() -> dict:
    origins_raw = os.getenv("ALLOWED_ORIGINS", "").strip()
    allowed_origins = {o.strip().rstrip("/") for o in origins_raw.split(",") if o.strip()}
    return {
        "recipient_email": os.getenv("ENQUIRY_RECIPIENT_EMAIL", "akshaybile85@gmail.com").strip(),
        "smtp_host": os.getenv("SMTP_HOST", "").strip(),
        "smtp_port": _int_env("SMTP_PORT", 587),
        "smtp_user": os.getenv("SMTP_USER", "").strip(),
        "smtp_password": os.getenv("SMTP_PASSWORD", "").strip(),
        "smtp_use_tls": os.getenv("SMTP_USE_TLS", "true").strip().lower() != "false",
        "min_submit_seconds": _int_env("MIN_SUBMIT_SECONDS", 2),
        "max_token_age_seconds": _int_env("MAX_TOKEN_AGE_SECONDS", 7200),
        "rate_limit_max": _int_env("RATE_LIMIT_MAX", 5),
        "rate_limit_window_seconds": _int_env("RATE_LIMIT_WINDOW_SECONDS", 900),
        "admin_username": os.getenv("ADMIN_USERNAME", "akshay").strip(),
        "admin_password": os.getenv("ADMIN_PASSWORD", "").strip(),
        "allowed_origins": allowed_origins,
    }


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS enquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference_code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                company TEXT NOT NULL,
                email TEXT NOT NULL,
                country TEXT NOT NULL,
                role TEXT NOT NULL,
                product TEXT NOT NULL,
                quantity TEXT NOT NULL,
                destination TEXT NOT NULL,
                message TEXT NOT NULL,
                delivery_status TEXT NOT NULL,
                client_ip_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


# In-memory protections (rate limits + single-use nonces)
_rate_buckets: Dict[str, Deque[float]] = defaultdict(deque)
_used_nonces: Dict[str, float] = {}


def reset_runtime_guards() -> None:
    """Clear in-memory rate-limit and nonce caches (used by automated tests)."""
    _rate_buckets.clear()
    _used_nonces.clear()


def _sign_token(issued_at: int, nonce: str) -> str:
    payload = f"{issued_at}.{nonce}".encode("utf-8")
    sig = hmac.new(_RUNTIME_SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{issued_at}.{nonce}.{sig}"


def _verify_and_consume_token(token: str, min_age: int, max_age: int) -> None:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=400, detail="Invalid form security token.")

    issued_raw, nonce, sig = parts
    try:
        issued_at = int(issued_raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid form security token.") from exc

    expected_sig = hmac.new(
        _RUNTIME_SECRET.encode("utf-8"),
        f"{issued_at}.{nonce}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=400, detail="Invalid form security token.")

    now = time.time()
    # Prune expired nonces to prevent unbounded memory growth
    expired = [k for k, exp in _used_nonces.items() if exp < now]
    for k in expired:
        del _used_nonces[k]

    if nonce in _used_nonces:
        raise HTTPException(status_code=400, detail="This form session has already been submitted. Please reload the page.")

    age = now - issued_at
    if age < min_age:
        raise HTTPException(status_code=400, detail="Please take a moment to review your enquiry before submitting.")
    if age > max_age:
        raise HTTPException(status_code=400, detail="Your form session expired. Please refresh the page and try again.")

    _used_nonces[nonce] = issued_at + max_age


def _enforce_rate_limit(client_ip: str, limit: int, window: int) -> None:
    now = time.time()
    bucket = _rate_buckets[client_ip]
    while bucket and bucket[0] <= now - window:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            status_code=429,
            detail="Too many enquiries submitted from this address. Please try again later.",
            headers={"Retry-After": str(window)},
        )
    bucket.append(now)


def _strip_crlf(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _verify_origin(request: Request, allowed_origins: set[str]) -> None:
    origin = request.headers.get("origin", "").strip().rstrip("/")
    if not origin:
        return
    if allowed_origins:
        if origin not in allowed_origins:
            raise HTTPException(status_code=403, detail="Origin not allowed.")
        return

    req_host = urlparse(str(request.base_url)).netloc.lower()
    origin_host = urlparse(origin).netloc.lower()
    if req_host and origin_host and req_host != origin_host:
        raise HTTPException(status_code=403, detail="Cross-origin submission blocked.")


class EnquiryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=120)
    company: str = Field(default="", max_length=160)
    email: EmailStr
    country: str = Field(..., min_length=2, max_length=100)
    role: str = Field(default="International buyer", max_length=80)
    product: str = Field(default="Multiple bagasse products", max_length=120)
    quantity: str = Field(default="", max_length=120)
    destination: str = Field(default="", max_length=120)
    message: str = Field(..., min_length=10, max_length=4000)
    website: str = Field(default="", max_length=200)  # Honeypot
    form_token: str = Field(..., min_length=10, max_length=256)

    @field_validator("name", "company", "country", "role", "product", "quantity", "destination")
    @classmethod
    def clean_single_line(cls, value: str) -> str:
        return _strip_crlf(value)

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Please provide at least 10 characters describing your requirement.")
        return cleaned


def send_enquiry_email(enquiry: EnquiryRequest, reference_code: str, settings: dict) -> str:
    """Send enquiry email over SMTP if configured; otherwise queue safely in local SQLite."""
    host = settings["smtp_host"]
    user = settings["smtp_user"]
    password = settings["smtp_password"]
    recipient = settings["recipient_email"]

    if not host or not user or not password or password == "your-16-char-app-password":
        return "saved_pending_smtp"

    safe_product = _strip_crlf(enquiry.product)
    safe_name = _strip_crlf(enquiry.name)
    safe_email = _strip_crlf(str(enquiry.email))

    msg = EmailMessage()
    msg["Subject"] = f"[GreenCanExport {reference_code}] Enquiry - {safe_product} ({safe_name})"
    msg["From"] = user
    msg["To"] = recipient
    msg["Reply-To"] = safe_email

    plain_body = (
        f"New Protected Website Enquiry ({reference_code})\n"
        f"{'=' * 48}\n"
        f"Name:        {enquiry.name}\n"
        f"Company:     {enquiry.company or '-'}\n"
        f"Email:       {safe_email}\n"
        f"Country:     {enquiry.country}\n"
        f"Role:        {enquiry.role}\n"
        f"Product:     {enquiry.product}\n"
        f"Quantity:    {enquiry.quantity or '-'}\n"
        f"Destination: {enquiry.destination or '-'}\n\n"
        f"Requirement:\n{enquiry.message}\n"
    )

    escaped = {
        "ref": html.escape(reference_code),
        "name": html.escape(enquiry.name),
        "company": html.escape(enquiry.company or "-"),
        "email": html.escape(safe_email),
        "country": html.escape(enquiry.country),
        "role": html.escape(enquiry.role),
        "product": html.escape(enquiry.product),
        "quantity": html.escape(enquiry.quantity or "-"),
        "destination": html.escape(enquiry.destination or "-"),
        "message": html.escape(enquiry.message).replace("\n", "<br>"),
    }
    html_body = f"""
    <html>
      <body style="font-family:Segoe UI,Arial,sans-serif;color:#17251e;line-height:1.5;">
        <h2 style="color:#176b45;margin-bottom:4px;">New GreenCanExport Enquiry ({escaped['ref']})</h2>
        <p style="color:#64736a;margin-top:0;">Submitted through the protected enquiry portal</p>
        <table cellpadding="8" cellspacing="0" style="border-collapse:collapse;border:1px solid #e1e9e2;width:100%;max-width:640px;">
          <tr><td style="background:#f7f8f2;font-weight:700;width:150px;">Name</td><td>{escaped['name']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Company</td><td>{escaped['company']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Email</td><td>{escaped['email']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Country</td><td>{escaped['country']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Enquiry Type</td><td>{escaped['role']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Product</td><td>{escaped['product']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Quantity</td><td>{escaped['quantity']}</td></tr>
          <tr><td style="background:#f7f8f2;font-weight:700;">Destination</td><td>{escaped['destination']}</td></tr>
        </table>
        <h3 style="color:#103d2b;margin-top:20px;">Requirement Details</h3>
        <div style="padding:14px;background:#f7f8f2;border:1px solid #e1e9e2;border-radius:8px;max-width:612px;">
          {escaped['message']}
        </div>
      </body>
    </html>
    """

    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    port = settings["smtp_port"]
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if settings["smtp_use_tls"]:
                server.starttls()
            server.login(user, password)
            server.send_message(msg)

    return "emailed"


def _require_admin(
    credentials: Optional[HTTPBasicCredentials] = Depends(security),
) -> str:
    settings = get_settings()
    admin_password = settings["admin_password"]
    if not admin_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin read access is disabled until ADMIN_PASSWORD is configured in .env.",
        )
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Basic"},
        )
    user_ok = hmac.compare_digest(credentials.username, settings["admin_username"])
    pass_ok = hmac.compare_digest(credentials.password, admin_password)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


app = FastAPI(title="GreenCanExport Portal", docs_url=None, redoc_url=None, openapi_url=None)
init_db()


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.get("/api/health")
def health_check():
    settings = get_settings()
    smtp_ready = bool(
        settings["smtp_host"]
        and settings["smtp_user"]
        and settings["smtp_password"]
        and settings["smtp_password"] != "your-16-char-app-password"
    )
    return {"status": "ok", "smtp_configured": smtp_ready}


@app.get("/api/enquiry-token")
def issue_enquiry_token():
    issued_at = int(time.time())
    nonce = secrets.token_urlsafe(16)
    return {"token": _sign_token(issued_at, nonce)}


@app.post("/api/enquiries")
def submit_enquiry(payload: EnquiryRequest, request: Request):
    settings = get_settings()
    _verify_origin(request, settings["allowed_origins"])

    # Honeypot trap: bots fill hidden fields
    if payload.website.strip():
        logger.warning("Blocked honeypot enquiry submission from %s", _client_ip(request))
        raise HTTPException(status_code=400, detail="Submission could not be verified.")

    client_ip = _client_ip(request)
    _enforce_rate_limit(client_ip, settings["rate_limit_max"], settings["rate_limit_window_seconds"])
    _verify_and_consume_token(
        payload.form_token,
        settings["min_submit_seconds"],
        settings["max_token_age_seconds"],
    )

    reference_code = f"GC-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    ip_hash = hashlib.sha256(f"{_RUNTIME_SECRET}:{client_ip}".encode("utf-8")).hexdigest()[:16]
    created_at = datetime.now(timezone.utc).isoformat()

    try:
        delivery_status = send_enquiry_email(payload, reference_code, settings)
    except Exception as exc:
        logger.exception("SMTP delivery failed for %s: %s", reference_code, exc)
        delivery_status = "smtp_error_saved_locally"

    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO enquiries (
                reference_code, name, company, email, country, role, product,
                quantity, destination, message, delivery_status, client_ip_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reference_code,
                payload.name,
                payload.company,
                str(payload.email),
                payload.country,
                payload.role,
                payload.product,
                payload.quantity,
                payload.destination,
                payload.message,
                delivery_status,
                ip_hash,
                created_at,
            ),
        )
        conn.commit()

    if delivery_status == "emailed":
        return JSONResponse(
            status_code=201,
            content={
                "ok": True,
                "reference": reference_code,
                "delivery": "emailed",
                "message": (
                    f"Enquiry {reference_code} has been securely verified and emailed to our export team."
                ),
            },
        )

    if delivery_status == "smtp_error_saved_locally":
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "reference": reference_code,
                "delivery": "saved_fallback",
                "message": (
                    f"Enquiry {reference_code} was securely recorded, but live email delivery could not reach the mail server. You can also send via WhatsApp below."
                ),
            },
        )

    return JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "reference": reference_code,
            "delivery": "saved_pending_smtp",
            "message": (
                f"Enquiry {reference_code} was securely verified and saved locally. Configure SMTP settings in .env to enable automatic email dispatch."
            ),
        },
    )


@app.get("/api/enquiries")
def list_enquiries(_admin: str = Depends(_require_admin)):
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT reference_code, name, company, email, country, role, product,
                   quantity, destination, message, delivery_status, created_at
            FROM enquiries
            ORDER BY id DESC
            LIMIT 200
            """
        ).fetchall()
    return {"count": len(rows), "enquiries": [dict(r) for r in rows]}


# Static pages & assets
@app.get("/")
def serve_root():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/index.html")
def serve_index():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/inquiry.html")
def serve_inquiry():
    return FileResponse(BASE_DIR / "inquiry.html")


@app.get("/styles.css")
def serve_styles():
    return FileResponse(BASE_DIR / "styles.css", media_type="text/css")


@app.get("/script.js")
def serve_script():
    return FileResponse(BASE_DIR / "script.js", media_type="application/javascript")


app.mount("/assets", StaticFiles(directory=BASE_DIR / "assets"), name="assets")
