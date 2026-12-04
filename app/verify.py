"""JCS (RFC 8785) canonicalisation + SHA-256 comparison with the on-chain checksum."""
import hashlib
import hmac

import rfc8785


def canonicalize(payload: dict) -> bytes:
    """Return the RFC 8785 (JCS) canonical UTF-8 bytes of a JSON object."""
    return rfc8785.dumps(payload)


def checksum(payload: dict) -> str:
    """SHA-256 over the JCS form, as lowercase hex (no 0x prefix)."""
    return hashlib.sha256(canonicalize(payload)).hexdigest()


def normalize_hex(value: str) -> str:
    value = (value or "").strip().lower()
    return value[2:] if value.startswith("0x") else value


def matches(payload: dict, onchain_checksum: str) -> bool:
    """True if the payload hashes to the checksum recorded on-chain."""
    expected = normalize_hex(onchain_checksum)
    if not expected:
        return False
    return hmac.compare_digest(checksum(payload), expected)
