"""Rule-based classification and DRY-RUN destination planning. First matching rule wins; no match
is "unclassified" and goes to a review path. Rules are validated at load (default-deny style):
unknown keys, bad regexes, absolute or '..' destinations and unknown placeholders are rejected."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from typing import Optional

from .store import Entry

_PLACEHOLDERS = {"yyyy", "mm", "dd", "name"}
_MATCH_KEYS = {"ext", "name_regex", "path_prefix", "min_size", "max_size"}
_RULE_KEYS = {"id", "category", "match", "dest", "handoff"}
UNCLASSIFIED_DEST = "GNUVERSE-Intake/_review/{yyyy}/{yyyy}-{mm}/{name}"
DEFAULT_RULES = os.path.join(os.path.dirname(__file__), "rules.toml")

_MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif", "heic": "image/heic",
         "heif": "image/heif", "tif": "image/tiff", "tiff": "image/tiff", "dng": "image/x-adobe-dng", "mp4": "video/mp4",
         "mov": "video/quicktime", "m4v": "video/x-m4v", "avi": "video/x-msvideo", "mkv": "video/x-matroska", "webm": "video/webm",
         "m4a": "audio/mp4", "mp3": "audio/mpeg", "wav": "audio/wav", "aac": "audio/aac", "flac": "audio/flac", "ogg": "audio/ogg",
         "pdf": "application/pdf", "txt": "text/plain", "md": "text/markdown", "csv": "text/csv"}


class RulesError(Exception):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    exts: frozenset
    name_re: Optional[re.Pattern]
    path_prefix: Optional[str]
    min_size: Optional[int]
    max_size: Optional[int]
    dest: str
    handoff: bool


@dataclass(frozen=True)
class Classification:
    category: str
    rule_id: str
    planned_dest: str
    handoff: bool
    domain: str
    review_required: bool
    mime: str


def _check_dest(d: str, where: str) -> None:
    if d.startswith("/") or ".." in d.split("/") or "\\" in d:
        raise RulesError(f"{where}: destination must be relative with no '..': {d!r}")
    for ph in re.findall(r"\{(\w+)\}", d):
        if ph not in _PLACEHOLDERS:
            raise RulesError(f"{where}: unknown placeholder {{{ph}}}")


def load_rules(path: Optional[str] = None) -> list[Rule]:
    with open(path or DEFAULT_RULES, "rb") as f:
        raw = tomllib.load(f)
    out: list[Rule] = []
    seen: set[str] = set()
    for i, r in enumerate(raw.get("rule", [])):
        where = f"rule[{i}]"
        extra = set(r) - _RULE_KEYS
        if extra:
            raise RulesError(f"{where}: unknown keys {sorted(extra)}")
        rid = r.get("id")
        if not rid or rid in seen:
            raise RulesError(f"{where}: missing or duplicate id")
        seen.add(rid)
        m = r.get("match", {})
        if set(m) - _MATCH_KEYS:
            raise RulesError(f"{rid}: unknown match keys {sorted(set(m) - _MATCH_KEYS)}")
        try:
            name_re = re.compile(m["name_regex"]) if "name_regex" in m else None
        except re.error as e:
            raise RulesError(f"{rid}: bad name_regex: {e}") from None
        _check_dest(r.get("dest", ""), rid)
        if not r.get("category"):
            raise RulesError(f"{rid}: category required")
        out.append(Rule(rid, r["category"], frozenset(x.lower() for x in m.get("ext", [])), name_re, (m.get("path_prefix") or None),
                        m.get("min_size"), m.get("max_size"), r["dest"], bool(r.get("handoff", False))))
    return out


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _date(e: Entry, rule_re: Optional[re.Pattern]) -> tuple[str, str, str]:
    if rule_re:
        mt = rule_re.match(e.name)
        if mt and {"y", "m", "d"} <= set(mt.groupdict()):
            y, mo, d = mt.group("y"), mt.group("m"), mt.group("d")
            if 1990 <= int(y) <= 2100 and 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
                return y, mo, d
    ts = e.client_modified or e.server_modified or ""
    mt = re.match(r"(\d{4})-(\d{2})-(\d{2})", ts)
    return mt.groups() if mt else ("0000", "00", "00")


def _safe_name(n: str) -> str:
    return re.sub(r"[^\w.\- ]", "_", n.replace("/", "_")).strip(". ") or "unnamed"


def classify(e: Entry, rules: list[Rule]) -> Classification:
    ext = _ext(e.name)
    for r in rules:
        if r.exts and ext not in r.exts:
            continue
        if r.name_re and not r.name_re.match(e.name):
            continue
        if r.path_prefix and not e.path.lower().startswith(r.path_prefix.lower()):
            continue
        if r.min_size is not None and e.size < r.min_size:
            continue
        if r.max_size is not None and e.size > r.max_size:
            continue
        y, mo, d = _date(e, r.name_re)
        dest = r.dest.format(yyyy=y, mm=mo, dd=d, name=_safe_name(e.name))
        return Classification(r.category, r.id, dest, r.handoff, "unassigned", True, _MIME.get(ext, "application/octet-stream"))
    y, mo, d = _date(e, None)
    return Classification("unclassified", "none", UNCLASSIFIED_DEST.format(yyyy=y, mm=mo, dd=d, name=_safe_name(e.name)), False, "unassigned", True,
                          _MIME.get(ext, "application/octet-stream"))
