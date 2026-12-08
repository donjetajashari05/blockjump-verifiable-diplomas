"""Remove stale rows from the Registry's TARReceipts.csv.

When Ganache starts from an empty chain, new TAR contracts get the same addresses as old
ones (0x5fbdb..., 0xe7f17..., ...). The Registry then holds several rows with the same TAR
id and always returns the first, i.e. an old diploma, so verification reports
"The Registry's data does not match the smart contract".

This keeps only the rows whose checksum is the one stored in the contract on the current
chain (the newest such row if there are several) and moves everything else to a backup
folder. Nothing on the chain changes.

    python scripts/clean_registry.py                 # storage C:\\blockjump\\data
    python scripts/clean_registry.py D:\\dcap-data    # other storage folder
    python scripts/clean_registry.py --dry-run       # only show what would change

Close TARReceipts.csv in Excel first.
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()
from app import chain  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
dry_run = "--dry-run" in sys.argv
storage = Path(args[0] if args else r"C:\blockjump\data")
csv = storage / "TARReceipts.csv"

rows = [line.split(";") for line in csv.read_text(encoding="utf-8").splitlines() if line.strip()]
on_chain = {}
keep = {}  # (tar_id, version) -> row; later rows win
for row in rows:
    tar_id, receipt, checksum, version = row[0], row[1], row[2], int(row[3])
    if tar_id not in on_chain:
        try:
            on_chain[tar_id] = chain.checksums(tar_id)
        except chain.ChainError:
            on_chain[tar_id] = []  # no contract at this address on the current chain
    sums = on_chain[tar_id]
    if version <= len(sums) and sums[version - 1] == checksum.lower().removeprefix("0x"):
        keep[(tar_id, version)] = row

kept = list(keep.values())
removed = [r for r in rows if r not in kept]
for r in kept:
    print("keep   ", r[0], "v" + r[3], r[2][:12])
for r in removed:
    print("remove ", r[0], "v" + r[3], r[2][:12])
if dry_run or not removed:
    print("Nothing changed." if not removed else "Dry run: nothing changed.")
    sys.exit(0)

backup = storage.parent / f"{storage.name}-backup-{datetime.now():%Y%m%d-%H%M%S}"
backup.mkdir()
shutil.copy2(csv, backup / csv.name)
kept_receipts = {r[1] for r in kept}
for r in removed:
    f = storage / f"{r[1]}.json"
    if f.exists() and r[1] not in kept_receipts:
        shutil.move(str(f), backup / f.name)
with csv.open("w", encoding="utf-8", newline="") as f:  # the Registry writes CRLF
    f.write("".join(";".join(r) + "\r\n" for r in kept))
print(f"Removed {len(removed)} stale rows. Backup: {backup}")
