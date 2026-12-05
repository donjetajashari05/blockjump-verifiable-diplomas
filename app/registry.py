"""Client for the Compellio Registry API (DCAP.Web, /api/v1/TAR).

The registry hashes the request body exactly as it receives it, so the diploma is always
sent in its JCS canonical form: then the on-chain checksum equals SHA-256(JCS(diploma)).
"""
import os

import requests

from app.verify import canonical

REGISTRY_URL = os.getenv("REGISTRY_URL", "http://localhost:6060/api/v1/TAR").rstrip("/")
TIMEOUT = 30  # registering deploys a contract and waits for the receipt
HEADERS = {"Content-Type": "application/json"}


class RegistryError(Exception):
    """The registry is unreachable or answered with an error."""


class NotFound(RegistryError):
    """No TAR (or TAR version) with this id."""


def _request(method, path="", **kwargs):
    url = f"{REGISTRY_URL}{path}"
    try:
        resp = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise RegistryError(f"Registry is not reachable at {REGISTRY_URL} (is it running?)") from exc
    if resp.status_code == 404:
        raise NotFound(path)
    if resp.status_code >= 400:
        raise RegistryError(f"Registry {method} {path} -> {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def create_tar(diploma: dict) -> dict:
    """POST a new TAR. Returns the TAR: id, receipt, data, checksum, version (=1)."""
    return _request("POST", data=canonical(diploma), headers=HEADERS)


def update_tar(tar_id: str, diploma: dict) -> dict:
    """PUT a new version of an existing TAR (used for revocation)."""
    return _request("PUT", f"/{tar_id}", data=canonical(diploma), headers=HEADERS)


def get_tar(tar_id: str) -> dict:
    """Latest version of a TAR."""
    return _request("GET", f"/{tar_id}")


def get_version(tar_id: str, version: int) -> dict:
    """A specific version of a TAR; earlier versions stay readable after an update."""
    return _request("GET", f"/version/{tar_id}:{version}")


def get_history(tar_id: str) -> list:
    """All versions of a TAR, oldest first."""
    latest = get_tar(tar_id)
    history = [get_version(tar_id, v) for v in range(1, latest["version"])]
    return history + [latest]
