from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
from pathlib import Path


KEY_RE = re.compile(r"^[A-Z]{5}(?:-[A-Z]{5}){4}$")
PLAIN_RE = re.compile(r"[A-Z]{5}(?:-[A-Z]{5}){4};")


class KeyFormatError(ValueError):
    pass


def normalize_key(value: str) -> str:
    cleaned = (value or "").strip().upper()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    compact = re.sub(r"[^A-Z]", "", cleaned)
    if len(compact) != 25:
        raise KeyFormatError("Key must contain exactly 25 uppercase English letters.")
    formatted = "-".join(compact[index:index + 5] for index in range(0, 25, 5))
    if not KEY_RE.fullmatch(formatted):
        raise KeyFormatError("Key must use the XXXXX-XXXXX-XXXXX-XXXXX-XXXXX format.")
    return formatted


def generate_key() -> str:
    alphabet = string.ascii_uppercase
    raw = "".join(secrets.choice(alphabet) for _ in range(25))
    return normalize_key(raw)


def key_hash(value: str) -> str:
    normalized = normalize_key(value)
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def load_plain_keys(path: str | Path) -> list[str]:
    key_path = Path(path)
    if not key_path.exists():
        return []
    text = key_path.read_text(encoding="utf-8")
    keys: list[str] = []
    for match in PLAIN_RE.finditer(text):
        keys.append(normalize_key(match.group(0)))
    return keys


def load_key_hashes(path: str | Path) -> set[str]:
    return {key_hash(key) for key in load_plain_keys(path)}


def append_key(path: str | Path, value: str) -> str:
    normalized = normalize_key(value)
    key_path = Path(path)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    existing = set(load_plain_keys(key_path))
    if normalized not in existing:
        with key_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{normalized};\n")
    return normalized


def verify_key_hash(candidate_hash: str, allowed_hashes: set[str]) -> bool:
    if not candidate_hash or not re.fullmatch(r"[0-9a-fA-F]{64}", candidate_hash):
        return False
    normalized = candidate_hash.lower()
    return any(hmac.compare_digest(normalized, allowed) for allowed in allowed_hashes)

