"""Flask routes: issue, verify, revoke diplomas."""
import json
import os
import socket
import threading
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # before importing registry, which reads REGISTRY_URL

import qrcode  # noqa: E402
from flask import (Flask, Response, abort, flash, jsonify, redirect,  # noqa: E402
                   render_template, request, send_from_directory, url_for)

from app import chain, digital, registry, verify  # noqa: E402

APP_DIR = Path(__file__).resolve().parent
DATA_FILE = APP_DIR.parent / "data" / "diplomas.json"
QR_DIR = APP_DIR / "static" / "qr"
SCAN_DIR = APP_DIR.parent / "data" / "scans"  # photos of paper diplomas (personal data: not in git)
PORT = int(os.getenv("PORT", "5000"))

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-only-secret")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # uploads: a diploma PDF is ~100 KB


@app.template_global()
def static_v(filename: str) -> str:
    """Static URL with the file's modification time, so browsers never run an old copy."""
    try:
        v = int((APP_DIR / "static" / filename).stat().st_mtime)
    except OSError:
        v = 0
    return url_for("static", filename=filename, v=v)


@app.route("/")
def index():
    return redirect(url_for("issue"))


# --- ISSUER ---

# The shared diploma format (agreed with the verifier; do not change the field names).
# This order is the order of the form and of the JSON preview; JCS sorts keys anyway.
DIPLOMA_FIELDS = digital.DIPLOMA_FIELDS
DEGREES = ("Bachelor", "Master", "PhD")
GRADE_MIN, GRADE_MAX = 6.0, 10.0

# The Registry does not accept parallel registrations, and the dev server is threaded.
_registry_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_diploma(form: dict) -> dict:
    """The exact JSON that is registered as version 1 of the TAR."""
    return {"type": "Diploma", **{f: form[f] for f in DIPLOMA_FIELDS}, "status": "valid"}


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
    # TAR ids contain ':' which Windows does not allow in file names
    return f"qr/{tar_id.replace(':', '_')}.png"


def make_qr(tar_id: str) -> str:
    QR_DIR.mkdir(parents=True, exist_ok=True)
    path = qr_path(tar_id)
    qrcode.make(f"{base_url()}/verify/{tar_id}").save(APP_DIR / "static" / path)
    return path


def render_issue(form: dict, store: dict, status: int = 200):
    return render_template("issue.html", form=form, degrees=DEGREES, fields=DIPLOMA_FIELDS), status


SEARCH_FIELDS = ("holder", "diplomaNumber", "program", "faculty", "institution", "degree", "graduationDate")


@app.route("/diplomas")
def diplomas():
    """Dashboard of issued diplomas, with search (q) and a status filter.
    The page also filters live in the browser; these parameters make it work without JS."""
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "all")
    rows = sorted(((tar_id, view(e)) for tar_id, e in load_store().items()),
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
def issue():
    store = load_store()
    if request.method == "GET":
        return render_issue({}, store)

    # JSON mode (issue-animate.js): same checks and registration, answered with JSON instead
    # of a redirect. A plain form POST (no JavaScript) works exactly as before.
    want_json = request.args.get("format") == "json" or \
        request.headers.get("Accept", "").startswith("application/json")
    form = {f: request.form.get(f, "").strip() for f in DIPLOMA_FIELDS}

    def fail(errors: list, status: int):
        if want_json:
            return jsonify(ok=False, errors=errors), status
        for e in errors:
            flash(e, "error")
        return render_issue(form, store, status)

    errors = validate(form, store)
    scan = request.files.get("scan")  # photo/scan of the paper diploma, if one was scanned
    scan_bytes = scan.read() if scan and scan.filename else b""
    if scan_bytes and not scan_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG", b"RIFF")):
        errors.append("The scanned file is not a photo (JPG or PNG).")
    if errors:
        return fail(errors, 400)

    payload = build_diploma(form)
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
def diploma_json(tar_id):
    """The registered version 1, exactly as the employer receives it."""
    entry = load_store().get(tar_id) or abort(404)
    number = view(entry)["diplomaNumber"] or "diploma"
    body = json.dumps(entry["payload"], indent=2, ensure_ascii=False)
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{number}.json"'})


@app.route("/diploma/<tar_id>.pdf")
def diploma_pdf(tar_id):
    """The digital diploma: what the graduate sends to an employer together with the TAR ID."""
    entry = load_store().get(tar_id) or abort(404)
    d = view(entry)
    qr = APP_DIR / "static" / make_qr(tar_id)
    body = digital.make_pdf(entry["payload"], tar_id, d["checksum"], f"{base_url()}/verify/{tar_id}", qr)
    number = d["diplomaNumber"] or "diploma"
    return Response(body, mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{number}.pdf"'})


@app.route("/diploma/<tar_id>/scan")
def paper_scan(tar_id):
    """The scan of the paper diploma, kept in data/scans (private, not in git)."""
    entry = load_store().get(tar_id) or abort(404)
    name = entry.get("scan")
    if not name or not (SCAN_DIR / name).is_file():
        abort(404)
    return send_from_directory(SCAN_DIR, name)


@app.route("/diploma/<tar_id>")
def diploma(tar_id):
    entry = load_store().get(tar_id) or abort(404)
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
    return render_template("diploma.html", tar_id=tar_id, d=d, live=live, qr=qr,
                           chain=chain_id(tar_id), just_issued=request.args.get("new") == "1",
                           verify_url=f"{base_url()}/verify/{tar_id}")


@app.route("/revoke/<tar_id>", methods=["POST"])
def revoke(tar_id):
    store = load_store()
    entry = store.get(tar_id) or abort(404)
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


def render_result(result: dict):
    diploma = result.get("diploma") or {}
    address = result.get("contract", "")
    explorer = os.getenv("EXPLORER_URL", "").rstrip("/")  # e.g. a testnet explorer; none for the local chain
    now = datetime.now()
    return render_template(
        "result.html",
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
            if pdf_tar_id and pdf_tar_id != tar_id and result["status"] in ("valid", "revoked"):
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
