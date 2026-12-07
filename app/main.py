"""Flask routes: issue, verify, revoke diplomas."""
import json
import os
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
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:5000").rstrip("/")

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


def qr_path(tar_id: str) -> str:
    # TAR ids contain ':' which Windows does not allow in file names
    return f"qr/{tar_id.replace(':', '_')}.png"


def make_qr(tar_id: str) -> str:
    QR_DIR.mkdir(parents=True, exist_ok=True)
    path = qr_path(tar_id)
    qrcode.make(f"{APP_BASE_URL}/verify/{tar_id}").save(APP_DIR / "static" / path)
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
    qr = qr_path(tar_id)
    if not (APP_DIR / "static" / qr).exists():
        qr = make_qr(tar_id)
    return render_template("diploma.html", tar_id=tar_id, entry=entry,
                           payload=entry["payload"], qr=qr,
                           verify_url=f"{APP_BASE_URL}/verify/{tar_id}")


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
               "revocationReason": request.form.get("reason", "").strip() or "Pa arsye të specifikuar"}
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

def tamper(diploma: dict) -> dict:
    """Demo forgery for the "Provo ta falsifikosh" button: raise the grade."""
    grade = str(diploma.get("grade", ""))
    return {**diploma, "grade": "6" if grade == "10" else "10"}


def render_result(result: dict, demo: bool = False):
    if result.get("diploma") and result["status"] != "tampered":
        result["tamper_payload"] = json.dumps(tamper(result["diploma"]), ensure_ascii=False)
    return render_template("result.html", demo=demo, **result)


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
        flash("Shkruani TAR ID-në e diplomës.", "error")
        return render_template("verify.html", tar_id=tar_id, payload=raw)
    if not raw:
        return render_result(verify.verify(tar_id))
    try:
        diploma = json.loads(raw)
        if not isinstance(diploma, dict):
            raise ValueError("diploma duhet të jetë objekt JSON")
    except ValueError as exc:
        flash(f"JSON-i i diplomës nuk është i vlefshëm: {exc}", "error")
        return render_template("verify.html", tar_id=tar_id, payload=raw)
    return render_result(verify.verify(tar_id, diploma), demo=request.form.get("demo") == "1")


@app.route("/verify/<tar_id>")
def verify_qr(tar_id):
    """QR landing page: checks the diploma stored in the Registry against the chain."""
    return render_result(verify.verify(tar_id))


if __name__ == "__main__":
    # HOST=0.0.0.0 lets a phone on the same Wi-Fi open the QR link
    app.run(debug=True, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")))
