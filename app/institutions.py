"""Institution branding on the verification pages: emblem, short name and accent colour.

The rest of the design stays the same for every institution; only the institution
banner and its accent colour change.

Emblems: app/static/img/institutions/<key>.svg are neutral placeholders (initials).
To use an official emblem, put <key>.png (or <key>-official.svg) in the same folder;
it is picked up automatically. Official emblems belong to the institutions: use them
only with their permission. The colours below are placeholders too.
"""
import unicodedata
from pathlib import Path

IMG_DIR = Path(__file__).resolve().parent / "static" / "img" / "institutions"

INSTITUTIONS = [
    {
        "key": "ubt",
        "name": "UBT – Higher Education Institution",
        "short": "UBT",
        "color": "#1d4f91",
        "match": ["ubt", "kolegji ubt"],
    },
    {
        "key": "up",
        "name": "University of Prishtina \"Hasan Prishtina\"",
        "short": "UP",
        "color": "#8c1d2c",
        "match": ["prishtin", "pristina", "hasan prishtina", "up"],
    },
]

DEFAULT = {"key": "default", "name": None, "short": None, "color": "#2753c9"}


def _normalize(text: str) -> str:
    """Lowercase and drop accents, so 'Prishtinës' matches 'prishtin'."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return text.lower()


def _emblem(key: str) -> str:
    for name in (f"{key}.png", f"{key}-official.svg", f"{key}.svg"):
        if (IMG_DIR / name).exists():
            return f"img/institutions/{name}"
    return "img/institutions/default.svg"


def for_diploma(diploma: dict) -> dict:
    """Branding for the institution named in the diploma (default branding if unknown)."""
    raw = (diploma or {}).get("institution", "")
    text = _normalize(raw)
    words = set(text.replace("-", " ").replace(",", " ").split())
    for inst in INSTITUTIONS:
        for m in inst["match"]:
            # short codes ('up', 'ubt') must be whole words; longer patterns may be substrings
            if (len(m) <= 3 and m in words) or (len(m) > 3 and m in text):
                return {**inst, "emblem": _emblem(inst["key"]), "raw": raw}
    return {**DEFAULT, "name": raw or "Unknown institution", "emblem": _emblem("default"), "raw": raw}
