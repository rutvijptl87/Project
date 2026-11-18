"""
Google Drive auto-backup module for Creator Consultant.

Single-user app: stores one set of Drive credentials in MongoDB collection `google_drive_config`.
Exports a FastAPI router to be mounted under /api/backup.
"""
import os
import io
import json
import hmac
import hashlib
import time
import zipfile
import logging
from datetime import datetime, timezone, timedelta
from html import escape
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, UploadFile, File, Form, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from bson import ObjectId
from pydantic import BaseModel

from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload
from googleapiclient.errors import HttpError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)

# OAuth scopes — drive.file limits access to files the app creates (safer for personal accounts)
SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/userinfo.email",
    "openid",
]

CONFIG_DOC_ID = "singleton"  # single-user: one config doc

router = APIRouter(prefix="/backup", tags=["backup"])

# Injected at startup
_db = None
_scheduler: Optional[AsyncIOScheduler] = None


def init(db, collections_to_backup: list[str]):
    """Called from server.py at import time to inject the Mongo DB handle and list of collections."""
    global _db, _COLLECTIONS
    _db = db
    _COLLECTIONS = collections_to_backup


# ---------- OAuth helpers ----------

def _client_config(redirect_uri: Optional[str] = None):
    return {
        "web": {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri or os.environ["GOOGLE_DRIVE_REDIRECT_URI"]],
        }
    }


def _resolve_origin(request) -> str:
    """Detect the origin (scheme://host) the user is currently using.

    Lets the OAuth flow follow whichever domain they actually opened the app on
    (e.g. preview URL or custom domain), so the redirect URI matches.
    """
    fwd_proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    fwd_host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    if fwd_host:
        return f"{fwd_proto}://{fwd_host}"
    return os.environ.get("FRONTEND_URL", "")


def _redirect_uri_for(request) -> str:
    origin = _resolve_origin(request)
    return f"{origin}/api/backup/google/callback" if origin else os.environ["GOOGLE_DRIVE_REDIRECT_URI"]


def _make_flow(scopes=None, redirect_uri=None):
    redirect = redirect_uri or os.environ["GOOGLE_DRIVE_REDIRECT_URI"]
    return Flow.from_client_config(
        _client_config(redirect_uri=redirect),
        scopes=scopes,
        redirect_uri=redirect,
    )


async def _load_credentials() -> Optional[Credentials]:
    if _db is None:
        return None
    doc = await _db.google_drive_config.find_one({"_key": CONFIG_DOC_ID}, {"_id": 0})
    if not doc or not doc.get("refresh_token"):
        return None
    creds = Credentials(
        token=doc.get("access_token"),
        refresh_token=doc["refresh_token"],
        token_uri=doc["token_uri"],
        client_id=doc["client_id"],
        client_secret=doc["client_secret"],
        scopes=None,  # omit on refresh — Google reuses originally-granted scopes
    )
    # Force a fresh access token on every load (simpler for a 6-hour cron)
    try:
        creds.refresh(GoogleRequest())
    except Exception as e:
        logger.error(f"Token refresh failed: {e}")
        return None
    # Persist the refreshed token
    await _db.google_drive_config.update_one(
        {"_key": CONFIG_DOC_ID},
        {"$set": {
            "access_token": creds.token,
            "expiry": creds.expiry.isoformat() if creds.expiry else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
    )
    return creds


async def _get_drive_service():
    creds = await _load_credentials()
    if creds is None:
        return None
    return build("drive", "v3", credentials=creds, cache_discovery=False)


async def _get_or_create_folder(service) -> str:
    folder_name = os.environ.get("BACKUP_FOLDER_NAME", "Creator Consultant Backups")
    # Search within Drive (trashed=false) for a folder created by this app
    q = (
        f"name = '{folder_name}' and "
        f"mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    resp = service.files().list(q=q, fields="files(id, name)", pageSize=10).execute()
    files = resp.get("files", [])
    if files:
        return files[0]["id"]
    # Create folder
    meta = {"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}
    created = service.files().create(body=meta, fields="id").execute()
    return created["id"]


# ---------- Backup data assembly ----------

def _sanitize(doc):
    """Remove Mongo _id and coerce datetimes to ISO strings."""
    if isinstance(doc, dict):
        return {k: _sanitize(v) for k, v in doc.items() if k != "_id"}
    if isinstance(doc, list):
        return [_sanitize(x) for x in doc]
    if isinstance(doc, datetime):
        return doc.isoformat()
    return doc


_ID_KEYED = {"counters", "settings", "auth_config"}


async def _build_backup_payload() -> dict:
    payload = {
        "app": "Creator Consultant",
        "backup_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "collections": {},
    }
    for col in _COLLECTIONS:
        if col in _ID_KEYED:
            docs = await _db[col].find({}).to_list(length=None)
            docs = [{**_sanitize(d), "_id": str(d.get("_id"))} for d in docs]
        else:
            docs = await _db[col].find({}, {"_id": 0}).to_list(length=None)
            docs = _sanitize(docs)
        payload["collections"][col] = docs
        payload.setdefault("counts", {})[col] = len(docs)
    return payload


def _payload_from_upload(filename: str, raw: bytes) -> dict:
    name = (filename or "").lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            inner = [n for n in zf.namelist() if n.lower().endswith(".json")]
            if not inner:
                raise HTTPException(400, "Zip does not contain a .json backup")
            raw = zf.read(inner[0])
    elif not name.endswith(".json"):
        raise HTTPException(400, "Please upload a .json or .zip backup file")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise HTTPException(400, f"Invalid JSON: {e}")
    if not isinstance(payload, dict) or "collections" not in payload:
        raise HTTPException(400, "Not a valid Creator Consultant backup (missing 'collections')")
    return payload


# ---------- Persistent (GridFS) copy + email delivery ----------

BACKUP_BUCKET = "backups"
EMAIL_SETTINGS_ID = "backup_email"


def _bucket():
    return AsyncIOMotorGridFSBucket(_db, bucket_name=BACKUP_BUCKET)


def _zip_bytes(filename: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, data)
    return buf.getvalue()


async def _store_gridfs(filename: str, data: bytes, counts: dict) -> str:
    zname = filename[:-5] + ".zip" if filename.endswith(".json") else filename + ".zip"
    zdata = _zip_bytes(filename, data)
    fid = await _bucket().upload_from_stream(zname, zdata, metadata={"counts": counts, "json_size": len(data)})
    retention = int(os.environ.get("BACKUP_RETENTION_COUNT", "30"))
    files = await _db[f"{BACKUP_BUCKET}.files"].find({}, {"_id": 1}).sort("uploadDate", -1).to_list(length=None)
    for old in files[retention:]:
        try:
            await _bucket().delete(old["_id"])
        except Exception:
            pass
    return str(fid)


def _sign(file_id: str, exp: int) -> str:
    msg = f"{file_id}.{exp}".encode()
    return hmac.new(os.environ["JWT_SECRET"].encode(), msg, hashlib.sha256).hexdigest()


def _download_token(file_id: str, days: int = 7) -> str:
    exp = int(time.time()) + days * 86400
    return f"{exp}.{_sign(file_id, exp)}"


def _verify_token(file_id: str, token: str) -> bool:
    try:
        exp_s, sig = token.split(".", 1)
        exp = int(exp_s)
    except Exception:
        return False
    if exp < time.time():
        return False
    return hmac.compare_digest(sig, _sign(file_id, exp))


async def get_email_settings() -> dict:
    doc = await _db.settings.find_one({"_id": EMAIL_SETTINGS_ID}) or {}
    return {
        "email": doc.get("email") or "",
        "app_url": doc.get("app_url") or "",
        "enabled": bool(doc.get("enabled", True)),
        "last_sent_at": doc.get("last_sent_at"),
        "last_error": doc.get("last_error"),
    }


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1048576:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1048576:.2f} MB"


def _backup_email_html(status: dict, link: str, app_url: str, counts: dict) -> str:
    from emailer import EMAIL_FROM_NAME
    ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST")
    labels = [("clients", "Clients"), ("architects", "Architects"), ("projects", "Projects"), ("audits", "Audits"),
              ("invoices", "Invoices"), ("payments", "Project payments"), ("audit_payments", "Audit payments"),
              ("receipts", "Receipts"), ("tasks", "Tasks"), ("documents", "Documents"), ("site_visits", "Site visits"),
              ("users", "Users")]
    rows = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#555">{escape(lbl)}</td>'
        f'<td style="padding:4px 0;text-align:right;font-weight:bold">{int(counts.get(k, 0))}</td></tr>'
        for k, lbl in labels if k in counts
    )
    total = sum(int(v) for v in counts.values())
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        '<tr><td style="padding:24px;font-family:Arial,Helvetica,sans-serif;color:#1f2937;font-size:14px">'
        f'<h2 style="margin:0 0 4px;color:#14532d">{escape(EMAIL_FROM_NAME)} — Daily Backup</h2>'
        f'<p style="margin:0 0 16px;color:#6b7280">{escape(ist)} · {escape(status.get("trigger", "scheduled"))}</p>'
        f'<p style="margin:0 0 12px">Your complete data backup is ready. It contains <strong>{total:,}</strong> records '
        f'({escape(_fmt_bytes(status.get("size_bytes", 0)))} JSON, zipped). The file is a restorable backup — '
        'use Settings → Restore in the software to load it back.</p>'
        f'<p style="margin:0 0 20px"><a href="{escape(link)}" style="display:inline-block;background:#14532d;color:#ffffff;'
        'text-decoration:none;padding:10px 18px;border-radius:6px;font-weight:bold">Download backup (.zip)</a></p>'
        '<p style="margin:0 0 6px;color:#6b7280;font-size:12px">This download link works for 7 days and does not need a login. '
        'Keep this email private.</p>'
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0;font-size:13px">{rows}</table>'
        f'<p style="margin:16px 0 0;font-size:12px;color:#888">Sent by {escape(EMAIL_FROM_NAME)} · '
        f'<a href="{escape(app_url)}" style="color:#14532d">Open the software</a>. '
        'We never ask for your password by email.</p>'
        '</td></tr></table>'
    )


async def send_backup_email(trigger: str = "manual") -> dict:
    """Run a backup, persist a zipped copy, and email a 7-day download link to the configured address."""
    from emailer import send_email
    cfg = await get_email_settings()
    if not cfg["email"]:
        raise HTTPException(400, "No backup email address configured in Settings")
    app_url = (cfg["app_url"] or os.environ.get("FRONTEND_URL") or "").rstrip("/")
    if not app_url.startswith("https://"):
        raise HTTPException(400, "App URL for the download link is not set — save the backup email settings from the software once")
    status = await _perform_backup(trigger=trigger)
    file_id = status.get("gridfs_id")
    if not file_id:
        raise HTTPException(500, "Backup file could not be stored")
    link = f"{app_url}/api/backup/files/{file_id}/download?token={_download_token(file_id)}"
    subject = f"Daily backup — {datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime('%d %b %Y')}"
    html = _backup_email_html(status, link, app_url, status.get("counts") or {})
    try:
        email_id = await send_email(to=cfg["email"], subject=subject, html=html)
        await _db.settings.update_one(
            {"_id": EMAIL_SETTINGS_ID},
            {"$set": {"last_sent_at": datetime.now(timezone.utc).isoformat(), "last_error": None}}, upsert=True)
        await _db.backup_log.update_one({"filename": status["filename"]}, {"$set": {"emailed_to": cfg["email"], "email_id": email_id}})
        return {"ok": True, "email_id": email_id, "to": cfg["email"], "filename": status["filename"], "size_bytes": status["size_bytes"]}
    except HTTPException as e:
        await _db.settings.update_one({"_id": EMAIL_SETTINGS_ID}, {"$set": {"last_error": str(e.detail)}}, upsert=True)
        raise
    except Exception as e:
        await _db.settings.update_one({"_id": EMAIL_SETTINGS_ID}, {"$set": {"last_error": str(e)}}, upsert=True)
        raise HTTPException(500, f"Backup email failed: {e}")


async def _notify_admins_backup_failed(reason: str):
    """Red-alert in-app notification for every admin when the scheduled backup email fails."""
    try:
        admins = await _db.users.find({"role": "admin"}, {"_id": 0, "id": 1}).to_list(length=None)
        now = datetime.now(timezone.utc).isoformat()
        msg = f"Daily backup email could not be sent — {reason[:140]}. Open Settings → Daily Backup by Email to check."
        for a in admins:
            await _db.notifications.insert_one({
                "id": str(ObjectId()),
                "type": "backup_failed",
                "message": msg,
                "target_role": None,
                "target_user_id": a["id"],
                "related_task_id": "",
                "created_by_user_id": "system",
                "created_by_username": "system",
                "read_by": [],
                "created_at": now,
            })
    except Exception as e:
        logger.error(f"backup failure notification error: {e}")


async def run_scheduled_email_backup():
    try:
        cfg = await get_email_settings()
        if not cfg["enabled"] or not cfg["email"]:
            logger.info("Daily backup email skipped — disabled or no address")
            return
        res = await send_backup_email(trigger="scheduled")
        logger.info(f"Daily backup emailed to {res['to']} ({res['filename']})")
    except HTTPException as e:
        logger.error(f"Daily backup email failed: {e.detail}")
        await _notify_admins_backup_failed(str(e.detail))
    except Exception as e:
        logger.error(f"Daily backup email failed: {e}")
        await _notify_admins_backup_failed(str(e))


LOCAL_BACKUP_DIR = Path(__file__).parent / "backups"
LOCAL_BACKUP_DIR.mkdir(parents=True, exist_ok=True)


async def _perform_backup(trigger: str = "manual") -> dict:
    """Generate JSON, upload to Drive, enforce retention. Returns status dict."""
    started = datetime.now(timezone.utc)
    payload = await _build_backup_payload()
    data = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    ts = started.strftime("%Y-%m-%dT%H-%M-%SZ")
    filename = f"creator-consultant-backup-{ts}.json"

    # 1. Save a local copy (kept on the server — also used for "Download Latest" fallback)
    local_path = LOCAL_BACKUP_DIR / filename
    local_path.write_bytes(data)
    # Enforce local retention (same as Drive)
    retention = int(os.environ.get("BACKUP_RETENTION_COUNT", "30"))
    local_files = sorted(LOCAL_BACKUP_DIR.glob("creator-consultant-backup-*.json"), reverse=True)
    for old in local_files[retention:]:
        try:
            old.unlink()
        except Exception:
            pass

    status = {
        "ok": True,
        "filename": filename,
        "size_bytes": len(data),
        "counts": payload.get("counts") or {},
        "trigger": trigger,
        "started_at": started.isoformat(),
        "finished_at": None,
        "drive_uploaded": False,
        "drive_file_id": None,
        "drive_web_link": None,
        "gridfs_id": None,
        "error": None,
    }

    try:
        status["gridfs_id"] = await _store_gridfs(filename, data, status["counts"])
    except Exception as e:
        logger.error(f"GridFS backup copy failed: {e}")

    service = await _get_drive_service()
    if service is None:
        status["error"] = "Google Drive not connected — saved local copy only."
        status["finished_at"] = datetime.now(timezone.utc).isoformat()
        await _log_backup(status)
        return status

    try:
        folder_id = await _get_or_create_folder(service)
        media = MediaIoBaseUpload(io.BytesIO(data), mimetype="application/json", resumable=False)
        body = {"name": filename, "parents": [folder_id]}
        created = service.files().create(
            body=body, media_body=media, fields="id, name, size, webViewLink, createdTime"
        ).execute()
        status["drive_uploaded"] = True
        status["drive_file_id"] = created["id"]
        status["drive_web_link"] = created.get("webViewLink")

        # Enforce retention on Drive
        q = f"'{folder_id}' in parents and trashed = false and mimeType = 'application/json'"
        existing = service.files().list(
            q=q, fields="files(id, name, createdTime)", orderBy="createdTime desc", pageSize=200
        ).execute().get("files", [])
        for old in existing[retention:]:
            try:
                service.files().delete(fileId=old["id"]).execute()
            except Exception as e:
                logger.warning(f"Failed to delete old backup {old.get('name')}: {e}")
    except HttpError as e:
        logger.error(f"Drive upload failed: {e}")
        status["error"] = f"Drive upload failed: {e}"
    except Exception as e:
        logger.error(f"Backup error: {e}")
        status["error"] = f"Backup error: {e}"

    status["finished_at"] = datetime.now(timezone.utc).isoformat()
    await _log_backup(status)
    return status


async def _log_backup(status: dict):
    """Persist backup run to MongoDB for history view."""
    try:
        await _db.backup_log.insert_one({**status, "created_at": datetime.now(timezone.utc)})
    except Exception as e:
        logger.error(f"Failed to log backup: {e}")


# ---------- Scheduler ----------

async def start_scheduler():
    global _scheduler
    if _scheduler is not None:
        return
    hours = int(os.environ.get("BACKUP_INTERVAL_HOURS", "6"))
    _scheduler = AsyncIOScheduler(timezone="UTC")
    _scheduler.add_job(
        _perform_backup,
        IntervalTrigger(hours=hours),
        kwargs={"trigger": "scheduled"},
        id="auto_backup",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    logger.info(f"Backup scheduler started — every {hours} hours")


async def stop_scheduler():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


# ---------- HTTP API ----------

class SetupStatus(BaseModel):
    connected: bool
    email: Optional[str] = None
    last_backup_at: Optional[str] = None
    last_backup_ok: Optional[bool] = None
    next_run_at: Optional[str] = None
    interval_hours: int
    retention_count: int


@router.get("/status", response_model=SetupStatus)
async def backup_status():
    doc = await _db.google_drive_config.find_one({"_key": CONFIG_DOC_ID}, {"_id": 0})
    connected = bool(doc and doc.get("refresh_token"))
    email = doc.get("email") if doc else None
    last = await _db.backup_log.find_one({}, {"_id": 0}, sort=[("created_at", -1)])
    next_run = None
    if _scheduler is not None:
        job = _scheduler.get_job("auto_backup")
        if job and job.next_run_time:
            next_run = job.next_run_time.astimezone(timezone.utc).isoformat()
    return SetupStatus(
        connected=connected,
        email=email,
        last_backup_at=last.get("finished_at") if last else None,
        last_backup_ok=bool(last and last.get("ok") and last.get("drive_uploaded")) if last else None,
        next_run_at=next_run,
        interval_hours=int(os.environ.get("BACKUP_INTERVAL_HOURS", "6")),
        retention_count=int(os.environ.get("BACKUP_RETENTION_COUNT", "30")),
    )


@router.get("/google/connect")
async def google_connect(request: Request):
    """Returns an authorization URL the frontend opens in a new tab / redirect."""
    redirect_uri = _redirect_uri_for(request)
    flow = _make_flow(scopes=SCOPES, redirect_uri=redirect_uri)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",  # required to always get refresh_token
    )
    # Store the PKCE verifier + redirect_uri so the callback can complete the exchange.
    await _db.oauth_pending.insert_one({
        "state": state,
        "code_verifier": flow.code_verifier,
        "redirect_uri": redirect_uri,
        "origin": _resolve_origin(request),
        "created_at": datetime.now(timezone.utc),
    })
    # Sweep old pending docs (>30 min)
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=30)
    await _db.oauth_pending.delete_many({"created_at": {"$lt": cutoff}})
    return {"authorization_url": auth_url}


@router.get("/google/callback")
async def google_callback(request: Request, code: str = Query(...), state: Optional[str] = Query(None), error: Optional[str] = Query(None)):
    """Google redirects here with ?code=... We exchange and store credentials, then redirect to frontend."""
    # Default frontend = the same domain the callback was hit on
    frontend = _resolve_origin(request) or os.environ.get("FRONTEND_URL", "/")
    if error:
        return RedirectResponse(f"{frontend}/settings?drive=error&reason={error}")

    # Retrieve PKCE code_verifier + matching redirect URI for THIS state
    code_verifier = None
    redirect_uri_used = _redirect_uri_for(request)
    if state:
        pending_doc = await _db.oauth_pending.find_one_and_delete({"state": state})
        if pending_doc:
            code_verifier = pending_doc.get("code_verifier")
            if pending_doc.get("redirect_uri"):
                redirect_uri_used = pending_doc["redirect_uri"]
            if pending_doc.get("origin"):
                frontend = pending_doc["origin"]

    flow = _make_flow(scopes=None, redirect_uri=redirect_uri_used)
    if code_verifier:
        flow.code_verifier = code_verifier
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        logger.error(f"Token exchange failed: {e}")
        return RedirectResponse(f"{frontend}/settings?drive=error&reason=token_exchange")

    creds = flow.credentials

    # Fetch user email for display (best-effort)
    email = None
    try:
        from googleapiclient.discovery import build as _b
        oauth2 = _b("oauth2", "v2", credentials=creds, cache_discovery=False)
        info = oauth2.userinfo().get().execute()
        email = info.get("email")
    except Exception as e:
        logger.warning(f"Failed to fetch Google user email: {e}")

    await _db.google_drive_config.update_one(
        {"_key": CONFIG_DOC_ID},
        {"$set": {
            "_key": CONFIG_DOC_ID,
            "access_token": creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": list(creds.scopes) if creds.scopes else SCOPES,
            "expiry": creds.expiry.isoformat() if creds.expiry else None,
            "email": email,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return RedirectResponse(f"{frontend}/settings?drive=connected")


@router.post("/google/disconnect")
async def google_disconnect():
    await _db.google_drive_config.delete_many({})
    return {"ok": True}


@router.post("/run")
async def run_backup_now():
    """Manual trigger — runs a backup immediately."""
    result = await _perform_backup(trigger="manual")
    if not result["ok"] and result.get("error"):
        # Still return 200 with details — frontend displays error
        pass
    return result


@router.get("/history")
async def backup_history(limit: int = 50):
    logs = await _db.backup_log.find({}, {"_id": 0}).sort("created_at", -1).to_list(length=limit)
    # ISO-string any datetimes
    out = []
    for log_row in logs:
        if isinstance(log_row.get("created_at"), datetime):
            log_row["created_at"] = log_row["created_at"].isoformat()
        out.append(log_row)
    return out


@router.get("/email-history")
async def backup_email_history(limit: int = 7):
    _admin_only()
    logs = await _db.backup_log.find(
        {"emailed_to": {"$exists": True, "$ne": None}},
        {"_id": 0, "filename": 1, "size_bytes": 1, "emailed_to": 1, "trigger": 1, "created_at": 1, "gridfs_id": 1},
    ).sort("created_at", -1).to_list(length=limit)
    for row in logs:
        if isinstance(row.get("created_at"), datetime):
            row["created_at"] = row["created_at"].isoformat()
    return logs


@router.get("/download-latest")
async def download_latest():
    """Stream the most recent backup (zipped, from persistent storage) to the browser."""
    latest = await _db[f"{BACKUP_BUCKET}.files"].find_one({}, sort=[("uploadDate", -1)])
    if not latest:
        await _perform_backup(trigger="download")
        latest = await _db[f"{BACKUP_BUCKET}.files"].find_one({}, sort=[("uploadDate", -1)])
        if not latest:
            raise HTTPException(status_code=404, detail="No backup available")
    return await _stream_backup_file(latest)


async def _stream_backup_file(file_doc: dict):
    stream = await _bucket().open_download_stream(file_doc["_id"])
    data = await stream.read()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{file_doc["filename"]}"'},
    )


@router.get("/files/{file_id}/download")
async def download_backup_file(file_id: str, token: str = Query(...)):
    """Public (signed-link) download used by the backup email. Token expires after 7 days."""
    if not _verify_token(file_id, token):
        raise HTTPException(status_code=403, detail="This download link is invalid or has expired")
    try:
        oid = ObjectId(file_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Backup not found")
    doc = await _db[f"{BACKUP_BUCKET}.files"].find_one({"_id": oid})
    if not doc:
        raise HTTPException(status_code=404, detail="Backup not found (it may have been rotated out)")
    return await _stream_backup_file(doc)


def _admin_only():
    from auth import get_current_user_safe
    user = get_current_user_safe()
    if not user or user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")


class EmailSettingsIn(BaseModel):
    email: str
    app_url: Optional[str] = None
    enabled: bool = True


@router.get("/email-settings")
async def email_settings_get():
    _admin_only()
    return await get_email_settings()


@router.put("/email-settings")
async def email_settings_put(body: EmailSettingsIn):
    _admin_only()
    email = body.email.strip().lower()
    if email and ("@" not in email or "." not in email.split("@")[-1]):
        raise HTTPException(400, "Enter a valid email address")
    upd = {"email": email, "enabled": body.enabled}
    app_url = (body.app_url or "").strip().rstrip("/")
    if app_url.startswith("https://"):
        upd["app_url"] = app_url
    await _db.settings.update_one({"_id": EMAIL_SETTINGS_ID}, {"$set": upd}, upsert=True)
    return await get_email_settings()


@router.post("/email-now")
async def email_backup_now():
    _admin_only()
    return await send_backup_email(trigger="manual")


# ------------------------ RESTORE (merge, add-missing) ------------------------

# Keys used to decide whether a document already exists.
# Every collection is keyed by "id" except `counters` which uses "_id".
RESTORE_KEYS = {
    "projects": "id",
    "clients": "id",
    "architects": "id",
    "payments": "id",
    "audits": "id",
    "audit_payments": "id",
    "audit_quote_revisions": "id",
    "offers": "id",
    "activity_log": "id",
    "quote_revisions": "id",
    "invoices": "id",
    "receipts": "id",
    "tasks": "id",
    "documents": "id",
    "document_types": "id",
    "site_visits": "id",
    "site_visit_templates": "id",
    "users": "id",
    "notifications": "id",
    "push_subscriptions": "id",
    "app_settings": "id",
    "company_details": "id",
    "sales_tax_templates": "id",
    "tax_categories": "id",
    "counters": "_id",
    "settings": "_id",
}


async def _preview_payload(payload: dict) -> dict:
    """Return counts of how many records would be added vs already exist, per collection."""
    collections = payload.get("collections") or {}
    preview = {"total_would_add": 0, "total_already_exists": 0, "per_collection": {}}
    for col, docs in collections.items():
        if col not in RESTORE_KEYS or not isinstance(docs, list):
            continue
        key = RESTORE_KEYS[col]
        would_add = 0
        existing = 0
        for d in docs:
            kval = d.get(key)
            if kval is None:
                continue
            # In the counters collection the key field is `_id` (Mongo's natural key)
            query = {key: kval}
            found = await _db[col].find_one(query, {"_id": 1})
            if found:
                existing += 1
            else:
                would_add += 1
        preview["per_collection"][col] = {
            "in_backup": len(docs),
            "would_add": would_add,
            "already_exists": existing,
        }
        preview["total_would_add"] += would_add
        preview["total_already_exists"] += existing
    preview["generated_at"] = payload.get("generated_at")
    preview["app"] = payload.get("app")
    return preview


async def _merge_restore(payload: dict) -> dict:
    """Apply merge-restore: only insert documents whose key does not already exist."""
    collections = payload.get("collections") or {}
    result = {"added": {}, "skipped": {}, "errors": []}
    for col, docs in collections.items():
        if col not in RESTORE_KEYS or not isinstance(docs, list):
            continue
        key = RESTORE_KEYS[col]
        added = 0
        skipped = 0
        for d in docs:
            kval = d.get(key)
            if kval is None:
                skipped += 1
                continue
            exists = await _db[col].find_one({key: kval}, {"_id": 1})
            if exists:
                skipped += 1
                continue
            try:
                # Ensure no Mongo _id slips in from exported dump (it was excluded but be safe)
                d2 = {k: v for k, v in d.items() if k != "_id" or col in _ID_KEYED}
                await _db[col].insert_one(d2)
                added += 1
            except Exception as e:
                result["errors"].append(f"{col}: {e}")
        result["added"][col] = added
        result["skipped"][col] = skipped
    return result


@router.post("/restore/preview")
async def restore_preview(file: UploadFile = File(...)):
    """Parse an uploaded JSON/zip backup and return what would be added on merge-restore."""
    payload = _payload_from_upload(file.filename, await file.read())
    return await _preview_payload(payload)


@router.post("/restore")
async def restore_backup(
    file: UploadFile = File(...),
    confirm: str = Form(...),
):
    """Merge-restore from an uploaded JSON/zip backup.

    Requires `confirm == 'RESTORE'` (case-insensitive) to guard against accidental calls.
    """
    if (confirm or "").strip().upper() != "RESTORE":
        raise HTTPException(400, "Confirmation missing or incorrect. Type RESTORE to confirm.")
    payload = _payload_from_upload(file.filename, await file.read())

    # Safety snapshot — save a local copy of the current DB right before restore
    try:
        await _perform_backup(trigger="pre-restore")
    except Exception as e:
        logger.warning(f"Pre-restore safety snapshot failed: {e}")

    result = await _merge_restore(payload)
    total_added = sum(result.get("added", {}).values())
    total_skipped = sum(result.get("skipped", {}).values())
    logger.info(f"Restore done: added={total_added}, skipped={total_skipped}, errors={len(result.get('errors', []))}")
    return {
        "ok": True,
        "source": "upload",
        "filename": file.filename,
        "backup_generated_at": payload.get("generated_at"),
        "total_added": total_added,
        "total_skipped": total_skipped,
        "added_per_collection": result["added"],
        "skipped_per_collection": result["skipped"],
        "errors": result["errors"],
    }


@router.get("/drive/backups")
async def list_drive_backups():
    """List backup JSON files in the user's Drive 'Creator Consultant Backups' folder."""
    service = await _get_drive_service()
    if service is None:
        raise HTTPException(400, "Google Drive is not connected")
    try:
        folder_id = await _get_or_create_folder(service)
        q = f"'{folder_id}' in parents and trashed = false and mimeType = 'application/json'"
        resp = service.files().list(
            q=q,
            fields="files(id, name, size, createdTime, webViewLink)",
            orderBy="createdTime desc",
            pageSize=200,
        ).execute()
        files = resp.get("files", [])
        return [
            {
                "id": f.get("id"),
                "name": f.get("name"),
                "size": int(f.get("size") or 0),
                "created_time": f.get("createdTime"),
                "web_view_link": f.get("webViewLink"),
            }
            for f in files
        ]
    except HttpError as e:
        logger.error(f"Drive list failed: {e}")
        raise HTTPException(500, f"Drive list failed: {e}")


async def _download_drive_file_content(service, file_id: str) -> bytes:
    """Download a Drive file's raw bytes."""
    from googleapiclient.http import MediaIoBaseDownload  # noqa: F811
    req = service.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _status, done = downloader.next_chunk()
    return buf.getvalue()


class DriveRestoreBody(BaseModel):
    file_id: str
    confirm: str


@router.post("/restore/drive")
async def restore_from_drive(body: DriveRestoreBody):
    """Merge-restore from a Drive backup file. Requires confirm == 'RESTORE'."""
    if (body.confirm or "").strip().upper() != "RESTORE":
        raise HTTPException(400, "Confirmation missing or incorrect. Type RESTORE to confirm.")
    service = await _get_drive_service()
    if service is None:
        raise HTTPException(400, "Google Drive is not connected")
    try:
        raw = await _download_drive_file_content(service, body.file_id)
    except HttpError as e:
        raise HTTPException(500, f"Failed to download Drive file: {e}")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise HTTPException(400, f"Selected file is not valid JSON: {e}")
    if not isinstance(payload, dict) or "collections" not in payload:
        raise HTTPException(400, "Not a valid Creator Consultant backup (missing 'collections')")

    # Safety snapshot
    try:
        await _perform_backup(trigger="pre-restore")
    except Exception as e:
        logger.warning(f"Pre-restore safety snapshot failed: {e}")

    # Fetch file name from Drive for the response
    try:
        meta = service.files().get(fileId=body.file_id, fields="id, name").execute()
        fname = meta.get("name")
    except Exception:
        fname = body.file_id

    result = await _merge_restore(payload)
    total_added = sum(result.get("added", {}).values())
    total_skipped = sum(result.get("skipped", {}).values())
    return {
        "ok": True,
        "source": "drive",
        "filename": fname,
        "backup_generated_at": payload.get("generated_at"),
        "total_added": total_added,
        "total_skipped": total_skipped,
        "added_per_collection": result["added"],
        "skipped_per_collection": result["skipped"],
        "errors": result["errors"],
    }

