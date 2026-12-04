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


def make_qr(tar_id: str) -> str:
    QR_DIR.mkdir(parents=True, exist_ok=True)
    qrcode.make(f"{APP_BASE_URL}/verify/{tar_id}").save(QR_DIR / f"{tar_id}.png")
    return f"qr/{tar_id}.png"


def check(tar_id: str, payload: dict) -> dict:
    """Compare a presented diploma with the on-chain checksum of its TAR."""
    result = {"tar_id": tar_id, "payload": payload, "local_hash": verify.checksum(payload)}
    try:
        tar = registry.get_tar(tar_id)
    except registry.RegistryError as exc:
        return {**result, "status": "error", "message": str(exc)}

    result["onchain_hash"] = verify.normalize_hex(tar["checksum"] or "")
    if verify.matches(payload, tar["checksum"]):
        if payload.get("status") == "revoked":
            return {**result, "status": "revoked", "message": "This diploma has been revoked by the issuer."}
        return {**result, "status": "valid", "message": "Diploma is authentic and unchanged."}

    # Revocation replaces the on-chain checksum with the hash of the revoked version.
    revoked = {**payload, "status": "revoked"}
    if verify.matches(revoked, tar["checksum"]):
        return {**result, "status": "revoked", "message": "This diploma has been revoked by the issuer."}
    return {**result, "status": "invalid",
            "message": "Checksum mismatch: the diploma data was altered or does not belong to this record."}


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
            tar = registry.create_tar(payload, verify.checksum(payload))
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
    qr = f"qr/{tar_id}.png"
    if not (APP_DIR / "static" / qr).exists():
        qr = make_qr(tar_id)
    return render_template("result.html", mode="issued", tar_id=tar_id, entry=entry,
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

    revoked = {**entry["payload"], "status": "revoked"}
    try:
        registry.update_tar(tar_id, revoked, verify.checksum(revoked))
    except registry.RegistryError as exc:
        flash(str(exc), "error")
        return redirect(url_for("diploma", tar_id=tar_id))

    entry["revoked"] = True
    entry["revoked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_store(store)
    flash("Diploma revoked on-chain.", "success")
    return redirect(url_for("diploma", tar_id=tar_id))


@app.route("/verify", methods=["GET", "POST"])
def verify_form():
    """Verifier pastes/uploads the diploma JSON the holder presented, plus the TAR id."""
    if request.method == "POST":
        tar_id = request.form.get("tar_id", "").strip()
        raw = request.form.get("payload", "").strip()
        upload = request.files.get("file")
        if upload and upload.filename:
            raw = upload.read().decode("utf-8")
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("diploma must be a JSON object")
        except ValueError as exc:
            flash(f"Invalid diploma JSON: {exc}", "error")
            return render_template("verify.html", tar_id=tar_id, payload=raw)
        if not tar_id:
            flash("TAR id is required.", "error")
            return render_template("verify.html", tar_id=tar_id, payload=raw)
        return render_template("result.html", mode="verified", **check(tar_id, payload))
    return render_template("verify.html", tar_id=request.args.get("tar_id", ""), payload="")


@app.route("/verify/<tar_id>")
def verify_qr(tar_id):
    """QR landing page: checks the issuer's stored copy against the chain."""
    entry = load_store().get(tar_id)
    if not entry:
        flash("No diploma data for this record here; paste the diploma JSON to verify it.", "error")
        return redirect(url_for("verify_form", tar_id=tar_id))
    return render_template("result.html", mode="verified", **check(tar_id, entry["payload"]))


if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", "5000")))
