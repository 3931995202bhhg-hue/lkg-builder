"""Shared primitives: normalisation, ids, IO, span search.

Everything the pipeline calls "evidence" ends up here: a quote is evidence only
when ``locate(page_text, quote)`` returns a real offset range. No model help, no
fuzzy fallback for acceptance — fuzzy matching is only used to *repair*.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import unicodedata
from pathlib import Path

NORM_VERSION = "nfkc+ws-collapse@1"

_LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}
_QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
}
_DASHES = {
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
    "\u2014": "-", "\u2212": "-",
}
_SPACES = re.compile(r"[\s\u00a0\u2000-\u200b\u202f\u205f\u3000]+")


def norm(text: str) -> str:
    """Fixed, versioned normalisation. Offsets in results refer to THIS string."""
    if text is None:
        return ""
    out = unicodedata.normalize("NFKC", str(text))
    for src, dst in _LIGATURES.items():
        out = out.replace(src, dst)
    for src, dst in _QUOTES.items():
        out = out.replace(src, dst)
    for src, dst in _DASHES.items():
        out = out.replace(src, dst)
    out = out.replace("\u00ad", "")          # soft hyphen
    return _SPACES.sub(" ", out).strip()


def norm_with_map(raw: str) -> tuple[str, list[int]]:
    """Normalise and keep, for every normalised character, its raw index."""
    keep, index = [], []
    for i, ch in enumerate(raw):
        piece = unicodedata.normalize("NFKC", ch)
        for src, dst in _LIGATURES.items():
            piece = piece.replace(src, dst)
        piece = _QUOTES.get(piece, piece)
        piece = _DASHES.get(piece, piece)
        if piece == "\u00ad":
            continue
        if piece.isspace():
            if keep and keep[-1] == " ":
                continue
            piece = " "
        for c in piece:
            keep.append(c)
            index.append(i)
    return "".join(keep).strip(), index


def locate(text_norm: str, quote: str) -> tuple[int, int] | None:
    """Exact, whitespace-insensitive containment. Returns (start, end) or None."""
    q = norm(quote)
    if not q:
        return None
    start = text_norm.find(q)
    if start < 0:
        return None
    return start, start + len(q)


def nearest(text_norm: str, quote: str, k: int = 3, window: int = 220) -> list[dict]:
    """Closest real spans, for repairing a rejected quote. Never used to accept."""
    q = norm(quote)
    if not q:
        return []
    cands: list[tuple[float, int, int]] = []
    step = max(40, window // 3)
    for start in range(0, max(1, len(text_norm) - 20), step):
        chunk = text_norm[start:start + window]
        ratio = difflib.SequenceMatcher(None, q, chunk).quick_ratio()
        if ratio < 0.55:
            continue
        sm = difflib.SequenceMatcher(None, q, chunk)
        block = sm.find_longest_match(0, len(q), 0, len(chunk))
        if block.size < max(12, len(q) // 3):
            continue
        cands.append((block.size / max(len(q), 1), start, start + len(chunk)))
    cands.sort(reverse=True)
    out, seen = [], set()
    for score, a, b in cands[:12]:
        key = (a // 60, b // 60)
        if key in seen:
            continue
        seen.add(key)
        out.append({"start": a, "end": b, "score": round(score, 3), "text": text_norm[a:b]})
        if len(out) >= k:
            break
    return out


def digest(*parts: object, n: int = 32) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()[:n]


def node_id(kind: str, *parts: object) -> str:
    return f"node:{kind}:{digest(*parts, n=16)}"


def edge_id(*parts: object) -> str:
    return f"edge:{digest(*parts, n=16)}"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path: Path, data: object) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def slug(text: str, n: int = 48) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", norm(text)).strip("-").lower()
    return s[:n] or "x"


def short(text: str, n: int = 160) -> str:
    t = norm(text)
    return t if len(t) <= n else t[: n - 1] + "…"
