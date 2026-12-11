"""Flask routes. Public: verify (the home page). Signed in as a university: issue, list and
revoke its own diplomas. Signed in as the KAA: accreditations. See app/accounts.py."""
import json
import hmac
import os
import re
import secrets
import socket
from functools import wraps
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # before importing registry, which reads REGISTRY_URL

import qrcode  # noqa: E402
from flask import (Flask, Response, abort, flash, jsonify, redirect,  # noqa: E402
                   render_template, request, send_from_directory, session, url_for)

from app import accounts, accreditation, chain, digital, registry, verify  # noqa: E402

APP_DIR = Path(__file__).resolve().parent
DATA_FILE = APP_DIR.parent / "data" / "diplomas.json"
QR_DIR = APP_DIR / "static" / "qr"
SCAN_DIR = APP_DIR.parent / "data" / "scans"  # photos of paper diplomas (personal data: not in git)
PORT = int(os.getenv("PORT", "5000"))

app = Flask(__name__)
# SECRET_KEY signs the session cookie (the KAA login). Without one in .env a random key is used,
# so logins simply end when the app restarts; a fixed, guessable default would let anyone forge one.
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # uploads: a diploma PDF is ~100 KB


@app.template_global()
def static_v(filename: str) -> str:
    """Static URL with the file's modification time, so browsers never run an old copy."""
    try:
        v = int((APP_DIR / "static" / filename).stat().st_mtime)
    except OSError:
        v = 0
    return url_for("static", filename=filename, v=v)


# --- SIGN-IN (universities and the KAA); verification stays public ---

def csrf_token() -> str:
    """One token per session, checked on every form that changes something."""
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token
app.jinja_env.globals["kaa_csrf"] = csrf_token  # older templates


@app.context_processor
def inject_account():
    account = session.get("account")
    return {"account": account, "role": (account or {}).get("role")}


def current_account() -> dict:
    return session.get("account") or {}


def _wants_json() -> bool:
    return request.args.get("format") == "json" or request.headers.get("Accept", "").startswith("application/json")


def _safe_next(target: str, default: str) -> str:
    """Only redirect to a path on this site after signing in."""
    return target if target and target.startswith("/") and not target.startswith("//") else default


def role_required(role: str):
    """Only a signed-in account of this role ('university' or 'kaa'); POSTs need the CSRF token."""
    def decorator(view_fn):
        @wraps(view_fn)
        def wrapper(*args, **kwargs):
            if current_account().get("role") != role:
                if _wants_json():
                    return jsonify(ok=False, errors=["Your session has ended. Sign in again."]), 401
                nxt = request.full_path.rstrip("?") if request.method == "GET" else None
                return redirect(url_for("login", role=role, next=nxt))
            if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf", ""), csrf_token()):
                msg = "The form expired. Reload the page and try again."
                if _wants_json():
                    return jsonify(ok=False, errors=[msg]), 400
                flash(msg, "error")
                return redirect(request.referrer or url_for("index"))
            return view_fn(*args, **kwargs)
        return wrapper
    return decorator


university_required = role_required("university")
kaa_required = role_required("kaa")


@app.route("/")
def index():
    """The home page is public: anyone can check a diploma."""
    return verify_form()


@app.route("/login", methods=["GET", "POST"])
def login():
    role = request.values.get("role", "university")
    role = role if role in ("university", "kaa") else "university"
    codes = [(c, accounts.label(c)) for c in accounts.university_codes()]
    page = lambda status=200: (render_template("login.html", tab=role, codes=codes,  # noqa: E731
                                               kaa_enabled=accounts.kaa_enabled(),
                                               code=request.form.get("code", "")), status)
    if request.method == "GET":
        return page()
    if not hmac.compare_digest(request.form.get("csrf", ""), csrf_token()):
        flash("The form expired. Please try again.", "error")
        return page(400)
    password = request.form.get("password", "")
    if role == "kaa":
        if not accounts.check_kaa(password):
            flash("Wrong password." if accounts.kaa_enabled() else "The KAA portal is turned off on this server.",
                  "error")
            return page(401)
        account = {"role": "kaa", "code": "KAA", "institution": accreditation.KAA_NAME}
        home = url_for("accreditations")
    else:
        code = request.form.get("code", "").upper()
        if not accounts.check_university(code, password):
            flash("Wrong institution or password.", "error")
            return page(401)
        account = accounts.university(code)
        if not account:
            flash(f"The KAA has not accredited {code}, so it cannot sign in to issue diplomas.", "error")
            return page(403)
        home = url_for("issue")
    session.clear()
    session["account"] = account
    return redirect(_safe_next(request.args.get("next", ""), home))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have signed out.", "info")
    return redirect(url_for("index"))


# --- ISSUER ---

# The shared diploma format (agreed with the verifier; do not change the field names).
# This order is the order of the form and of the JSON preview; JCS sorts keys anyway.
DIPLOMA_FIELDS = digital.DIPLOMA_FIELDS
DEGREES = ("Bachelor", "Master", "PhD")
GRADE_MIN, GRADE_MAX = 6.0, 10.0

# The Registry does not accept parallel registrations: one lock for diplomas and accreditations.
_registry_lock = registry.LOCK


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_diploma(form: dict, accreditation_id: str) -> dict:
    """The exact JSON that is registered as version 1 of the TAR. "accreditation" links it to the
    institution's KAA accreditation; it is part of the checksum, so it cannot be swapped later."""
    return {"type": "Diploma", **{f: form[f] for f in DIPLOMA_FIELDS}, "status": "valid",
            "accreditation": accreditation_id}


def validate(form: dict, store: dict) -> list:
    """Returns error messages; also normalises the grade ('8,7' -> '8.7')."""
    missing = [f for f in DIPLOMA_FIELDS if not form[f]]
    if missing:
        names = {"diplomaNumber": "diploma number", "holder": "full name", "institution": "institution",
                 "faculty": "faculty", "program": "program", "degree": "degree",
                 "graduationDate": "graduation date", "grade": "average grade"}
        return [f"Please fill in: {', '.join(names[f] for f in missing)}."]
    errors = []
    if form["degree"] not in DEGREES:
        errors.append(f"Degree must be one of: {', '.join(DEGREES)}.")
    try:
        date.fromisoformat(form["graduationDate"])
    except ValueError:
        errors.append("Graduation date must be a date (YYYY-MM-DD).")
    form["grade"] = form["grade"].replace(",", ".")
    try:
        grade = float(form["grade"])
        if not GRADE_MIN <= grade <= GRADE_MAX:
            raise ValueError
    except ValueError:
        errors.append(f"The average grade must be a number from {GRADE_MIN} to {GRADE_MAX}, e.g. 8.7.")
    number = form["diplomaNumber"].casefold()
    if any(view(e)["diplomaNumber"].casefold() == number for e in store.values()):
        errors.append(f"Diploma number {form['diplomaNumber']} has already been issued.")
    return errors


def view(entry: dict) -> dict:
    """One store entry as the pages need it. Entries made before the shared format
    (student_name, field_of_study, ...) are read too."""
    p = entry.get("payload", {})
    issued_at = entry.get("issued_at") or p.get("issued_at")
    versions = entry.get("versions") or [{"version": 1, "status": "valid", "at": issued_at, "method": "POST"}]
    if entry.get("revoked") and len(versions) == 1:
        versions.append({"version": 2, "status": "revoked", "at": entry.get("revoked_at"),
                         "reason": entry.get("reason"), "method": "PUT"})
    return {
        "holder": p.get("holder") or p.get("student_name", ""),
        "diplomaNumber": p.get("diplomaNumber") or p.get("student_id", ""),
        "institution": p.get("institution", ""),
        "faculty": p.get("faculty", ""),
        "program": p.get("program") or p.get("field_of_study", ""),
        "degree": p.get("degree", ""),
        "graduationDate": p.get("graduationDate") or p.get("graduation_date", ""),
        "grade": p.get("grade", ""),
        "status": "revoked" if entry.get("revoked") else "valid",
        "issued_at": issued_at,
        "checksum": entry.get("checksum") or verify.checksum(p),
        "versions": versions,
        "reason": entry.get("reason"),
        "scan": entry.get("scan"),
        "accreditation": p.get("accreditation"),
    }


def save_scan(number: str, data: bytes) -> str:
    """Keep the scan of the paper diploma; returns its file name in data/scans."""
    ext = ".png" if data.startswith(b"\x89PNG") else ".webp" if data.startswith(b"RIFF") else ".jpg"
    name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in number) + ext
    SCAN_DIR.mkdir(parents=True, exist_ok=True)
    (SCAN_DIR / name).write_bytes(data)
    return name


def chain_id(tar_id: str) -> str:
    """urn:tar:eip155.31337:0x... -> 31337"""
    parts = tar_id.split(":")
    return parts[2].split(".")[-1] if len(parts) > 3 else "?"


# ---------- issuer's local store: data/diplomas.json, tar_id -> entry ----------
# entry = {payload (version 1), issued_at, checksum, versions: [...], revoked, revoked_at, reason}

def load_store() -> dict:
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return {}


def save_store(store: dict) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")


def lan_ip() -> str:
    """This laptop's address on the Wi-Fi (no packet is sent by a UDP connect)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def base_url() -> str:
    """Base URL put in QR codes. A phone cannot open 'localhost' (that is the phone itself),
    so unless APP_BASE_URL names a real host, the laptop's Wi-Fi address is used."""
    url = os.getenv("APP_BASE_URL", "").rstrip("/")
    if not url or "localhost" in url or "127.0.0.1" in url:
        return f"http://{lan_ip()}:{PORT}"
    return url


def qr_path(tar_id: str) -> str:
    # TAR ids contain ':' which Windows does not allow in file names. The verification page also
    # builds QR files for ids typed by visitors, so anything but letters, digits, '.', '_', '-'
    # becomes '_' (no '/' or '\' can reach the file system).
    return f"qr/{re.sub(r'[^A-Za-z0-9._-]', '_', tar_id)}.png"


def diploma_card(payload: dict, tar_id: str, checksum: str, version, state: str, acc: dict = None) -> dict:
    """Everything the 3D diploma card (_diploma_card.html) shows, for both the university's
    diploma page and the verification result. state: valid | revoked | tampered | not_accredited.
    acc: accreditation.summary() of the accreditation the diploma points to, if known."""
    p = payload or {}
    brand = institutions.for_diploma(p)
    institution = p.get("institution", "")
    initials = "".join(w[0] for w in institution.split() if w[:1].isupper())[:3]
    accredited = None
    if p.get("accreditation") or state == "not_accredited":
        a = acc or {}
        texts = {"accredited": f"✓ Accredited by KAA · valid until {a.get('validUntil')}",
                 "revoked": f"KAA accreditation revoked on {a.get('revokedAt') or '—'}",
                 "expired": f"KAA accreditation expired on {a.get('validUntil')}"}
        ok = a.get("state") == "accredited" and state != "not_accredited"
        accredited = {"ok": ok, "text": texts.get(a.get("state")) if a and state != "not_accredited"
                      else "✕ Not accredited by the KAA"}
        if accredited["text"] is None:
            accredited["text"] = "KAA accreditation could not be confirmed"
    address = tar_id.rsplit(":", 1)[-1]
    return {
        "holder": p.get("holder") or p.get("student_name", ""),
        "institution": institution,
        "faculty": p.get("faculty", ""),
        "program": p.get("program") or p.get("field_of_study", ""),
        "degree": p.get("degree", ""),
        "grade": p.get("grade", ""),
        "graduationDate": p.get("graduationDate") or p.get("graduation_date", ""),
        "diplomaNumber": p.get("diplomaNumber") or p.get("student_id", ""),
        "tar_id": tar_id,
        "tar_short": f"urn:tar:…:{address[:6]}…{address[-4:]}" if len(address) > 12 else tar_id,
        "checksum": checksum or "",
        "checksum_short": f"{checksum[:10]}…{checksum[-6:]}" if checksum and len(checksum) > 20 else (checksum or "—"),
        "version": version or 1,
        "qr": make_qr(tar_id),
        "state": state,
        "seal": brand.get("short") or (acc or {}).get("code") or initials or "✓",
        "color": brand.get("color") or "#0B1F3A",
        "accredited": accredited,
        "uid": re.sub(r"[^A-Za-z0-9]", "", address)[-10:] or "card",
    }


def make_qr(tar_id: str) -> str:
    QR_DIR.mkdir(parents=True, exist_ok=True)
    path = qr_path(tar_id)
    qrcode.make(f"{base_url()}/verify/{tar_id}").save(APP_DIR / "static" / path)
    return path


def render_issue(form: dict, store: dict, status: int = 200):
    # The signed-in institution's accreditations (live from the Registry), the ways its name may
    # be written, and the issued numbers, so the page can pre-check the form; the server checks
    # everything again on POST.
    account = current_account()
    accs = [accreditation.summary(a) for a in accreditation.for_institution(account["institution"])]
    numbers = [view(e)["diplomaNumber"] for e in store.values()]
    return render_template("issue.html", form=form, degrees=DEGREES, fields=DIPLOMA_FIELDS,
                           accreditations=accs, issued_numbers=numbers,
                           own_names=sorted(accounts.names_of(account["code"])),
                           reset=any(a["state"] == "missing" for a in accs)), status


def own_entry(tar_id: str) -> dict:
    """A diploma of the signed-in university, or 404 (another institution's diplomas do not exist
    for it, so their ids are not even confirmed)."""
    entry = load_store().get(tar_id)
    if not entry or not accounts.owns(entry.get("payload", {}), current_account()["code"]):
        abort(404)
    return entry


SEARCH_FIELDS = ("holder", "diplomaNumber", "program", "faculty", "institution", "degree", "graduationDate")


@app.route("/diplomas")
@university_required
def diplomas():
    """Dashboard of the signed-in university's diplomas, with search (q) and a status filter.
    The page also filters live in the browser; these parameters make it work without JS."""
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "all")
    code = current_account()["code"]
    rows = sorted(((tar_id, view(e)) for tar_id, e in load_store().items()
                   if accounts.owns(e.get("payload", {}), code)),
                  key=lambda item: item[1]["issued_at"] or "", reverse=True)
    counts = {"all": len(rows),
              "valid": sum(1 for _, d in rows if d["status"] == "valid"),
              "revoked": sum(1 for _, d in rows if d["status"] == "revoked")}
    words = q.casefold().split()
    shown = [(t, d) for t, d in rows
             if (status == "all" or d["status"] == status)
             and all(any(w in str(d[f]).casefold() for f in SEARCH_FIELDS) for w in words)]
    return render_template("diplomas.html", rows=rows, shown=shown, counts=counts, q=q, status=status,
                           search_fields=SEARCH_FIELDS)


@app.route("/issue", methods=["GET", "POST"])
@university_required
def issue():
    store = load_store()
    if request.method == "GET":
        return render_issue({}, store)

    # JSON mode (issue-animate.js): same checks and registration, answered with JSON instead
    # of a redirect. A plain form POST (no JavaScript) works exactly as before.
    want_json = request.args.get("format") == "json" or \
        request.headers.get("Accept", "").startswith("application/json")
    form = {f: request.form.get(f, "").strip() for f in DIPLOMA_FIELDS}
    # The institution is the signed-in account's, never what the form says.
    account = current_account()
    form["institution"] = account["institution"]
    paper = " ".join(request.form.get("paperInstitution", "").split())  # read from the scanned paper

    def fail(errors: list, status: int):
        if want_json:
            return jsonify(ok=False, errors=errors), status
        for e in errors:
            flash(e, "error")
        return render_issue(form, store, status)

    if paper and not accounts.is_own_institution(paper, account["code"]):
        return fail([f"This diploma was issued by {paper}. You are signed in as {account['institution']} "
                     "and can only issue your own institution's diplomas."], 403)
    errors = validate(form, store)
    scan = request.files.get("scan")  # photo/scan of the paper diploma, if one was scanned
    scan_bytes = scan.read() if scan and scan.filename else b""
    if scan_bytes and not scan_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG", b"RIFF")):
        errors.append("The scanned file is not a photo (JPG or PNG).")
    if errors:
        return fail(errors, 400)
    try:
        acc = accreditation.check_for_issue(form["institution"], form["program"])
    except accreditation.AccreditationError as exc:
        return fail([str(exc)], 403)

    payload = build_diploma(form, acc["id"])
    if not _registry_lock.acquire(blocking=False):
        return fail(["Another diploma is being issued right now. Wait a few seconds and try again."], 409)
    try:
        tar = registry.create_tar(payload)
    except registry.Unreachable as exc:
        return fail([str(exc)], 503)
    except registry.RegistryError as exc:
        return fail([str(exc)], 502)
    finally:
        _registry_lock.release()

    issued_at = now_iso()
    local_sum = verify.checksum(payload)
    registry_sum = verify.normalize(tar.get("checksum", "")) or local_sum
    store[tar["id"]] = {
        "payload": payload,
        "issued_at": issued_at,
        "checksum": registry_sum,
        "versions": [{"version": tar.get("version", 1), "status": "valid", "at": issued_at,
                      "checksum": registry_sum, "method": "POST"}],
        "revoked": False,
        "scan": save_scan(form["diplomaNumber"], scan_bytes) if scan_bytes else None,
    }
    save_store(store)
    make_qr(tar["id"])
    target = url_for("diploma", tar_id=tar["id"], new=1)
    if want_json:
        try:
            block = chain.block_number()
        except chain.ChainError:
            block = None
        # The browser compares this checksum with the one it computed before sending.
        return jsonify(ok=True, id=tar["id"], checksum=registry_sum, version=tar.get("version", 1),
                       block=block, redirect=target)
    if registry_sum != local_sum:
        # The first shared test of the plan: our checksum() must equal the Registry's.
        flash(f"Warning: the Registry's checksum ({registry_sum[:12]}…) differs from "
              f"checksum() ({local_sum[:12]}…). Verification will report this diploma as tampered.", "error")
    return redirect(target)


@app.route("/diploma/<tar_id>.json")
@university_required
def diploma_json(tar_id):
    """The registered version 1, exactly as the employer receives it."""
    entry = own_entry(tar_id)
    number = view(entry)["diplomaNumber"] or "diploma"
    body = json.dumps(entry["payload"], indent=2, ensure_ascii=False)
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{number}.json"'})


@app.route("/diploma/<tar_id>.pdf")
@university_required
def diploma_pdf(tar_id):
    """The digital diploma: what the graduate sends to an employer together with the TAR ID."""
    entry = own_entry(tar_id)
    d = view(entry)
    qr = APP_DIR / "static" / make_qr(tar_id)
    body = digital.make_pdf(entry["payload"], tar_id, d["checksum"], f"{base_url()}/verify/{tar_id}", qr)
    number = d["diplomaNumber"] or "diploma"
    return Response(body, mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{number}.pdf"'})


@app.route("/diploma/<tar_id>/scan")
@university_required
def paper_scan(tar_id):
    """The scan of the paper diploma, kept in data/scans (private, not in git)."""
    entry = own_entry(tar_id)
    name = entry.get("scan")
    if not name or not (SCAN_DIR / name).is_file():
        abort(404)
    return send_from_directory(SCAN_DIR, name)


@app.route("/diploma/<tar_id>")
@university_required
def diploma(tar_id):
    entry = own_entry(tar_id)
    d = view(entry)
    # The Registry is the source of truth for the latest version; the local copy is the fallback.
    live = None
    try:
        tar = registry.get_tar(tar_id)
        live = {"version": tar.get("version") or len(d["versions"]), "checksum": verify.normalize(tar.get("checksum", "")),
                "status": (tar.get("data") or {}).get("status", "valid")}
    except registry.RegistryError:
        pass
    qr = make_qr(tar_id)  # rebuilt each time: the laptop's Wi-Fi address can change
    payload = entry.get("payload", {})
    acc = None
    if payload.get("accreditation"):
        acc = accreditation.summary(accreditation.get(payload["accreditation"]))
    revoked = d["status"] == "revoked" or (live and live["status"] == "revoked")
    card = diploma_card(payload, tar_id, live["checksum"] if live else d["checksum"],
                        live["version"] if live else len(d["versions"]), "revoked" if revoked else "valid", acc)
    return render_template("diploma.html", tar_id=tar_id, d=d, live=live, qr=qr, card=card,
                           chain=chain_id(tar_id), just_issued=request.args.get("new") == "1",
                           verify_url=f"{base_url()}/verify/{tar_id}")


@app.route("/revoke/<tar_id>", methods=["POST"])
@university_required
def revoke(tar_id):
    own_entry(tar_id)
    store = load_store()
    entry = store[tar_id]
    if view(entry)["status"] == "revoked":
        flash("This diploma has already been revoked.", "error")
        return redirect(url_for("diploma", tar_id=tar_id))
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("Write the reason for revoking; anyone who checks the diploma will see it.", "error")
        return redirect(url_for("diploma", tar_id=tar_id))

    revoked_at = now_iso()
    # Version 2 = version 1 + status and reason. Version 1 stays readable on-chain.
    revoked = {**entry["payload"], "status": "revoked", "revokedAt": revoked_at,
               "revocationReason": reason}
    if not _registry_lock.acquire(blocking=False):
        flash("Another diploma is being saved right now. Wait a few seconds and try again.", "error")
        return redirect(url_for("diploma", tar_id=tar_id))
    try:
        tar = registry.update_tar(tar_id, revoked)
    except registry.RegistryError as exc:
        flash(str(exc), "error")
        return redirect(url_for("diploma", tar_id=tar_id))
    finally:
        _registry_lock.release()

    entry.setdefault("versions", view(entry)["versions"])
    entry["versions"].append({"version": tar.get("version", len(entry["versions"]) + 1),
                              "status": "revoked", "at": revoked_at, "reason": reason,
                              "checksum": verify.normalize(tar.get("checksum", "")), "method": "PUT"})
    entry.update(revoked=True, revoked_at=revoked_at, reason=reason)
    save_store(store)
    flash("The diploma has been revoked. Anyone who checks it will see the reason.", "success")
    return redirect(url_for("diploma", tar_id=tar_id))


@app.template_filter("datetime")
def fmt_datetime(value):
    """'2026-12-07T14:02:00+00:00' -> '7 Dec 2026, 15:02' (local time)."""
    if not value:
        return "—"
    try:
        d = datetime.fromisoformat(str(value)).astimezone()
    except ValueError:
        return value
    return f"{d.day} {d.strftime('%b %Y, %H:%M')}"


# --- KAA (accreditation portal) ---
# The Kosovo Accreditation Agency registers each accredited institution as a TAR and keeps the
# trust list data/accreditations.json (see app/accreditation.py). Sign in as the KAA at /login.

@app.route("/accreditation/login")
def kaa_login():
    """Old address of the KAA sign-in."""
    return redirect(url_for("login", role="kaa"))


@app.route("/accreditation", methods=["GET", "POST"])
@kaa_required
def accreditations():
    form = {}
    if request.method == "POST":
        form = {k: " ".join(request.form.get(k, "").split())
                for k in ("institution", "code", "decision", "validFrom", "validUntil")}
        form["code"] = form["code"].upper()
        form["programs_text"] = request.form.get("programs", "")
        form["programs"] = accreditation.parse_programs(form["programs_text"])
        errors = accreditation.validate(form)
        if not errors:
            try:
                tar = accreditation.register(accreditation.build(form))
                flash(f"{form['institution']} is now accredited. Its TAR ID goes into every diploma it issues: "
                      f"{tar['id']}", "success")
                return redirect(url_for("accreditations"))
            except registry.RegistryError as exc:
                errors = [str(exc)]
        for e in errors:
            flash(e, "error")
    rows = accreditation.list_all()
    return render_template("kaa.html", rows=rows, form=form, kaa_name=accreditation.KAA_NAME,
                           reset=any(r["state"] == "missing" for r in rows),
                           reset_hint=accreditation.RESET_HINT), (400 if request.method == "POST" else 200)


@app.route("/accreditation/<tar_id>/revoke", methods=["POST"])
@kaa_required
def revoke_accreditation(tar_id):
    if not accreditation.is_trusted(tar_id):
        abort(404)
    reason = " ".join(request.form.get("reason", "").split())
    if not reason:
        flash("Write the reason for revoking the accreditation.", "error")
        return redirect(url_for("accreditations"))
    try:
        accreditation.revoke(tar_id, reason)
        flash("Accreditation revoked. The institution can no longer issue diplomas; diplomas issued "
              "before today stay authentic and show that the accreditation was revoked since.", "success")
    except (accreditation.AccreditationError, registry.RegistryError) as exc:
        flash(str(exc), "error")
    return redirect(url_for("accreditations"))


# --- VERIFIER ---

from app import institutions  # noqa: E402


@app.template_filter("nicedate")
def nicedate(value, short=False):
    """'2025-07-15' or '2025-07-15T10:00:00+00:00' -> '15 July 2025' ('15 Jul 2025' if short)."""
    if not value:
        return "—"
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return value
    return f"{d.day} {d.strftime('%b' if short else '%B')} {d.year}"


def _uv_accreditation(result: dict, registered: dict):
    """The KAA line of the UV layer, from what the verification found (or the TAR's own link)."""
    if result["status"] == "not_accredited":
        return "Not accredited by the KAA"
    acc = (result.get("trust") or {}).get("accreditation")
    if not acc and registered.get("accreditation"):
        if not accreditation.is_trusted(registered["accreditation"]):
            return "Not accredited by the KAA"
        acc = accreditation.summary(accreditation.get(registered["accreditation"]))
    if not acc:
        return None if not registered.get("accreditation") else "KAA accreditation could not be checked"
    return {"accredited": f"KAA · valid until {acc.get('validUntil')}",
            "revoked": f"KAA accreditation revoked on {acc.get('revokedAt') or '—'}",
            "expired": f"KAA accreditation expired on {acc.get('validUntil')}"}.get(
                acc.get("state"), "KAA accreditation could not be checked")


def build_uv(result: dict) -> dict:
    """The hidden "UV" security layer of the result page. Built only from the TAR as the Registry
    serves it, already checked against the smart contract by verify(); never from the uploaded PDF
    or the printed diploma, so a forger cannot put anything into it. Public on-chain data only."""
    if result["status"] == "error":
        return None
    if result["status"] == "not_found":
        return {"state": "not_found", "tar_id": None, "checksum": None, "version": None,
                "accreditation": None, "fields": {}, "revoked": None}
    registered = result.get("registered")
    history = result.get("history") or []
    sums = result.get("chain_sums") or [h.get("checksum") for h in history]
    base = {"tar_id": result["tar_id"], "checksum": (sums[-1] if sums else None),
            "version": len(history) or None, "revoked": None}
    if registered is None:
        # the Registry's data did not match the smart contract: there is nothing trustworthy to show
        return {**base, "state": "mismatch", "accreditation": None, "fields": {},
                "note": "The Registry's copy does not match the blockchain"}
    shown = result.get("diploma") or {}
    clean = lambda v: "" if v is None else str(v).strip()  # noqa: E731
    fields = {f: {"ok": clean(shown.get(f)) == clean(registered.get(f)), "chain": clean(registered.get(f))}
              for f in DIPLOMA_FIELDS}
    latest = result.get("latest_data") or {}
    if latest.get("status") == "revoked":
        state = "revoked"
        base["revoked"] = {"date": (latest.get("revokedAt") or "")[:10],
                           "reason": latest.get("revocationReason") or "no reason given"}
    else:
        state = "match" if all(v["ok"] for v in fields.values()) else "mismatch"
    return {**base, "state": state, "accreditation": _uv_accreditation(result, registered), "fields": fields}


def render_result(result: dict):
    diploma = result.get("diploma") or {}
    address = result.get("contract", "")
    explorer = os.getenv("EXPLORER_URL", "").rstrip("/")  # e.g. a testnet explorer; none for the local chain
    now = datetime.now()
    card = None
    # an uploaded diploma whose TAR id does not exist is still shown, so the UV lamp can show it is not on the chain
    if diploma and result["status"] != "error":
        state = {"tampered": "tampered", "revoked": "revoked", "not_found": "not_found",
                 "not_accredited": "not_accredited"}.get(result["status"], "valid")
        trust = result.get("trust") or {}
        card = diploma_card(diploma, result["tar_id"], result.get("local_hash", ""),
                            result.get("matched_version") or len(result.get("history", [])), state,
                            trust.get("accreditation"))
    return render_template(
        "result.html",
        card=card,
        uv=build_uv(result) if card else None,
        inst=institutions.for_diploma(diploma),
        checked_at=f"{now.day} {now.strftime('%b %Y, %H:%M')}",
        tar_short=f"{result['tar_id'].rsplit(':', 1)[0]}:{address[:6]}…{address[-4:]}" if address else result["tar_id"],
        explorer_link=f"{explorer}/address/{address}" if explorer and address else None,
        # The page checks the fingerprint itself. Empty = same host as the page, port 8545,
        # which works from the laptop (localhost) and from a phone (laptop's Wi-Fi address).
        chain_rpc_public=os.getenv("CHAIN_RPC_PUBLIC_URL", ""),
        **result,
    )


@app.route("/verify", methods=["GET", "POST"])
def verify_form():
    """TAR id + optional digital diploma (PDF) or diploma JSON (uploaded or pasted).
    Without a file, the Registry copy is checked."""
    if request.method == "GET":
        return render_template("verify.html", tar_id=request.args.get("tar_id", ""), payload="")

    tar_id = request.form.get("tar_id", "").strip()
    raw = request.form.get("payload", "").strip()
    upload = request.files.get("file")
    if upload and upload.filename:
        data = upload.read()
        if data.startswith(b"%PDF"):
            # The digital diploma: diploma.json and the TAR ID travel inside the PDF.
            try:
                diploma, pdf_tar_id = digital.read_pdf(data)
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("verify.html", tar_id=tar_id, payload="")
            if not tar_id and pdf_tar_id:
                tar_id = pdf_tar_id
            if not tar_id:
                flash("Enter the verification ID.", "error")
                return render_template("verify.html", tar_id=tar_id, payload="")
            result = verify.verify(tar_id, diploma)
            if pdf_tar_id and pdf_tar_id != tar_id and result["status"] not in ("tampered", "not_found", "error"):
                # The PDF and the TAR ID that came with it must belong together.
                result.update(status="tampered", message=(
                    "This digital diploma does not belong to the verification ID that was entered "
                    f"(the PDF belongs to {pdf_tar_id})."))
            return render_result(result)
        try:
            raw = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            if data.startswith(b"\x89PNG") or data[:3] == b"\xff\xd8\xff":
                msg = ("This is an image (probably the QR code), not the digital diploma. "
                       "Scan the QR with a phone, or upload the PDF from \"Download digital diploma\".")
            else:
                msg = "This file is not a digital diploma. Upload the PDF from \"Download digital diploma\"."
            flash(msg, "error")
            return render_template("verify.html", tar_id=tar_id, payload="")
    if not tar_id:
        flash("Enter the verification ID.", "error")
        return render_template("verify.html", tar_id=tar_id, payload=raw)
    if not raw:
        return render_result(verify.verify(tar_id))
    try:
        diploma = json.loads(raw)
        if not isinstance(diploma, dict):
            raise ValueError("the diploma must be a JSON object")
    except ValueError as exc:
        flash(f"The diploma JSON is not valid: {exc}", "error")
        return render_template("verify.html", tar_id=tar_id, payload=raw)
    return render_result(verify.verify(tar_id, diploma))


@app.route("/verify/<tar_id>")
def verify_qr(tar_id):
    """QR landing page: checks the diploma stored in the Registry against the chain."""
    return render_result(verify.verify(tar_id))


if __name__ == "__main__":
    # 0.0.0.0: accept connections from the Wi-Fi too, so a phone can open the QR link
    print(f" * QR codes point to {base_url()}")
    app.run(debug=True, host=os.getenv("HOST", "0.0.0.0"), port=PORT)
