# DiplomaCheck

Verifiable digital diplomas on the **Compellio Registry API** – BlockJump Open Innovation Challenges, Challenge 1 (Certifications).

- **Issuer** (university) issues a diploma → registered as a TAR on the blockchain → QR code generated.
- **Verifier** (employer) scans the QR → app recomputes SHA-256(JCS(payload)) and compares it with the on-chain checksum.

## Structure
```
app/            Flask web app
  main.py         routes (issue, verify, revoke)
  registry.py     client for the Compellio Registry API
  verify.py       JCS canonicalisation + SHA-256 check
  templates/      HTML pages
  static/         CSS and generated QR codes
docs/           PoC report and screenshots
scripts/        helper scripts (start chain / registry)
```

## Run
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python -m app.main
```
Open http://localhost:5000
