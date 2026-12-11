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
        # The shared format has no issue date, so v1 shows the graduation date.
        "date": data.get("revokedAt") if status == "revoked"
        else data.get("issuedAt") or data.get("issued_at") or data.get("graduationDate"),
        "reason": data.get("revocationReason"),
        "checksum": normalize(tar["checksum"]),
    }


def verify(tar_id: str, diploma: dict = None, check_trust: bool = True) -> dict:
    """Check a diploma against every version of its TAR.

    diploma=None (QR link): the diploma registered as version 1 is checked.
    status: valid | tampered | revoked | not_found | error, and with the KAA chain of trust
    (check_trust, see app/accreditation.py): not_accredited | accredited_then_revoked |
    accreditation_unknown. check_trust=False checks a TAR on its own (used for accreditations).

    The checksums are read straight from the smart contract, so the Registry is only
    trusted for the JSON, and that JSON is itself checked against the contract.
    After a revocation the latest checksum belongs to the revoked version, so an original
    diploma is compared with all versions: matching any of them proves it was issued as is;
    the latest version then tells whether it is still valid.
    If the chain cannot be reached, the Registry's checksums are used and a warning is shown.
    """
    from app import chain, registry  # registry imports canonical() from this module

    result = {"tar_id": tar_id, "diploma": diploma, "history": [],
              "contract": chain.contract_address(tar_id), "chain_checked": False}
    try:
        history = registry.get_history(tar_id)
    except registry.NotFound:
        return {**result, "status": "not_found", "message": "No diploma with this verification ID was found."}
    except registry.RegistryError as exc:
        return {**result, "status": "error", "message": str(exc)}

    registry_sums = [normalize(t["checksum"]) for t in history]
    try:
        sums = chain.checksums(tar_id)
        result["chain_checked"] = True
        # The Registry must serve exactly the data whose hashes the contract holds.
        if [checksum(t["data"]) for t in history] != sums or registry_sums != sums:
            return {**result, "status": "tampered", "history": [_history_entry(t) for t in history],
                    "message": "The Registry's data does not match the smart contract on the blockchain."}
    except chain.ChainError as exc:
        sums = registry_sums
        result["chain_error"] = str(exc)

    # What the Registry holds for this TAR, already checked against the smart contract above
    # (or only against the Registry's checksums when the chain is unreachable). The UV lamp on
    # the result page shows these values; they never come from the uploaded document.
    result["registered"] = history[0].get("data") or {}
    result["latest_data"] = history[-1].get("data") or {}

    if diploma is None:
        diploma = history[0]["data"]
    local = checksum(diploma)
    matched_version = sums.index(local) + 1 if local in sums else None

    result.update(
        diploma=diploma,
        local_hash=local,
        onchain_hash=sums[matched_version - 1] if matched_version else sums[-1],
        matched_version=matched_version,
        history=[_history_entry(t) for t in history],
        chain_sums=sums,  # every version's checksum, for the page's own check and "Try to fake it"
    )

    if matched_version is None:
        return {**result, "status": "tampered",
                "message": "The hash matches no version on the blockchain: the diploma has been altered."}

    latest_data = history[-1].get("data") or {}
    if latest_data.get("status") == "revoked":
        result = {**result, "status": "revoked", "message": "The university has revoked this diploma.",
                  "reason": latest_data.get("revocationReason"), "revoked_at": latest_data.get("revokedAt")}
    else:
        result = {**result, "status": "valid", "message": "The diploma is authentic and unchanged."}
    if not check_trust:
        return result

    # The diploma itself is genuine: now check who issued it (KAA -> accreditation -> diploma).
    from app import accreditation
    trust = accreditation.check_chain(diploma, fingerprint_ok=True)
    result["trust"] = trust
    if result["status"] == "valid" and trust["status"] != "ok":
        result.update(status=trust["status"], message=trust["message"])
    return result
