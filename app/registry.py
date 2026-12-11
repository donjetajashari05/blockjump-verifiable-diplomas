"""Client for the Compellio Registry API (DCAP.Web, /api/v1/TAR).

The registry hashes the request body exactly as it receives it, so the diploma is always
sent in its JCS canonical form: then the on-chain checksum equals SHA-256(JCS(diploma)).
"""
import os
import threading
from urllib.parse import urlparse

import requests

from app.verify import canonical

REGISTRY_URL = os.getenv("REGISTRY_URL", "http://localhost:6060/api/v1/TAR").rstrip("/")
REGISTRY_PORT = urlparse(REGISTRY_URL).port or 80
TIMEOUT = 30  # registering deploys a contract and waits for the receipt
HEADERS = {"Content-Type": "application/json"}

# The Registry does not accept parallel registrations (and the dev server is threaded):
# every POST/PUT, for diplomas and for accreditations, holds this lock.
LOCK = threading.Lock()


class RegistryError(Exception):
    """The registry is unreachable or answered with an error."""


class NotFound(RegistryError):
    """No TAR (or TAR version) with this id."""


class Unreachable(RegistryError):
    """The registry did not answer at all (not running, or timed out)."""


def _error_text(resp) -> str:
    """First line of the registry's error body (DCAP.Web returns a .NET stack trace)."""
    text = (resp.text or "").strip()
    first = text.splitlines()[0] if text else resp.reason
    if "being used by another process" in first:
        return ("the system cannot open its data file. Close TARReceipts.csv "
                "if it is open in Excel or another program, then try again.")
    return first[:300]


def _request(method, path="", **kwargs):
    url = f"{REGISTRY_URL}{path}"
    try:
        resp = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.Timeout as exc:
        raise Unreachable("The diploma system took too long to answer, so nothing was saved. Try again in a moment. "
                            "(Check that the blockchain is running on port 8545.)") from exc
    except requests.RequestException as exc:
        raise Unreachable("The diploma system is offline, so nothing was saved. Try again in a moment. "
                            f"(The Registry is not running on port {REGISTRY_PORT}: start scripts/start-registry.ps1.)") from exc
    if resp.status_code == 404:
        raise NotFound(path)
    if resp.status_code >= 400:
        raise RegistryError(f"The diploma system reported an error ({resp.status_code}): {_error_text(resp)}")
    return resp.json()


def ping() -> bool:
    """True when something answers on the Registry's port (any HTTP status counts)."""
    try:
        requests.get(REGISTRY_URL, timeout=1.5)
        return True
    except requests.RequestException:
        return False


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
