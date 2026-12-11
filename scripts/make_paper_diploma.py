"""Make sample paper diplomas (PNG), like the printed diplomas in Kosovo (no QR code).

Print them, or open them on a phone screen, and scan them at /issue: the page reads the
text of the diploma and fills in the form.

    python scripts/make_paper_diploma.py            # three samples in docs/samples/
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent

OUT = ROOT / "docs" / "samples"
FONTS = Path("C:/Windows/Fonts")

SAMPLES = [
    {"diplomaNumber": "UP-FIEK-2025-00123", "holder": "Arta Krasniqi", "institution": "Universiteti i Prishtinës",
     "faculty": "Fakulteti i Inxhinierisë Elektrike dhe Kompjuterike", "program": "Inxhinieri Kompjuterike",
     "degree": "Bachelor", "graduationDate": "2025-07-15", "grade": "8.7"},
    {"diplomaNumber": "UP-FE-2025-00087", "holder": "Driton Berisha", "institution": "Universiteti i Prishtinës",
     "faculty": "Fakulteti Ekonomik", "program": "Ekonomi", "degree": "Bachelor",
     "graduationDate": "2025-07-10", "grade": "8.1"},
    {"diplomaNumber": "UBT-SHKI-2025-00042", "holder": "Blerta Gashi", "institution": "UBT",
     "faculty": "Shkenca Kompjuterike dhe Inxhinieri", "program": "Shkenca Kompjuterike", "degree": "Master",
     "graduationDate": "2025-09-30", "grade": "9.2"},
    # Not accredited by the KAA: /issue refuses it; scripts/register_fake_diploma.py registers it
    # straight on the Registry, like an attacker would, for the "Issuer is not accredited" demo.
    {"diplomaNumber": "UF-2025-00999", "holder": "Besnik Morina", "institution": "Universiteti Fals",
     "faculty": "Fakulteti i Shkencave Kompjuterike", "program": "Shkenca Kompjuterike", "degree": "Bachelor",
     "graduationDate": "2025-06-30", "grade": "9.9"},
]


def font(name, size):
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:
        return ImageFont.load_default(size)


def make(d: dict) -> Path:
    W, H = 2000, 1414  # A4 landscape at ~170 dpi
    img = Image.new("RGB", (W, H), "#fdfbf6")
    draw = ImageDraw.Draw(img)
    navy, muted, ink = "#0c1b33", "#667085", "#101828"
    draw.rectangle([30, 30, W - 30, H - 30], outline=navy, width=8)
    draw.rectangle([50, 50, W - 50, H - 50], outline=navy, width=2)

    def center(text, f, y, fill=ink):
        w = draw.textlength(text, font=f)
        draw.text(((W - w) / 2, y), text, font=f, fill=fill)

    center(d["institution"].upper(), font("arialbd.ttf", 46), 120, muted)
    center(d["faculty"], font("arial.ttf", 34), 185, muted)
    center("DIPLOMË", font("georgiab.ttf", 90), 270, navy)
    center("I jepet", font("arial.ttf", 36), 410, muted)
    center(d["holder"], font("georgiab.ttf", 110), 465)
    center(f"Programi: {d['program']}", font("arial.ttf", 40), 640, ink)
    center(f"Niveli: {d['degree']}", font("arial.ttf", 40), 705, ink)
    center(f"Nota mesatare: {d['grade']}", font("arial.ttf", 40), 770, ink)
    y, m, dd = d["graduationDate"].split("-")
    center(f"Data e diplomimit: {dd}.{m}.{y}", font("arial.ttf", 40), 835, ink)

    draw.line([140, 1110, 640, 1110], fill=ink, width=2)
    draw.text((140, 1060), "Dekani", font=font("arial.ttf", 30), fill=muted)
    draw.line([W - 640, 1110, W - 140, 1110], fill=ink, width=2)
    draw.text((W - 640, 1060), "Rektori", font=font("arial.ttf", 30), fill=muted)
    center(f"Nr. {d['diplomaNumber']}", font("consola.ttf", 38), 1200, ink)

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"paper-{d['diplomaNumber']}.png"
    img.save(path)
    return path


if __name__ == "__main__":
    for sample in SAMPLES:
        print(make(sample))
