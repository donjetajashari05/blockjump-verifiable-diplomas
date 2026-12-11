"""Sign-in for the two kinds of staff: universities and the KAA. Verification stays public.

Accounts (PoC: passwords in .env, see .env.example):
    KAA_PASSWORD=...             the Kosovo Accreditation Agency
    UNI_PASSWORD_UP=...          one line per university; the suffix is the code of its
    UNI_PASSWORD_UBT=...         KAA accreditation ("code" in the accreditation TAR)

A university account is tied to its accreditation: once signed in, it can only issue,
see and revoke diplomas of its own institution. The institution comes from the session,
never from the form. In production every institution would have its own users and keys;
here one password per institution is enough to show the separation of roles.
"""
import hmac
import os

from app import accreditation
from app.accreditation import normalize

PREFIX = "UNI_PASSWORD_"


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def kaa_enabled() -> bool:
    return bool(os.getenv("KAA_PASSWORD"))


def check_kaa(password: str) -> bool:
    expected = os.getenv("KAA_PASSWORD", "")
    return bool(expected) and _same(password, expected)


def university_codes() -> list:
    """Codes that have a password in .env, e.g. ['AAB', 'UBT', 'UP']."""
    return sorted(k[len(PREFIX):].upper() for k, v in os.environ.items() if k.startswith(PREFIX) and v)


def check_university(code: str, password: str) -> bool:
    expected = os.getenv(PREFIX + code.upper(), "")
    return bool(expected) and _same(password, expected)


def _trusted_for(code: str) -> list:
    """(tar_id, meta) of the KAA accreditations registered with this code, newest first."""
    rows = [(t, m) for t, m in accreditation.load_trusted().items() if m.get("code", "").upper() == code.upper()]
    return sorted(rows, key=lambda r: r[1].get("created_at", ""), reverse=True)


def label(code: str) -> str:
    """Name shown on the sign-in page: the newest accreditation's institution, else the code."""
    rows = _trusted_for(code)
    return rows[0][1]["institution"] if rows else code


def university(code: str) -> dict:
    """The institution a university account acts for, decided at sign-in.

    Its official name is taken from its KAA accreditation (the one that is accredited today,
    else the newest). Returns None when the KAA has never accredited this code.
    """
    rows = _trusted_for(code)
    if not rows:
        return None
    chosen = rows[0]
    for tar_id, meta in rows:
        if accreditation.get(tar_id)["state"] == "accredited":
            chosen = (tar_id, meta)
            break
    return {"role": "university", "code": code.upper(), "institution": chosen[1]["institution"]}


SMALL_WORDS = {"i", "e", "te", "dhe", "se", "ne", "of", "the", "and", "for"}


def name_key(text: str) -> str:
    """'UNIVERSITETI I PRISHTINËS' and 'Universiteti Prishtinës' -> 'prishtines universiteti':
    no case, accents, punctuation or small words, so a name read from a scan still matches.
    issue-accreditation.js computes the same key in the browser."""
    words = "".join(ch if ch.isalnum() else " " for ch in normalize(text or "")).split()
    return " ".join(sorted(w for w in words if w not in SMALL_WORDS))


def names_of(code: str) -> set:
    """Every way this institution may be written: its code and the names in its accreditations."""
    names = {name_key(code)}
    names |= {name_key(m["institution"]) for _, m in _trusted_for(code)}
    return names - {""}


def accreditation_ids(code: str) -> set:
    return {t for t, _ in _trusted_for(code)}


def is_own_institution(text: str, code: str) -> bool:
    """Does an institution name (e.g. read from a paper diploma) belong to this account?"""
    return name_key(text) in names_of(code)


def owns(payload: dict, code: str) -> bool:
    """Was this diploma issued by the institution of this account?"""
    acc = (payload or {}).get("accreditation")
    if acc:
        return acc in accreditation_ids(code)
    return is_own_institution((payload or {}).get("institution", ""), code)  # diplomas from before accreditation
