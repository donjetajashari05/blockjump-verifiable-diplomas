"""KAA chain of trust: the Kosovo Accreditation Agency accredits institutions, institutions
issue diplomas, and every link is a TAR on the blockchain.

    KAA (trust anchor)  ->  Accreditation TAR  ->  Diploma TAR ("accreditation": <its TAR id>)

Trust anchor: data/accreditations.json lists the accreditation TAR ids that the KAA portal
registered ({tar_id: {institution, code, created_at}}). Only the KAA portal (and the seed
script, acting as KAA) writes it. It is NOT read from POST /api/v1/TAR/find: anyone can register
a TAR of type "Accreditation". The file only says WHICH TARs are KAA's; their data and current
status always come from the Registry and are checked against the smart contract.
"""
import json
import threading
from datetime import date, datetime, timezone
from pathlib import Path

from app import registry, verify
from app.institutions import _normalize as normalize

KAA_NAME = "Kosovo Accreditation Agency"
TRUST_FILE = Path(__file__).resolve().parent.parent / "data" / "accreditations.json"
RESET_HINT = ("The blockchain or the Registry was probably reset, so the KAA accreditations no longer "
              "exist on it. Run: python scripts/seed_accreditations.py")
_file_lock = threading.Lock()


class AccreditationError(Exception):
    """A clear, user-facing reason why a diploma cannot be issued."""


# ---------- trust anchor file ----------

def load_trusted() -> dict:
    if TRUST_FILE.exists():
        return json.loads(TRUST_FILE.read_text(encoding="utf-8"))
    return {}


def _save_trusted(trusted: dict) -> None:
    TRUST_FILE.parent.mkdir(parents=True, exist_ok=True)
    TRUST_FILE.write_text(json.dumps(trusted, indent=2, ensure_ascii=False), encoding="utf-8")


def is_trusted(tar_id: str) -> bool:
    return bool(tar_id) and tar_id in load_trusted()


def forget(tar_id: str) -> None:
    """Drop an id from the trust list (used by the seed script after a chain reset)."""
    with _file_lock:
        trusted = load_trusted()
        trusted.pop(tar_id, None)
        _save_trusted(trusted)


# ---------- payload ----------

def build(form: dict) -> dict:
    """The accreditation JSON registered as version 1 (JCS + SHA-256 like diplomas)."""
    return {
        "type": "Accreditation",
        "accreditor": KAA_NAME,
        "institution": form["institution"],
        "code": form["code"],
        "decision": form["decision"],
        "validFrom": form["validFrom"],
        "validUntil": form["validUntil"],
        "programs": list(form["programs"]),
        "status": "valid",
    }


def parse_programs(text: str) -> list:
    """'A, B' or one per line -> ['A', 'B'] (no empties, no duplicates, order kept)."""
    seen, out = set(), []
    for part in text.replace("\r", "").replace(",", "\n").split("\n"):
        p = " ".join(part.split())
        if p and normalize(p) not in seen:
            seen.add(normalize(p))
            out.append(p)
    return out


def validate(form: dict) -> list:
    errors = []
    names = {"institution": "institution", "code": "short code", "decision": "KAA decision no.",
             "validFrom": "valid from", "validUntil": "valid until"}
    missing = [names[k] for k in names if not form.get(k)]
    if missing:
        errors.append(f"Please fill in: {', '.join(missing)}.")
    if not form.get("programs"):
        errors.append("Add at least one accredited program.")
    try:
        if date.fromisoformat(form["validFrom"]) > date.fromisoformat(form["validUntil"]):
            errors.append("'Valid from' must be before 'valid until'.")
    except (ValueError, KeyError):
        if form.get("validFrom") and form.get("validUntil"):
            errors.append("The dates must be in the format YYYY-MM-DD.")
    if not errors:
        for acc in for_institution(form["institution"]):
            if acc["state"] in ("accredited", "not_yet_valid"):
                errors.append(f"{form['institution']} already has an active accreditation "
                              f"(valid until {acc['data']['validUntil']}). Revoke it first.")
                break
    return errors


# ---------- Registry ----------

def register(data: dict) -> dict:
    """POST the accreditation and add its TAR id to the trust list."""
    if not registry.LOCK.acquire(blocking=False):
        raise registry.RegistryError("Another registration is in progress. Wait a few seconds and try again.")
    try:
        tar = registry.create_tar(data)
    finally:
        registry.LOCK.release()
    with _file_lock:
        trusted = load_trusted()
        trusted[tar["id"]] = {"institution": data["institution"], "code": data["code"],
                              "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _save_trusted(trusted)
    return tar


def revoke(tar_id: str, reason: str) -> dict:
    """PUT version 2 with status "revoked". Version 1 stays readable on-chain."""
    info = get(tar_id)
    if info["state"] == "missing":
        raise AccreditationError(RESET_HINT)
    if info["revoked"]:
        raise AccreditationError("This accreditation has already been revoked.")
    revoked = {**info["data"], "status": "revoked", "revokedAt": date.today().isoformat(),
               "revocationReason": reason}
    if not registry.LOCK.acquire(blocking=False):
        raise registry.RegistryError("Another registration is in progress. Wait a few seconds and try again.")
    try:
        return registry.update_tar(tar_id, revoked)
    finally:
        registry.LOCK.release()


def get(tar_id: str) -> dict:
    """An accreditation as stored on the Registry, checked against its smart contract.

    state: accredited | not_yet_valid | expired | revoked | missing | tampered | invalid | error
    """
    res = verify.verify(tar_id, check_trust=False)
    info = {"id": tar_id, "trusted": is_trusted(tar_id), "data": res.get("diploma") or {},
            "history": res.get("history", []), "version": len(res.get("history", [])) or None,
            "revoked": res["status"] == "revoked", "revokedAt": res.get("revoked_at"),
            "reason": res.get("reason"), "message": res.get("message", ""),
            "fingerprint_ok": res["status"] in ("valid", "revoked"), "chain_checked": res.get("chain_checked")}
    data = info["data"]
    today = date.today().isoformat()
    if res["status"] == "not_found" or "no contract at this address" in str(res.get("chain_error", "")):
        info["state"] = "missing"
    elif res["status"] == "error":
        info["state"] = "error"
    elif res["status"] == "tampered":
        info["state"] = "tampered"
    elif data.get("type") != "Accreditation" or data.get("accreditor") != KAA_NAME:
        info["state"] = "invalid"  # e.g. a diploma TAR at this address after a chain reset
    elif info["revoked"]:
        info["state"] = "revoked"
    elif today < data.get("validFrom", ""):
        info["state"] = "not_yet_valid"
    elif today > data.get("validUntil", ""):
        info["state"] = "expired"
    else:
        info["state"] = "accredited"
    return info


def list_all() -> list:
    """Every accreditation in the trust list, live from the Registry, newest first."""
    trusted = load_trusted()
    rows = []
    for tar_id, meta in trusted.items():
        info = get(tar_id)
        info["meta"] = meta
        rows.append(info)
    rows.sort(key=lambda r: r["meta"].get("created_at", ""), reverse=True)
    return rows


def for_institution(institution: str) -> list:
    """Trusted accreditations of this institution (names compared without case and accents)."""
    key = normalize(institution).strip()
    ids = [t for t, m in load_trusted().items() if normalize(m.get("institution", "")).strip() == key]
    infos = [get(t) for t in ids]
    return [i for i in infos if normalize(i["data"].get("institution", "")).strip() == key or i["state"] == "missing"]


# ---------- issuing: which accreditation, and may it issue? ----------

def program_in(program: str, programs: list) -> bool:
    return normalize(program).strip() in {normalize(p).strip() for p in programs}


def check_for_issue(institution: str, program: str) -> dict:
    """The accreditation a new diploma links to. Raises AccreditationError with a clear reason."""
    candidates = for_institution(institution)
    if not candidates:
        raise AccreditationError(f"{institution} is not accredited by the Kosovo Accreditation Agency, "
                                 "so it cannot issue diplomas here.")
    order = ["accredited", "not_yet_valid", "expired", "revoked", "tampered", "invalid", "error", "missing"]
    best = sorted(candidates, key=lambda a: order.index(a["state"]))[0]
    d = best["data"]
    if best["state"] == "missing":
        raise AccreditationError(RESET_HINT)
    if best["state"] == "error":
        raise AccreditationError(f"The accreditation could not be checked: {best['message']}")
    if best["state"] in ("tampered", "invalid"):
        raise AccreditationError(f"The KAA accreditation of {institution} does not match the blockchain "
                                 "record, so no diplomas can be issued. Contact the KAA.")
    if best["state"] == "revoked":
        raise AccreditationError(f"The KAA revoked the accreditation of {institution} on {best['revokedAt']}"
                                 f" ({best['reason'] or 'no reason given'}). It can no longer issue diplomas.")
    if best["state"] == "expired":
        raise AccreditationError(f"The accreditation of {institution} expired on {d['validUntil']}.")
    if best["state"] == "not_yet_valid":
        raise AccreditationError(f"The accreditation of {institution} is valid only from {d['validFrom']}.")
    if not program_in(program, d.get("programs", [])):
        raise AccreditationError(f"The program \"{program}\" is not in the accreditation of {institution}. "
                                 f"Accredited programs: {', '.join(d.get('programs', []))}.")
    return best


def summary(info: dict) -> dict:
    """What the issue page needs to show and pre-check in the browser."""
    d = info["data"]
    return {"id": info["id"], "institution": d.get("institution", info.get("meta", {}).get("institution", "")),
            "norm": normalize(d.get("institution", "")).strip(), "code": d.get("code", ""),
            "validFrom": d.get("validFrom", ""), "validUntil": d.get("validUntil", ""),
            "programs": d.get("programs", []), "state": info["state"], "revokedAt": info["revokedAt"],
            "fingerprint_ok": info["fingerprint_ok"]}


# ---------- verification: the chain of trust ----------

CHECK_TITLES = [
    ("fingerprint", "Diploma fingerprint matches the blockchain"),
    ("listed", "Accreditation is a KAA record"),
    ("acc_fingerprint", "Accreditation fingerprint matches"),
    ("institution", "Same institution in both"),
    ("program", "Program covered by the accreditation"),
    ("valid_on_date", "Accreditation valid on the graduation date"),
]


def check_chain(diploma: dict, fingerprint_ok: bool = True) -> dict:
    """The 6 checks of the chain KAA -> accreditation -> diploma.

    status: ok | not_accredited | accredited_then_revoked | accreditation_unknown | error
    Each check: {"key", "title", "state": "ok"|"fail"|"warn"|"skip", "detail"}.
    """
    checks = {k: {"key": k, "title": t, "state": "skip", "detail": "Not checked"} for k, t in CHECK_TITLES}
    out = {"status": "ok", "message": "", "accreditation": None, "checks": [checks[k] for k, _ in CHECK_TITLES],
           "links": {"root": "skip", "accreditation": "skip", "diploma": "ok" if fingerprint_ok else "fail"}}

    def finish(status, message, link_state="fail", root=None):
        out.update(status=status, message=message)
        out["links"]["accreditation"] = link_state
        if root:
            out["links"]["root"] = root
        return out

    checks["fingerprint"].update(state="ok" if fingerprint_ok else "fail",
                                 detail="SHA-256 (JCS) = checksum in the smart contract" if fingerprint_ok
                                 else "The diploma was changed after it was issued")
    if not fingerprint_ok:
        return finish("tampered", "The diploma was changed.", "skip")

    acc_id = diploma.get("accreditation")
    if not acc_id:
        checks["listed"].update(state="warn", detail="This diploma has no \"accreditation\" field (issued before "
                                                     "the chain of trust was added)")
        return finish("accreditation_unknown", "This diploma was issued before diplomas were linked to a KAA "
                                               "accreditation, so its issuer cannot be checked.", "warn", "skip")
    if not is_trusted(acc_id):
        checks["listed"].update(state="fail", detail=f"{_short(acc_id)} is not in the KAA's list of accreditations")
        return finish("not_accredited", "The issuer is not accredited by the Kosovo Accreditation Agency. "
                                        "The accreditation this diploma points to was not registered by the KAA.",
                      "fail", "fail")
    checks["listed"].update(state="ok", detail=f"Read from the diploma's \"accreditation\" field · {_short(acc_id)}")
    out["links"]["root"] = "ok"

    info = get(acc_id)
    out["accreditation"] = summary(info) | {"reason": info["reason"]}
    a = info["data"]
    if info["state"] == "missing":
        checks["acc_fingerprint"].update(state="fail", detail="The accreditation TAR no longer exists")
        return finish("error", RESET_HINT)
    if info["state"] == "error":
        checks["acc_fingerprint"].update(state="fail", detail=info["message"])
        return finish("error", "The accreditation could not be checked: " + info["message"])
    if info["state"] in ("tampered", "invalid"):
        checks["acc_fingerprint"].update(state="fail", detail="The KAA record does not match the blockchain")
        return finish("not_accredited", "The KAA accreditation record does not match the blockchain.")
    checks["acc_fingerprint"].update(state="ok", detail="The KAA record was not changed" +
                                     ("" if info["chain_checked"] else " (checked against the Registry)"))

    same = normalize(diploma.get("institution", "")).strip() == normalize(a.get("institution", "")).strip()
    checks["institution"].update(state="ok" if same else "fail",
                                 detail=f"{diploma.get('institution', '—')} {'=' if same else '≠'} {a.get('institution', '—')}")
    if not same:
        return finish("not_accredited", "The accreditation belongs to another institution.")

    covered = program_in(diploma.get("program", ""), a.get("programs", []))
    checks["program"].update(state="ok" if covered else "fail",
                             detail=diploma.get("program", "—") if covered
                             else f"{diploma.get('program', '—')} is not among: {', '.join(a.get('programs', []))}")
    if not covered:
        return finish("not_accredited", "The program of this diploma is not covered by the accreditation.")

    grad = diploma.get("graduationDate", "")
    period = f"Valid {a.get('validFrom')} → {a.get('validUntil')}"
    if not (a.get("validFrom", "") <= grad <= a.get("validUntil", "")):
        checks["valid_on_date"].update(state="fail", detail=f"Graduated {grad or '—'} · {period}")
        return finish("not_accredited", "The institution was not accredited on the graduation date.")
    if info["revoked"]:
        revoked_at = (info["revokedAt"] or "")[:10]
        if revoked_at and revoked_at > grad:
            checks["valid_on_date"].update(state="warn", detail=f"{period} · revoked on {revoked_at}, "
                                                                f"after this graduation")
            return finish("accredited_then_revoked",
                          f"Accredited when the diploma was issued; the KAA revoked the accreditation on {revoked_at}"
                          f" ({info['reason'] or 'no reason given'}).", "warn")
        checks["valid_on_date"].update(state="fail", detail=f"{period} · revoked on {revoked_at or '—'}")
        return finish("not_accredited", "The accreditation had already been revoked on the graduation date.")
    checks["valid_on_date"].update(state="ok", detail=period)
    out["links"]["accreditation"] = "ok"
    return out


def _short(tar_id: str) -> str:
    """urn:tar:eip155.31337:0xa11c...7e01 -> urn:tar:…:0xa11c…7e01"""
    addr = tar_id.rsplit(":", 1)[-1]
    return f"urn:tar:…:{addr[:6]}…{addr[-4:]}" if len(addr) > 12 else tar_id
