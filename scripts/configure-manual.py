"""Prepare a private configuration for the existing Linux installation, without printing values."""

import getpass
import grp
import os
import re
import secrets
import sys
import warnings
from pathlib import Path


def read_hidden(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt).strip()


def card_input(prompt: str) -> str:
    digits = read_hidden(prompt).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    return digits.replace(" ", "").replace("-", "")


def prepare(destination: Path) -> None:
    config = Path("/etc/chitoproject/chitoproject.env")
    if os.geteuid() != 0 or config.is_symlink() or not config.is_file():
        raise SystemExit("Expected the existing private configuration and root access.")
    with open("/dev/tty", "rb") as terminal:
        if not terminal.isatty():
            raise SystemExit("An interactive SSH terminal is required.")
    lines = config.read_text(encoding="utf-8").splitlines()
    keep = []
    archive_key = None
    for line in lines:
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*=(.*)$", line)
        if match:
            name, raw = match.groups()
            name = name.upper()
            if name in {"PAYMENT_MODE", "ZARINPAL_ENABLED", "MANUAL_PAYMENT_CARD", "MANUAL_PAYMENT_HOLDER"}:
                continue
            if name == "PAYMENT_ARCHIVE_KEY":
                if archive_key is not None:
                    raise SystemExit("Duplicate archive key entries. Resolve them before deployment.")
                archive_key = raw.strip()
                if archive_key in {"", "''", '""'}:
                    archive_key = ""
                    continue
                if len(archive_key.strip("'\"").encode()) < 32 or archive_key.startswith("#"):
                    raise SystemExit("Invalid existing archive key. Restore it before deployment.")
        keep.append(line)
    card = card_input("Destination card (16 digits, hidden): ")
    if not re.fullmatch(r"[0-9]{16}", card) or len(set(card)) == 1:
        raise SystemExit("Invalid card number.")
    if card != card_input("Repeat card (hidden): "):
        raise SystemExit("Card numbers differ. No change made.")
    holder = read_hidden("Cardholder full name (hidden): ")
    if not 2 <= len(holder) <= 100 or not all(c.isalpha() or c in " -.\u200c" for c in holder):
        raise SystemExit("Enter a name using letters and spaces.")
    if not archive_key:
        keep.append("PAYMENT_ARCHIVE_KEY=" + secrets.token_hex(32))
    keep.extend(["PAYMENT_MODE=manual_card", "ZARINPAL_ENABLED=false", "MANUAL_PAYMENT_CARD=" + card,
                 'MANUAL_PAYMENT_HOLDER="' + holder + '"'])
    with destination.open("x", encoding="utf-8") as output:
        os.fchown(output.fileno(), 0, grp.getgrnam("chitoproject").gr_gid)
        os.fchmod(output.fileno(), 0o640)
        output.write("\n".join(keep) + "\n")
        output.flush()
        os.fsync(output.fileno())


if __name__ == "__main__":
    os.umask(0o077)
    prepare(Path(sys.argv[1]))
