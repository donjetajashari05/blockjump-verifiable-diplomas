"""Register the demo KAA accreditations (acting as the Kosovo Accreditation Agency).

    python scripts/seed_accreditations.py

Registers "Universiteti i Prishtinës" and "UBT" as Accreditation TARs on the Registry and
adds them to the KAA trust list data/accreditations.json. Safe to run again: institutions that
already have a working accreditation are skipped. Run it again after the blockchain or the
Registry was reset (started from empty): the old accreditation TARs no longer exist then.
Needs Ganache and the Registry running (scripts/start-chain.ps1, scripts/start-registry.ps1).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# The Windows console may not be UTF-8: never crash on ✓, ë, …
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
from app import accreditation, registry  # noqa: E402

# Demo data. Decision numbers are placeholders, not real KAA decisions.
ACCREDITATIONS = [
    {"institution": "Universiteti i Prishtinës", "code": "UP", "decision": "KAA-DEMO-2024-001",
     "validFrom": "2024-10-01", "validUntil": "2029-09-30",
     "programs": ["Inxhinieri Kompjuterike", "Telekomunikacion", "Ekonomi", "Juridik",
                  "Mjekësi e Përgjithshme", "Shkenca Kompjuterike"]},
    {"institution": "UBT", "code": "UBT", "decision": "KAA-DEMO-2023-014",
     "validFrom": "2023-07-01", "validUntil": "2028-06-30",
     "programs": ["Shkenca Kompjuterike", "Inxhinieri", "Menaxhment dhe Ekonomi", "Arkitekturë"]},
]


def main() -> int:
    reset = False
    for form in ACCREDITATIONS:
        name = form["institution"]
        try:
            existing = accreditation.for_institution(name)
        except registry.RegistryError as exc:
            print(f"✕ {exc}")
            return 1
        for acc in existing:
            if acc["state"] in ("missing", "invalid"):
                reset = True
                accreditation.forget(acc["id"])
                print(f"  removed {acc['id']} from the trust list: it no longer exists on the blockchain")
        working = [a for a in existing if a["state"] in ("accredited", "not_yet_valid")]
        if working:
            print(f"= {name}: already accredited · {working[0]['id']}")
            continue
        try:
            tar = accreditation.register(accreditation.build(form))
        except registry.RegistryError as exc:
            print(f"✕ {name}: {exc}")
            return 1
        print(f"✓ {name}: accredited · {tar['id']}")
    if reset:
        print("\nThe blockchain or the Registry had been reset. Diplomas issued before the reset point to\n"
              "contracts that no longer exist: issue them again (or empty data/diplomas.json).")
    print(f"\nTrust list: {accreditation.TRUST_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
