"""Flask routes: issue, verify, revoke diplomas."""
import json
import os
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # before importing registry, which reads REGISTRY_URL

import qrcode  # noqa: E402
from flask import Flask, abort, flash, jsonify, redirect, render_template, request, url_for  # noqa: E402

from app import registry, verify  # noqa: E402

APP_DIR = Path(__file__).resolve().parent
DATA_FILE = APP_DIR.parent / "data" / "diplomas.json"
QR_DIR = APP_DIR / "static" / "qr"
PORT = int(os.getenv("PORT", "5000"))

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-only-secret")

DIPLOMA_FIELDS = (
    "student_name", "student_id", "degree", "field_of_study",
    "institution", "graduation_date", "grade",
)


# ---------- issuer's local store (tar_id -> {payload, issued_at, revoked}) ----------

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


# ---------- routes ----------

@app.route("/")
def index():
    return redirect(url_for("issue"))


@app.route("/issue", methods=["GET", "POST"])
def issue():
    store = load_store()
    if request.method == "POST":
        form = {f: request.form.get(f, "").strip() for f in DIPLOMA_FIELDS}
        missing = [f for f in DIPLOMA_FIELDS if not form[f]]
        if missing:
            flash(f"Missing fields: {', '.join(missing)}", "error")
            return render_template("issue.html", form=form, diplomas=store)

        payload = {
            "type": "Diploma",
            "diploma_id": str(uuid.uuid4()),
            **form,
            "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "valid",
        }
        try:
            tar = registry.create_tar(payload)
        except registry.RegistryError as exc:
            flash(str(exc), "error")
            return render_template("issue.html", form=form, diplomas=store)

        store[tar["id"]] = {"payload": payload, "revoked": False}
        save_store(store)
        make_qr(tar["id"])
        flash("Diploma registered on-chain.", "success")
        return redirect(url_for("diploma", tar_id=tar["id"]))

    return render_template("issue.html", form={}, diplomas=store)


@app.route("/diploma/<tar_id>")
def diploma(tar_id):
    entry = load_store().get(tar_id) or abort(404)
    qr = make_qr(tar_id)  # rebuilt each time: the laptop's Wi-Fi address can change
    return render_template("diploma.html", tar_id=tar_id, entry=entry,
                           payload=entry["payload"], qr=qr,
                           verify_url=f"{base_url()}/verify/{tar_id}")


@app.route("/diploma/<tar_id>.json")
def diploma_json(tar_id):
    entry = load_store().get(tar_id) or abort(404)
    resp = jsonify(entry["payload"])
    resp.headers["Content-Disposition"] = f'attachment; filename="diploma-{tar_id}.json"'
    return resp


@app.route("/revoke/<tar_id>", methods=["POST"])
def revoke(tar_id):
    store = load_store()
    entry = store.get(tar_id) or abort(404)
    if entry["revoked"]:
        flash("Diploma is already revoked.", "error")
        return redirect(url_for("diploma", tar_id=tar_id))

    revoked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    revoked = {**entry["payload"], "status": "revoked", "revokedAt": revoked_at,
               "revocationReason": request.form.get("reason", "").strip() or "No reason given"}
    try:
        registry.update_tar(tar_id, revoked)
    except registry.RegistryError as exc:
        flash(str(exc), "error")
        return redirect(url_for("diploma", tar_id=tar_id))

    entry["revoked"] = True
    entry["revoked_at"] = revoked_at
    save_store(store)
    flash("Diploma revoked on-chain.", "success")
    return redirect(url_for("diploma", tar_id=tar_id))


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
    """TAR id + optional diploma JSON (uploaded or pasted). Without JSON, the Registry copy is checked."""
    if request.method == "GET":
        return render_template("verify.html", tar_id=request.args.get("tar_id", ""), payload="")

    tar_id = request.form.get("tar_id", "").strip()
    raw = request.form.get("payload", "").strip()
    upload = request.files.get("file")
    if upload and upload.filename:
        raw = upload.read().decode("utf-8-sig")
    if not tar_id:
        flash("Enter the diploma's TAR ID.", "error")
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
