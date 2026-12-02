"""AI-slop detector for design output (HTML, CSS, and text).

A stdlib-only, deterministic scanner for a target project's rendered
output. It never executes the scanned content, never uses the network,
and never depends on a third-party package. It reports findings with
severities, a weighted score, and a band, following the pattern of
``aperio.skillspector``.

Rules are original to Aperio and are tied to the target project's own
inputs: a supplied colour palette and a supplied ban list. Without a
palette, off-palette colours are not flagged, because there is nothing
to compare against. Without a ban list, banned-phrase findings are not
raised. The scanner cannot know whether a statistic is true; it flags
statistic and credential phrasing that needs evidence, and an approved
claim can be kept out of the flagged set by not using the flagged
phrasing or by recording it as an approved claim in the target project.

Severity bands (score is the sum of severity weights, no multiplier):

* 0-20 CLEAN: no action suggested by this scanner alone.
* 21-50 REVIEW: surface the findings to the owner before shipping.
* 51+ REWORK: rework the flagged output before shipping.

Deferred, intentionally not in this chunk: no CLI command and no
blocking gate are wired up here. A future chunk may add a read-only
CLI command and, only with explicit owner approval, an advisory or
blocking gate. Until then, call :func:`scan` or :func:`scan_text`
from code and treat the result as advisory findings only.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 500

SEVERITY_WEIGHTS = {"CRITICAL": 50, "HIGH": 25, "MEDIUM": 10, "LOW": 5}

_SCAN_SUFFIXES = {".html", ".htm", ".css", ".scss", ".md", ".txt", ".json", ".svg", ".xml"}

_HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001F64F\U0001F680-\U0001F6FF\U0001F900-\U0001F9FF\u2600-\u26FF\u2700-\u27BF]"
)

_DEFAULT_GRADIENT_HEXES = {
    "#667eea",
    "#764ba2",
    "#8b5cf6",
    "#6366f1",
    "#7c3aed",
    "#a855f7",
    "#9333ea",
    "#3b82f6",
    "#2563eb",
}

_GENERIC_PHRASES = (
    "welcome to our website",
    "we create amazing experiences",
    "innovative solutions",
    "your vision",
    "transform your business",
    "unleash your potential",
    "elevate your brand",
    "discover amazing",
)

_REPETITION_THRESHOLD = 3


def band_for(score: float) -> tuple[str, str]:
    """Return the band and recommended action for a score."""
    if score <= 20:
        return "CLEAN", "no action suggested by this scanner alone"
    if score <= 50:
        return "REVIEW", "surface the findings to the owner before shipping"
    return "REWORK", "rework the flagged output before shipping"


class _Rule:
    """One per-line detection rule: id, severity, description, patterns."""

    def __init__(self, cid: str, severity: str, description: str, patterns: list[str]) -> None:
        self.cid = cid
        self.severity = severity
        self.description = description
        self.regexes = [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


_LINE_RULES: list[_Rule] = [
    _Rule(
        "SL1",
        "MEDIUM",
        "generic gradient / shine-sweep placeholder",
        [
            r"shimmer",
            r"shine[\s_-]?sweep",
            r"skeleton[^\n]*gradient",
            r"gradient[^\n]*skeleton",
            r"@keyframes\s+[A-Za-z0-9_-]*(?:shimmer|shine|sweep)",
        ],
    ),
    _Rule(
        "SL4",
        "HIGH",
        "lorem / placeholder text presented as real content",
        [
            r"lorem\s+ipsum",
            r"dolor\s+sit\s+amet",
            r"your\s+text\s+here",
            r"dummy\s+text",
            r"sample\s+(?:text|content|headline)",
            r"insert\s+text\s+here",
            r"headline\s+goes\s+here",
        ],
    ),
    _Rule(
        "SL5",
        "HIGH",
        "statistic / credential phrasing that needs evidence",
        [
            r"award[\s_-]?winning",
            r"\b\d+(?:\.\d+)?%\s+(?:customer\s+)?satisfaction\b",
            r"\b\d+(?:\.\d+)?%\s+of\s+(?:clients|customers|users)\b",
            r"trusted\s+by\s+(?:over\s+)?\d",
            r"\b\d{4,}[\d,]*\+?\s+(?:happy\s+)?(?:clients|customers|users)\b",
            r"\b\d+\+?\s+awards?\b",
            r"\b(?:best|#1|number\s+one)\b[^\n]*\b(?:designer|agency|studio)\b",
        ],
    ),
]


def _normalize_hex(value: str) -> str | None:
    """Normalize a hex colour to lowercase six-digit form, or None."""
    text = value.strip().lower()
    if not text.startswith("#"):
        return None
    digits = text[1:]
    if len(digits) == 3 and all(c in "0123456789abcdef" for c in digits):
        return "#" + "".join(c * 2 for c in digits)
    if len(digits) == 6 and all(c in "0123456789abcdef" for c in digits):
        return text
    return None


def parse_tokens(text: str) -> set[str]:
    """Extract normalized hex colours from JSON, CSS, or plain text."""
    colours: set[str] = set()
    for match in _HEX_RE.finditer(text):
        normalized = _normalize_hex(match.group(0))
        if normalized is not None:
            colours.add(normalized)
    return colours


def load_palette(path: str | Path) -> set[str]:
    """Load a colour palette from a token file (JSON, CSS, or text)."""
    target = Path(path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"no such palette file: {target}")
    return parse_tokens(target.read_text(encoding="utf-8", errors="replace"))


def _resolve_palette(
    palette: Iterable[str] | None,
    palette_text: str | None,
) -> set[str] | None:
    """Combine an explicit palette and palette text into one set."""
    resolved: set[str] = set()
    supplied = False
    if palette is not None:
        supplied = True
        for value in palette:
            normalized = _normalize_hex(str(value))
            if normalized is not None:
                resolved.add(normalized)
    if palette_text is not None:
        supplied = True
        resolved.update(parse_tokens(palette_text))
    if not supplied:
        return None
    return resolved


def _finding(
    category: str,
    severity: str,
    description: str,
    filename: str,
    line_no: int,
    evidence: str,
) -> dict[str, Any]:
    """Build one finding dict in the skillspector shape."""
    clean_evidence = " ".join(evidence.strip().split())[:120]
    return {
        "category": category,
        "severity": severity,
        "description": description,
        "file": filename,
        "line": line_no,
        "evidence": clean_evidence,
    }


def _is_default_gradient(line: str) -> bool:
    """Check whether one line is a default purple-blue gradient."""
    lowered = line.lower()
    if "gradient" not in lowered:
        return False
    found = {hex_value for hex_value in _DEFAULT_GRADIENT_HEXES if hex_value in lowered}
    if len(found) >= 2:
        return True
    if "purple" in lowered and "blue" in lowered:
        return True
    return "#667eea" in lowered


def _off_palette_colours(line: str, palette: set[str]) -> list[str]:
    """Return distinct off-palette colours found in one line, in order."""
    seen: list[str] = []
    for match in _HEX_RE.finditer(line):
        normalized = _normalize_hex(match.group(0))
        if normalized is not None and normalized not in palette and normalized not in seen:
            seen.append(normalized)
    return seen


def _per_line_findings(
    text: str,
    filename: str,
    palette: set[str] | None,
    banned_phrases: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Flag per-line rules. One finding per rule per line, at most."""
    findings: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in _LINE_RULES:
            if any(regex.search(line) for regex in rule.regexes):
                findings.append(
                    _finding(rule.cid, rule.severity, rule.description, filename, line_no, line)
                )
        if _is_default_gradient(line):
            findings.append(
                _finding(
                    "SL2",
                    "MEDIUM",
                    "default purple-blue gradient",
                    filename,
                    line_no,
                    line,
                )
            )
        if _EMOJI_RE.search(line):
            findings.append(
                _finding("SL3", "LOW", "emoji in UI text", filename, line_no, line)
            )
        if palette is not None:
            for colour in _off_palette_colours(line, palette):
                findings.append(
                    _finding(
                        "SL6",
                        "MEDIUM",
                        f"off-palette colour {colour} (not in supplied palette)",
                        filename,
                        line_no,
                        line,
                    )
                )
        lowered = line.lower()
        for phrase in banned_phrases:
            if phrase and phrase in lowered:
                findings.append(
                    _finding(
                        "BAN1",
                        "MEDIUM",
                        f"banned phrase from project ban list: '{phrase}'",
                        filename,
                        line_no,
                        line,
                    )
                )
    return findings


def _repetition_findings(texts: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Flag generic phrases repeated at or above the threshold."""
    counts: Counter[str] = Counter()
    for _filename, text in texts:
        lowered = text.lower()
        for phrase in _GENERIC_PHRASES:
            counts[phrase] += lowered.count(phrase)
    findings: list[dict[str, Any]] = []
    for phrase in _GENERIC_PHRASES:
        count = counts[phrase]
        if count < _REPETITION_THRESHOLD:
            continue
        first_file = ""
        first_line = 0
        for filename, text in texts:
            for line_no, line in enumerate(text.splitlines(), start=1):
                if phrase in line.lower():
                    first_file = filename
                    first_line = line_no
                    break
            if first_file:
                break
        findings.append(
            _finding(
                "SL7",
                "LOW",
                f"repeated generic copy ({count} uses): '{phrase}'",
                first_file,
                first_line,
                phrase,
            )
        )
    return findings


def scan_text(
    text: str,
    *,
    palette: Iterable[str] | None = None,
    palette_text: str | None = None,
    banned_phrases: Iterable[str] | None = None,
    filename: str = "",
) -> list[dict[str, Any]]:
    """Scan one text value. Never executes the scanned content."""
    resolved = _resolve_palette(palette, palette_text)
    banned = tuple(phrase.strip().lower() for phrase in (banned_phrases or []) if phrase.strip())
    findings = _per_line_findings(text, filename, resolved, banned)
    findings.extend(_repetition_findings([(filename, text)]))
    return findings


def _iter_scan_files(target: Path) -> list[Path]:
    """List files to scan: a single file, or design-output files in a tree."""
    if target.is_file():
        return [target]
    files: list[Path] = []
    for path in sorted(target.rglob("*")):
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in _SCAN_SUFFIXES:
            files.append(path)
        if len(files) >= MAX_FILES:
            break
    return files


def scan(
    target: str | Path,
    *,
    palette: Iterable[str] | None = None,
    palette_text: str | None = None,
    banned_phrases: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Scan a file or directory of design output. Never executes it.

    Returns a report with a weighted score, a band, and findings.
    The band is advisory only in this chunk: no CLI command and no
    blocking gate are wired up here.
    """
    root = Path(target).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"no such slop scan path: {root}")
    resolved = _resolve_palette(palette, palette_text)
    banned = tuple(phrase.strip().lower() for phrase in (banned_phrases or []) if phrase.strip())
    files = _iter_scan_files(root)
    findings: list[dict[str, Any]] = []
    texts: list[tuple[str, str]] = []
    scanned: list[dict[str, Any]] = []
    for path in files:
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                findings.append(
                    _finding(
                        "LIMIT",
                        "MEDIUM",
                        f"file exceeds {MAX_FILE_BYTES} bytes; content not fully scanned",
                        str(path),
                        0,
                        "",
                    )
                )
                continue
            raw = path.read_bytes()
        except OSError as exc:
            findings.append(
                _finding("LIMIT", "MEDIUM", f"unreadable: {exc}", str(path), 0, "")
            )
            continue
        rel = str(path.relative_to(root)) if path != root else path.name
        text = raw.decode("utf-8", errors="replace")
        scanned.append({"path": rel, "type": path.suffix or "file"})
        texts.append((rel, text))
        findings.extend(_per_line_findings(text, rel, resolved, banned))
    findings.extend(_repetition_findings(texts))
    score = 0
    for finding in findings:
        score += SEVERITY_WEIGHTS[finding["severity"]]
    band, recommendation = band_for(score)
    return {
        "schema": SCHEMA_VERSION,
        "target": str(root),
        "risk_assessment": {
            "score": int(score),
            "severity": band,
            "recommendation": recommendation,
        },
        "files": scanned,
        "findings": findings,
        "metadata": {
            "static_only": True,
            "palette_supplied": resolved is not None,
            "rules": ["SL1", "SL2", "SL3", "SL4", "SL5", "SL6", "SL7", "BAN1"],
        },
    }


def format_report(report: dict[str, Any]) -> str:
    """Render a short human-readable summary of a scan report."""
    risk = report["risk_assessment"]
    lines = [
        f"SLOP: {risk['severity']} (score {risk['score']}) — {risk['recommendation']}",
        f"target: {report['target']}",
    ]
    if report["findings"]:
        lines.append(f"findings: {len(report['findings'])}")
        for finding in report["findings"][:20]:
            location = (
                f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
            )
            lines.append(
                f"  [{finding['severity']}] {finding['category']} "
                f"{finding['description']} ({location})"
            )
    else:
        lines.append("findings: none")
    lines.append("gate: none wired in this chunk; findings are advisory only")
    return "\n".join(lines)
