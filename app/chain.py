"""Read checksums straight from the TAR smart contract over JSON-RPC, without the Registry.

Every TAR is its own contract (address = last part of the TAR id). The contract counts
versions from 0, the Registry from 1.
"""
import os

import requests

# 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first and Ganache listens on
# IPv4 only, which made every call wait about 2 seconds.
RPC_URL = os.getenv("CHAIN_RPC_URL", "http://127.0.0.1:8545")
TIMEOUT = 10

# keccak256(signature)[:4], checked with web3_sha3 on Ganache
SEL_TOTAL_VERSIONS = "0x0644f83a"  # totalVersions()
SEL_GET_CHECKSUM = "0x4c9c2757"    # getChecksum(uint256)


class ChainError(Exception):
    pass


def contract_address(tar_id: str) -> str:
    """urn:tar:eip155.31337:0xabc... -> 0xabc..."""
    address = tar_id.rsplit(":", 1)[-1]
    return address if address.lower().startswith("0x") else "0x" + address


def _call(to: str, data: str) -> str:
    payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": to, "data": data}, "latest"]}
    try:
        resp = requests.post(RPC_URL, json=payload, timeout=TIMEOUT).json()
    except (requests.RequestException, ValueError) as exc:
        raise ChainError(f"The blockchain does not answer at {RPC_URL}") from exc
    if "error" in resp or resp.get("result") in (None, "0x"):
        raise ChainError(f"Could not read the smart contract: {resp.get('error', 'no contract at this address')}")
    return resp["result"]


def checksums(tar_id: str) -> list:
    """All checksums stored in the contract, oldest first, as lowercase hex without 0x."""
    address = contract_address(tar_id)
    total = int(_call(address, SEL_TOTAL_VERSIONS), 16)
    return [_call(address, SEL_GET_CHECKSUM + f"{v:064x}")[2:].lower() for v in range(total)]


def block_number() -> int:
    """Latest block on the chain (shown after a registration)."""
    payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
    try:
        resp = requests.post(RPC_URL, json=payload, timeout=TIMEOUT).json()
        return int(resp["result"], 16)
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise ChainError(f"The blockchain does not answer at {RPC_URL}") from exc
