#!/usr/bin/env python3
"""
Lightweight zero-dependency web backend for the JIDU6801 + Ricoh SP 210SU print server.
Serves the built React frontend (web/dist) and provides an authenticated upload/print API.
"""

import cgi
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import ssl
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIST = BASE_DIR / "web" / "dist"


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


load_dotenv(Path(__file__).resolve().parent / ".env")

PRINT_USER = os.environ.get("PRINT_USER", "admin")
PRINT_PASSWORD = os.environ.get("PRINT_PASSWORD", "")
PRINTER_NAME = os.environ.get("PRINTER_NAME", "Ricoh_SP_210SU")
CUPS_SERVER = os.environ.get("CUPS_SERVER", "")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "25"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
SESSION_TTL = int(os.environ.get("SESSION_TTL_SECONDS", "3600"))
TLS_CERT = os.environ.get("TLS_CERT", "")
TLS_KEY = os.environ.get("TLS_KEY", "")

ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".txt"}
ALLOWED_PAPER_SIZES = {"A4", "Letter", "Legal", "A5", "A6", "B5", "Executive"}

SCAN_DIR = Path(os.environ.get("SCAN_DIR", "/tmp/scans"))
SCAN_BIN = os.environ.get("SCAN_BIN", "/usr/local/bin/sp210-scan")
MAX_SCAN_PAGES = 5
SCAN_LOCK = threading.Lock()
SCAN_PROC: subprocess.Popen | None = None
SCAN_CANCELLED = False
SCANS: list[dict] = []

SESSIONS: dict[str, dict] = {}
FAILED_LOGINS: dict[str, list[float]] = {}
MAX_FAILED_LOGINS = 5
LOCKOUT_WINDOW_SECONDS = 300


def prune_sessions() -> None:
    now = time.time()
    expired = [tok for tok, info in SESSIONS.items() if info["exp"] < now]
    for tok in expired:
        SESSIONS.pop(tok, None)


def get_cups_env() -> dict:
    env = os.environ.copy()
    if CUPS_SERVER:
        env["CUPS_SERVER"] = CUPS_SERVER
    return env


def check_auth(headers, query: dict | None = None) -> str | None:
    prune_sessions()
    token = ""
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
    elif query and "token" in query and query["token"]:
        token = str(query["token"][0]).strip()
    if not token:
        return None
    info = SESSIONS.get(token)
    if not info or info["exp"] < time.time():
        return None
    return token


def jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Read width/height from a JPEG byte buffer without external libraries."""
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            break
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9):
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            if i + 7 <= n:
                h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                return w, h
            break
        i += seg_len
    return 2480, 3508


def build_pdf_from_jpegs(pages: list[tuple[bytes, bool]]) -> bytes:
    """Pure-Python multi-page A4 PDF builder embedding JPEG streams directly (DCTDecode)."""
    page_w, page_h = 595.28, 841.89  # A4 in points
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    # Reserve object 1 (Catalog) and 2 (Pages)
    objects.append(b"")
    objects.append(b"")
    page_ids: list[int] = []

    for jpg, is_color in pages:
        w, h = jpeg_dimensions(jpg)
        cspace = b"/DeviceRGB" if is_color else b"/DeviceGray"
        img_header = (
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
            f"/ColorSpace {cspace.decode()} /BitsPerComponent 8 "
            f"/Filter /DCTDecode /Length {len(jpg)} >>\nstream\n"
        ).encode("ascii")
        img_id = add_obj(img_header + jpg + b"\nendstream")

        content = f"q {page_w:.2f} 0 0 {page_h:.2f} 0 0 cm /Im0 Do Q\n".encode("ascii")
        content_id = add_obj(
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"endstream"
        )

        page_id = add_obj(
            (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
                f"/Resources << /XObject << /Im0 {img_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def is_ricoh_usb_connected() -> bool:
    """Check Linux sysfs for Ricoh SP 210SU (05ca:044f) without disturbing active USB transfers."""
    usb_root = Path("/sys/bus/usb/devices")
    if not usb_root.is_dir():
        return True  # Non-Linux dev host: fall back to CUPS state
    try:
        for dev in usb_root.iterdir():
            vid_file = dev / "idVendor"
            pid_file = dev / "idProduct"
            if vid_file.is_file() and pid_file.is_file():
                vid = vid_file.read_text(encoding="ascii", errors="ignore").strip().lower()
                pid = pid_file.read_text(encoding="ascii", errors="ignore").strip().lower()
                if vid == "05ca" and pid == "044f":
                    return True
    except OSError:
        return True
    return False


def get_printer_status() -> dict:
    env = get_cups_env()
    usb_connected = is_ricoh_usb_connected()
    status = {
        "printer": PRINTER_NAME,
        "state": "unknown",
        "message": "Unable to query CUPS",
        "accepting": False,
        "usbConnected": usb_connected,
        "scanning": SCAN_LOCK.locked(),
        "paused": False,
        "jobs": [],
    }
    try:
        res = subprocess.run(
            ["lpstat", "-p", PRINTER_NAME],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        out = (res.stdout + " " + res.stderr).strip()
        lower = out.lower()
        if "disabled" in lower or "paused" in lower:
            status["state"] = "offline"
            status["paused"] = True
            status["message"] = out.splitlines()[0] if out else "Queue paused"
        elif SCAN_LOCK.locked():
            status["state"] = "scanning"
            status["message"] = "Scanning document from flatbed glass…"
        elif not usb_connected:
            status["state"] = "offline"
            status["message"] = "Printer is powered off or unplugged (USB not detected)."
        elif "printing" in lower:
            status["state"] = "printing"
            status["message"] = out.splitlines()[0] if out else "Printing…"
        elif "warming" in lower:
            status["state"] = "warming"
            status["message"] = "Warming up…"
        elif "idle" in lower:
            status["state"] = "idle"
            status["message"] = "Ready — Ricoh SP 210SU connected over USB."
        else:
            status["message"] = out.splitlines()[0] if out else "Ready"

        acc = subprocess.run(
            ["lpstat", "-a", PRINTER_NAME],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        status["accepting"] = "accepting requests" in acc.stdout.lower()

        jobs = subprocess.run(
            ["lpstat", "-o", PRINTER_NAME],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        parsed_jobs = []
        for line in jobs.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^(\S+)\s+(.+?)\s+(\d+)\s+(.*)$", line)
            if m:
                parsed_jobs.append(
                    {
                        "id": m.group(1),
                        "owner": m.group(2).strip(),
                        "size": m.group(3),
                        "submitted": m.group(4).strip(),
                        "raw": line,
                    }
                )
            else:
                parts = line.split(None, 3)
                parsed_jobs.append(
                    {
                        "id": parts[0] if len(parts) > 0 else line,
                        "owner": parts[1] if len(parts) > 1 else "unknown",
                        "size": parts[2] if len(parts) > 2 else "",
                        "submitted": parts[3] if len(parts) > 3 else "",
                        "raw": line,
                    }
                )
        status["jobs"] = parsed_jobs
    except FileNotFoundError:
        status["state"] = "demo"
        status["message"] = "CUPS client (lpstat) not installed on this host"
    except Exception as exc:
        status["message"] = str(exc)
    return status


class PrintPortalHandler(BaseHTTPRequestHandler):
    server_version = "JiduPrintPortal/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/health":
            return self.send_json(200, {"ok": True})
        if parsed.path == "/api/status":
            if not check_auth(self.headers, query):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.send_json(200, get_printer_status())
        if parsed.path == "/api/scans":
            if not check_auth(self.headers, query):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.send_json(
                200,
                {
                    "pages": SCANS,
                    "maxPages": MAX_SCAN_PAGES,
                    "scanning": SCAN_LOCK.locked(),
                },
            )
        if parsed.path == "/api/scans/pdf":
            if not check_auth(self.headers, query):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_download_pdf()
        m_jpg = re.fullmatch(r"/api/scans/([a-f0-9]{12})/jpg", parsed.path)
        if m_jpg:
            if not check_auth(self.headers, query):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_download_jpg(m_jpg.group(1), download=query.get("dl", ["0"])[0] == "1")
        return self.serve_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/login":
            return self.handle_login()
        if parsed.path == "/api/logout":
            token = check_auth(self.headers)
            if token:
                SESSIONS.pop(token, None)
            return self.send_json(200, {"ok": True})
        if parsed.path == "/api/print":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_print()
        if parsed.path == "/api/jobs/cancel":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_cancel_job()
        if parsed.path == "/api/jobs/cancel-all":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_cancel_all()
        if parsed.path == "/api/printer/resume":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_resume_printer()
        if parsed.path == "/api/scan":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_scan()
        if parsed.path == "/api/scan/stop":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_stop_scan()
        if parsed.path == "/api/scans/delete":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_delete_scan()
        if parsed.path == "/api/scans/clear":
            if not check_auth(self.headers):
                return self.send_json(401, {"error": "Unauthorized"})
            return self.handle_clear_scans()
        return self.send_json(404, {"error": "Not found"})

    def handle_login(self) -> None:
        if not PRINT_PASSWORD:
            return self.send_json(
                500,
                {"error": "PRINT_PASSWORD is not configured on the server."},
            )
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 4096))
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return self.send_json(400, {"error": "Invalid JSON body"})

        client_ip = self.client_address[0]
        now = time.time()
        recent = [t for t in FAILED_LOGINS.get(client_ip, []) if now - t < LOCKOUT_WINDOW_SECONDS]
        if len(recent) >= MAX_FAILED_LOGINS:
            return self.send_json(429, {"error": "Too many failed attempts. Try again in a few minutes."})

        user = str(data.get("username", ""))
        password = str(data.get("password", ""))
        user_ok = hmac.compare_digest(user, PRINT_USER)
        pass_ok = hmac.compare_digest(password, PRINT_PASSWORD)
        if not (user_ok and pass_ok):
            recent.append(now)
            FAILED_LOGINS[client_ip] = recent
            return self.send_json(401, {"error": "Invalid username or password"})

        FAILED_LOGINS.pop(client_ip, None)
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = {"user": user, "exp": time.time() + SESSION_TTL}
        return self.send_json(
            200,
            {"token": token, "username": user, "expiresIn": SESSION_TTL},
        )

    def handle_cancel_job(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(min(length, 2048)).decode("utf-8"))
        except Exception:
            return self.send_json(400, {"error": "Invalid JSON body"})
        job_id = str(data.get("jobId", "")).strip()
        if not re.fullmatch(rf"{re.escape(PRINTER_NAME)}-\d+", job_id):
            return self.send_json(400, {"error": "Invalid job ID"})
        try:
            res = subprocess.run(
                ["cancel", job_id],
                env=get_cups_env(),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                return self.send_json(500, {"error": (res.stderr or res.stdout or "cancel failed").strip()})
            return self.send_json(200, {"ok": True, "message": f"Cancelled {job_id}"})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def handle_cancel_all(self) -> None:
        try:
            res = subprocess.run(
                ["cancel", "-a", PRINTER_NAME],
                env=get_cups_env(),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                return self.send_json(500, {"error": (res.stderr or res.stdout or "cancel-all failed").strip()})
            return self.send_json(200, {"ok": True, "message": "All queued jobs cancelled and cleared."})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def handle_resume_printer(self) -> None:
        try:
            res = subprocess.run(
                ["cupsenable", PRINTER_NAME],
                env=get_cups_env(),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                return self.send_json(500, {"error": (res.stderr or res.stdout or "cupsenable failed").strip()})
            return self.send_json(200, {"ok": True, "message": f"{PRINTER_NAME} resumed."})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def handle_scan(self) -> None:
        global SCAN_PROC, SCAN_CANCELLED
        if len(SCANS) >= MAX_SCAN_PAGES:
            return self.send_json(
                400,
                {
                    "error": f"Batch full ({MAX_SCAN_PAGES}/{MAX_SCAN_PAGES} pages). "
                    "Download as PDF/JPEG or clear to start a new document."
                },
            )
        if not SCAN_LOCK.acquire(blocking=False):
            return self.send_json(409, {"error": "A scan is already in progress. Please wait."})

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 2048)) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            data = {}

        mode = "gray" if str(data.get("mode", "color")).lower() in ("gray", "grey") else "color"
        dpi = 600 if str(data.get("dpi", "300")) == "600" else 300
        scan_id = secrets.token_hex(6)
        SCAN_DIR.mkdir(parents=True, exist_ok=True)
        out_path = SCAN_DIR / f"{scan_id}.jpg"
        SCAN_CANCELLED = False

        try:
            if not Path(SCAN_BIN).is_file():
                return self.send_json(500, {"error": f"Scanner binary not found at {SCAN_BIN}"})
            SCAN_PROC = subprocess.Popen(
                [SCAN_BIN, str(out_path), mode, str(dpi), "85"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            stdout, stderr = SCAN_PROC.communicate(timeout=120)
            rc = SCAN_PROC.returncode
            if SCAN_CANCELLED:
                out_path.unlink(missing_ok=True)
                return self.send_json(200, {"ok": False, "cancelled": True, "error": "Scan stopped by user."})
            if rc != 0 or not out_path.is_file():
                out_path.unlink(missing_ok=True)
                err = (stderr or stdout or "Scan failed").strip()
                return self.send_json(500, {"error": err})

            entry = {
                "id": scan_id,
                "mode": mode,
                "dpi": dpi,
                "size": out_path.stat().st_size,
                "created": time.strftime("%H:%M:%S"),
            }
            SCANS.append(entry)
            return self.send_json(200, {"ok": True, "page": entry, "pages": SCANS, "maxPages": MAX_SCAN_PAGES})
        except subprocess.TimeoutExpired:
            if SCAN_PROC:
                SCAN_PROC.kill()
                SCAN_PROC.communicate()
            out_path.unlink(missing_ok=True)
            return self.send_json(504, {"error": "Scan timed out."})
        except Exception as exc:
            out_path.unlink(missing_ok=True)
            return self.send_json(500, {"error": str(exc)})
        finally:
            SCAN_PROC = None
            SCAN_LOCK.release()

    def handle_stop_scan(self) -> None:
        global SCAN_CANCELLED
        proc = SCAN_PROC
        if not proc or proc.poll() is not None:
            return self.send_json(200, {"ok": True, "message": "No active scan to stop."})
        SCAN_CANCELLED = True
        try:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        except OSError:
            pass
        return self.send_json(200, {"ok": True, "message": "Scan stopped."})

    def handle_download_jpg(self, scan_id: str, download: bool = False) -> None:
        entry = next((p for p in SCANS if p["id"] == scan_id), None)
        path = SCAN_DIR / f"{scan_id}.jpg"
        if not entry or not path.is_file():
            return self.send_json(404, {"error": "Scan not found"})
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if download:
            idx = SCANS.index(entry) + 1
            self.send_header("Content-Disposition", f'attachment; filename="scan_page_{idx}.jpg"')
        self.end_headers()
        self.wfile.write(data)

    def handle_download_pdf(self) -> None:
        if not SCANS:
            return self.send_json(404, {"error": "No scanned pages available."})
        pages: list[tuple[bytes, bool]] = []
        for entry in SCANS:
            path = SCAN_DIR / f"{entry['id']}.jpg"
            if path.is_file():
                pages.append((path.read_bytes(), entry.get("mode") != "gray"))
        if not pages:
            return self.send_json(404, {"error": "Scanned files missing."})
        pdf_bytes = build_pdf_from_jpegs(pages)
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(pdf_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f'attachment; filename="scan_{len(pages)}pages.pdf"')
        self.end_headers()
        self.wfile.write(pdf_bytes)

    def handle_delete_scan(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(min(length, 1024)).decode("utf-8"))
            scan_id = str(data.get("id", "")).strip()
        except Exception:
            return self.send_json(400, {"error": "Invalid JSON body"})
        idx = next((i for i, p in enumerate(SCANS) if p["id"] == scan_id), None)
        if idx is None:
            return self.send_json(404, {"error": "Scan not found"})
        SCANS.pop(idx)
        (SCAN_DIR / f"{scan_id}.jpg").unlink(missing_ok=True)
        return self.send_json(200, {"ok": True, "pages": SCANS, "maxPages": MAX_SCAN_PAGES})

    def handle_clear_scans(self) -> None:
        for entry in list(SCANS):
            (SCAN_DIR / f"{entry['id']}.jpg").unlink(missing_ok=True)
        SCANS.clear()
        return self.send_json(200, {"ok": True, "pages": [], "maxPages": MAX_SCAN_PAGES})

    def handle_print(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_json(400, {"error": "Invalid Content-Length"})
        if length <= 0 or length > MAX_UPLOAD_BYTES + 1024 * 1024:
            return self.send_json(
                413,
                {"error": f"File too large (max {MAX_UPLOAD_MB} MB)"},
            )

        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            return self.send_json(400, {"error": "Expected multipart/form-data"})

        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": ctype,
                "CONTENT_LENGTH": str(length),
            },
        )
        if "file" not in form:
            return self.send_json(400, {"error": "Missing file field"})
        file_item = form["file"]
        if not getattr(file_item, "filename", ""):
            return self.send_json(400, {"error": "Empty filename"})

        orig_name = Path(file_item.filename).name
        ext = Path(orig_name).suffix.lower()
        if ext not in ALLOWED_EXTS:
            return self.send_json(
                400,
                {"error": f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTS))}"},
            )

        try:
            copies = max(1, min(20, int(form.getfirst("copies", "1"))))
        except ValueError:
            copies = 1

        page_size = form.getfirst("pageSize", "A4")
        if page_size not in ALLOWED_PAPER_SIZES:
            page_size = "A4"

        fit_to_page = form.getfirst("fitToPage", "true").lower() == "true"
        toner_save = form.getfirst("tonerSave", "false").lower() == "true"
        page_ranges = form.getfirst("pageRanges", "").strip()
        if page_ranges and page_ranges.lower() != "all":
            clean_ranges = page_ranges.replace(" ", "")
            if not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", clean_ranges):
                return self.send_json(
                    400,
                    {"error": "Invalid page range. Use examples like: 1, 1-3, or 1,3,5"},
                )
        else:
            clean_ranges = ""

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                shutil.copyfileobj(file_item.file, tmp)
                size = tmp_path.stat().st_size

            if size == 0 or size > MAX_UPLOAD_BYTES:
                return self.send_json(
                    400,
                    {"error": f"Invalid file size (must be 1 byte to {MAX_UPLOAD_MB} MB)"},
                )

            cmd = [
                "lp",
                "-d", PRINTER_NAME,
                "-n", str(copies),
                "-t", orig_name[:64],
                "-o", f"media={page_size}",
            ]
            if fit_to_page:
                cmd.extend(["-o", "fit-to-page"])
            if toner_save:
                cmd.extend(["-o", "TonerSave=True"])
            if clean_ranges:
                cmd.extend(["-o", f"page-ranges={clean_ranges}"])
            cmd.append(str(tmp_path))

            res = subprocess.run(
                cmd,
                env=get_cups_env(),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "lp failed").strip()
                return self.send_json(500, {"error": err})

            return self.send_json(
                200,
                {
                    "ok": True,
                    "message": res.stdout.strip() or "Job submitted",
                    "filename": orig_name,
                    "copies": copies,
                    "pageSize": page_size,
                    "pageRanges": clean_ranges or "All",
                },
            )
        except FileNotFoundError:
            return self.send_json(500, {"error": "CUPS command 'lp' is not installed on this host."})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})
        finally:
            if tmp_path and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def serve_static(self, req_path: str) -> None:
        if not WEB_DIST.is_dir():
            return self.send_json(
                503,
                {"error": "Frontend not built. Run 'npm install && npm run build' inside web/."},
            )
        rel = req_path.lstrip("/")
        if not rel or rel.endswith("/"):
            rel = "index.html"
        target = (WEB_DIST / rel).resolve()
        if not str(target).startswith(str(WEB_DIST.resolve())):
            return self.send_json(403, {"error": "Forbidden"})
        if not target.is_file():
            target = WEB_DIST / "index.html"
        data = target.read_bytes()
        ctype, _ = mimetypes.guess_type(str(target))
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)


class TLSThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    ssl_context: ssl.SSLContext | None = None

    def process_request_thread(self, request, client_address) -> None:
        if self.ssl_context is not None:
            try:
                request.settimeout(10)
                request = self.ssl_context.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)


def load_existing_scans() -> None:
    if not SCAN_DIR.is_dir():
        return
    for p in sorted(SCAN_DIR.glob("*.jpg"), key=lambda x: x.stat().st_mtime):
        scan_id = p.stem
        if not re.fullmatch(r"[a-f0-9]{12}", scan_id):
            continue
        if any(e["id"] == scan_id for e in SCANS):
            continue
        if len(SCANS) >= MAX_SCAN_PAGES:
            break
        SCANS.append(
            {
                "id": scan_id,
                "mode": "color",
                "dpi": 300,
                "size": p.stat().st_size,
                "created": time.strftime("%H:%M:%S", time.localtime(p.stat().st_mtime)),
            }
        )


def main() -> None:
    load_existing_scans()
    if not PRINT_PASSWORD:
        print("WARNING: PRINT_PASSWORD is empty. Set it in server/.env before exposing the portal.")
    server = TLSThreadingHTTPServer((HOST, PORT), PrintPortalHandler)
    scheme = "http"
    if TLS_CERT and TLS_KEY and Path(TLS_CERT).is_file() and Path(TLS_KEY).is_file():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=TLS_CERT, keyfile=TLS_KEY)
        server.ssl_context = ctx
        scheme = "https"
    print(f"JIDU Print Portal listening on {scheme}://{HOST}:{PORT} -> printer '{PRINTER_NAME}'", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
