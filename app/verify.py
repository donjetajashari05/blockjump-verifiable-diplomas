"""JCS (RFC 8785) canonicalisation, SHA-256 checksum and verification against the TAR."""
import hashlib

import rfc8785


def canonical(diploma: dict) -> bytes:
    """RFC 8785 (JCS) canonical UTF-8 bytes of the diploma."""
    return rfc8785.dumps(diploma)


def checksum(diploma: dict) -> str:
    """SHA-256 over the JCS form, lowercase hex without 0x."""
    return hashlib.sha256(canonical(diploma)).hexdigest()


def normalize(registry_checksum: str) -> str:
    """The registry returns '0xABC...': drop the prefix and lowercase it to compare."""
    value = (registry_checksum or "").strip().lower()
    return value[2:] if value.startswith("0x") else value


def _history_entry(tar: dict) -> dict:
    data = tar.get("data") or {}
    status = data.get("status", "valid")
    return {
        "version": tar["version"],
        "status": status,
        "date": data.get("revokedAt") if status == "revoked" else data.get("issuedAt") or data.get("issued_at"),
        "reason": data.get("revocationReason"),
        "checksum": normalize(tar["checksum"]),
    }


def verify(tar_id: str, diploma: dict = None) -> dict:
    """Check a diploma against every version of its TAR.

    diploma=None (QR link): the diploma registered as version 1 is checked.
    status: valid | tampered | revoked | not_found | error

    After a revocation the latest on-chain checksum belongs to the revoked version, so an
    original diploma is compared with all versions: matching any of them proves it was
    issued as is; the latest version then tells whether it is still valid.
    """
    from app import registry  # imported here: registry imports canonical() from this module

    result = {"tar_id": tar_id, "diploma": diploma, "history": []}
    try:
        history = registry.get_history(tar_id)
    except registry.NotFound:
        return {**result, "status": "not_found", "message": "Diploma nuk u gjet në Registry."}
    except registry.RegistryError as exc:
        return {**result, "status": "error", "message": str(exc)}

    if diploma is None:
        diploma = history[0]["data"]
    local = checksum(diploma)
    latest = history[-1]
    matched = next((t for t in history if normalize(t["checksum"]) == local), None)

    result.update(
        diploma=diploma,
        local_hash=local,
        onchain_hash=normalize((matched or latest)["checksum"]),
        matched_version=matched["version"] if matched else None,
        history=[_history_entry(t) for t in history],
    )

    if matched is None:
        return {**result, "status": "tampered",
                "message": "Hash-i nuk përputhet me asnjë version në blockchain: diploma është ndryshuar."}

    latest_data = latest.get("data") or {}
    if latest_data.get("status") == "revoked":
        return {**result, "status": "revoked", "message": "Diploma është anuluar nga universiteti.",
                "reason": latest_data.get("revocationReason"), "revoked_at": latest_data.get("revokedAt")}
    return {**result, "status": "valid", "message": "Diploma është autentike dhe e pandryshuar."}
