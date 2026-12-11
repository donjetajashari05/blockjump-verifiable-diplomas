"""Demo attack: a fake university registers its own "accreditation" and a diploma straight on
the Registry, bypassing DiplomaCheck and the KAA, and builds a convincing digital diploma PDF.

    python scripts/register_fake_diploma.py

Upload the PDF it prints at /verify (with the TAR ID it prints): the diploma's own fingerprint
matches the blockchain, yet the result is "Issuer is not accredited", because the accreditation
it points to is not in the KAA's trust list (data/accreditations.json).
The paper version is docs/samples/paper-UF-2025-00999.png (scripts/make_paper_diploma.py).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The Windows console may not be UTF-8: never crash on ✓, ë, …
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
from app import accreditation, digital, registry  # noqa: E402
from app.main import APP_DIR, base_url, make_qr  # noqa: E402

FAKE = {"diplomaNumber": "UF-2025-00999", "holder": "Besnik Morina", "institution": "Universiteti Fals",
        "faculty": "Fakulteti i Shkencave Kompjuterike", "program": "Shkenca Kompjuterike",
        "degree": "Bachelor", "graduationDate": "2025-06-30", "grade": "9.9"}


def main() -> int:
    try:
        # 1. The attacker writes its own accreditation: same type and fields as the KAA's.
        fake_acc = registry.create_tar({
            "type": "Accreditation", "accreditor": accreditation.KAA_NAME, "institution": FAKE["institution"],
            "code": "UF", "decision": "FAKE-001", "validFrom": "2020-01-01", "validUntil": "2030-12-31",
            "programs": [FAKE["program"]], "status": "valid"})
        # 2. ...and a diploma pointing to it, in the shared diploma format.
        payload = {"type": "Diploma", **FAKE, "status": "valid", "accreditation": fake_acc["id"]}
        tar = registry.create_tar(payload)
    except registry.RegistryError as exc:
        print(f"✕ {exc}")
        return 1
    # 3. A digital diploma that looks exactly like a real one.
    qr = APP_DIR / "static" / make_qr(tar["id"])
    from app.verify import checksum
    pdf = digital.make_pdf(payload, tar["id"], checksum(payload), f"{base_url()}/verify/{tar['id']}", qr)
    out = ROOT / "data" / f"fake-diploma-{FAKE['diplomaNumber']}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf)
    print(f"Fake accreditation TAR (not KAA's): {fake_acc['id']}")
    print(f"Fake diploma TAR ID:                {tar['id']}")
    print(f"Digital diploma PDF:                {out}")
    print(f"\nUpload the PDF at {base_url()}/verify with the TAR ID above, or open {base_url()}/verify/{tar['id']}")
    print("Expected: red \"Issuer is not accredited\", although the diploma's own fingerprint matches.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
