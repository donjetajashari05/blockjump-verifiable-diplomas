"""Client for the Compellio Registry API (POST/GET/PUT /api/v1/TAR).

Field names in the registry's responses are read tolerantly (id/tarId, checksum/hash, ...)
because the exact DTO shape depends on the DCAP.Web version; adjust KEYS below if needed.
"""
import os

import requests

REGISTRY_URL = os.getenv("REGISTRY_URL", "http://localhost:6060/api/v1/TAR").rstrip("/")
TIMEOUT = 15

KEYS = {
    "id": ("id", "tarId", "tokenId", "Id", "TarId"),
    "checksum": ("checksum", "hash", "sha256", "Checksum", "Hash"),
    "status": ("status", "state", "Status"),
}


class RegistryError(Exception):
    pass


def _pick(data, field):
    if not isinstance(data, dict):
        return None
    for key in KEYS[field]:
        if data.get(key) not in (None, ""):
            return data[key]
    # some versions wrap the record, e.g. {"data": {...}} or {"tar": {...}}
    for wrapper in ("data", "tar", "record", "result"):
        if isinstance(data.get(wrapper), dict):
            found = _pick(data[wrapper], field)
            if found is not None:
                return found
    return None


def _request(method, url, **kwargs):
    try:
        resp = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise RegistryError(f"Registry unreachable at {url}: {exc}") from exc
    if resp.status_code >= 400:
        raise RegistryError(f"Registry {method} {url} -> {resp.status_code}: {resp.text[:300]}")
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        # plain-text id returned by some endpoints
        return {"id": resp.text.strip().strip('"')}


def create_tar(payload: dict, checksum: str) -> dict:
    """Register a new TAR for the diploma. Returns {'id', 'checksum', 'raw'}."""
    body = {"checksum": checksum, "payload": payload}
    data = _request("POST", REGISTRY_URL, json=body)
    tar_id = _pick(data, "id")
    if tar_id is None:
        raise RegistryError(f"Registry response has no TAR id: {data}")
    return {"id": str(tar_id), "checksum": _pick(data, "checksum") or checksum, "raw": data}


def get_tar(tar_id: str) -> dict:
    """Fetch a TAR. Returns {'id', 'checksum', 'status', 'raw'}."""
    data = _request("GET", f"{REGISTRY_URL}/{tar_id}")
    return {
        "id": str(_pick(data, "id") or tar_id),
        "checksum": _pick(data, "checksum"),
        "status": _pick(data, "status"),
        "raw": data,
    }


def update_tar(tar_id: str, payload: dict, checksum: str) -> dict:
    """Update a TAR (used for revocation: new payload with status=revoked)."""
    body = {"checksum": checksum, "payload": payload}
    data = _request("PUT", f"{REGISTRY_URL}/{tar_id}", json=body)
    return {"id": tar_id, "checksum": _pick(data, "checksum") or checksum, "raw": data}
