"""PII and secret redaction with reversible tokenisation.

Before any prompt leaves the process, personal data and secrets are replaced by placeholders such as
`[[EMAIL_1]]`; the mapping stays in an in-memory `Vault` that never leaves the process (it is not written
to the cache, the audit log or any artefact). Model output is restored by swapping placeholders back.

Design choices (see docs/compliance.md, "Redaction"):

* **Lightweight and offline.** Deterministic regular expressions with checksum validation (Luhn for
  cards and national IDs, ISO 13616 mod-97 for IBANs) cover the structured identifiers that matter in the
  GCC. Microsoft Presidio is the reference open-source engine, but its NER side is English-first and
  would pull spaCy models into the image; it can be plugged in through `extra_detectors` (see
  `presidio_detector`) without changing anything else.
* **Person names "where feasible".** Free-text names are only caught with context: an honorific
  (Mr, Dr, Eng., Sheikh, H.E., السيد...), a labelled field ("Name: ..."), or an explicit list of known
  names supplied by the tenant (e.g. the client's stakeholder list). Recall on bare names is limited; this
  is stated in the compliance report.
* **Byte-identical when clean.** If nothing is detected, `redact` returns the input string unchanged,
  so the record/replay cache keys of existing prompts are unaffected.
* **Deterministic placeholders.** Numbering follows first appearance in the text, so the same prompt
  always redacts to the same bytes (stable cache keys across runs) and the same value keeps the same
  placeholder within a call.
* **Secrets are never restored.** API keys, tokens and private keys stay as placeholders in output.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

# ------------------------------------------------------------------------- checksums


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def iban_ok(raw: str) -> bool:
    s = re.sub(r"\s+", "", raw).upper()
    if len(s) < 15 or len(s) > 34:
        return False
    expected = IBAN_LENGTHS.get(s[:2])
    if expected and len(s) != expected:
        return False
    rearranged = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in rearranged)
    return int(num) % 97 == 1


# ISO 13616 registry lengths for the GCC and a few common counterparties.
IBAN_LENGTHS = {
    "SA": 24,
    "AE": 23,
    "QA": 29,
    "BH": 22,
    "KW": 30,
    "OM": 23,
    "JO": 30,
    "EG": 29,
    "GB": 22,
    "DE": 22,
    "FR": 27,
}

# ------------------------------------------------------------------------- detectors


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str


Detector = Callable[[str], list[Span]]

_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}(?![\w-])")

# GCC phone numbers. International form needs +CC / 00CC; local form is the KSA/UAE mobile 05x pattern.
_SEP = r"[\s.-]?"
_PHONE_INTL = re.compile(
    r"(?<![\w+])(?:\+|00)(?:966|971|974|973|968|965)" + _SEP + r"\(?\d{1,2}\)?(?:" + _SEP + r"\d){6,8}(?!\d)"
)
_PHONE_LOCAL = re.compile(r"(?<![\w+])05\d" + _SEP + r"\d{3}" + _SEP + r"\d{4}(?!\d)")

# Saudi national ID (1...) / Iqama (2...): 10 digits, Luhn-valid.
_SA_ID = re.compile(r"(?<![\d.,])[12]\d{9}(?![\d.,]\d)")
# Emirates ID: 784-YYYY-NNNNNNN-C, 15 digits, Luhn-valid; dashes optional.
_AE_ID = re.compile(r"(?<!\d)784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d(?!\d)")
# IBAN: country code + 2 check digits + 11-30 alphanumerics, optionally grouped by 4.
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?(?![A-Za-z0-9])")
# Payment cards: 13-19 digits starting 2-6, optional space/dash groups, Luhn-valid.
_CARD = re.compile(r"(?<![\d.])[2-6]\d{3}(?:[\s-]?\d{2,4}){2,4}(?![\d.]\d)")

_SECRETS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWT
]

_HONORIFIC = r"(?:Mr|Mrs|Ms|Miss|Dr|Prof|Eng|Engr|Sheikh|Sheikha|Shaikh|Sayed|Sayyid|H\.E\.|HE|HH|H\.H\.)\.?"
_NAME_WORD = r"(?:(?:[Aa]l|[Ee]l)-)?[A-Z][a-z'’]+(?:-[A-Z][a-z'’]+)?"
_NAME_PARTICLE = r"(?:bin|bint|ibn|Abu|Al|al|El|el|Abdul|Abd)"
_PERSON_HON = re.compile(rf"(?<![A-Za-z]){_HONORIFIC}\s+{_NAME_WORD}(?:\s+(?:{_NAME_PARTICLE}\s+)?{_NAME_WORD}){{0,3}}")
_PERSON_FIELD = re.compile(
    rf"(?i:\b(?:name|contact|attn|attention|prepared by|signed by|contact person))\s*:\s*"
    rf"(?P<n>{_NAME_WORD}(?:\s+(?:{_NAME_PARTICLE}\s+)?{_NAME_WORD}){{1,3}})"
)
# Arabic honorific followed by one to four Arabic words.
_PERSON_AR = re.compile(
    r"(?:السيد|السيدة|الدكتور|الدكتورة|المهندس|المهندسة|الشيخ|الشيخة|الأستاذ|الأستاذة)\s+[\u0621-\u064A]+(?:\s+[\u0621-\u064A]+){0,3}"
)


def _regex(pattern: re.Pattern[str], kind: str, valid: Callable[[str], bool] | None = None, group: str | int = 0):
    def detect(text: str) -> list[Span]:
        out = []
        for m in pattern.finditer(text):
            s, e = m.span(group)
            if valid is None or valid(text[s:e]):
                out.append(Span(s, e, kind))
        return out

    return detect


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _phone_ok(s: str) -> bool:
    n = len(_digits(s))
    return 10 <= n <= 14


def _card_ok(s: str) -> bool:
    d = _digits(s)
    return 13 <= len(d) <= 19 and luhn_ok(d)


BUILTIN_DETECTORS: dict[str, Detector] = {
    "SECRET": lambda t: [sp for p in _SECRETS for sp in _regex(p, "SECRET")(t)],
    "EMAIL": _regex(_EMAIL, "EMAIL"),
    "IBAN": _regex(_IBAN, "IBAN", iban_ok),
    "AE_EMIRATES_ID": _regex(_AE_ID, "AE_EMIRATES_ID", lambda s: luhn_ok(_digits(s))),
    "CARD": _regex(_CARD, "CARD", _card_ok),
    "SA_NATIONAL_ID": _regex(_SA_ID, "SA_NATIONAL_ID", luhn_ok),
    "PHONE": lambda t: _regex(_PHONE_INTL, "PHONE", _phone_ok)(t) + _regex(_PHONE_LOCAL, "PHONE")(t),
    "PERSON": lambda t: (
        _regex(_PERSON_HON, "PERSON")(t)
        + _regex(_PERSON_FIELD, "PERSON", group="n")(t)
        + _regex(_PERSON_AR, "PERSON")(t)
    ),
}

NON_RESTORABLE = frozenset({"SECRET"})


def names_detector(names: Iterable[str]) -> Detector:
    """Exact-match detector for a tenant-supplied list of person names (case-insensitive, word-bounded)."""
    cleaned = sorted({n.strip() for n in names if n and n.strip()}, key=len, reverse=True)
    if not cleaned:
        return lambda _t: []
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in cleaned) + r")(?!\w)", re.I)
    return _regex(pattern, "PERSON")


def presidio_detector(language: str = "en", score_threshold: float = 0.6) -> Detector:  # pragma: no cover
    """Optional: Microsoft Presidio NER (needs `presidio-analyzer` and a spaCy model installed)."""
    from presidio_analyzer import AnalyzerEngine  # type: ignore[import-not-found]

    engine = AnalyzerEngine()
    kinds = {"PERSON": "PERSON", "EMAIL_ADDRESS": "EMAIL", "PHONE_NUMBER": "PHONE", "IBAN_CODE": "IBAN"}

    def detect(text: str) -> list[Span]:
        res = engine.analyze(text=text, language=language, entities=list(kinds), score_threshold=score_threshold)
        return [Span(r.start, r.end, kinds[r.entity_type]) for r in res]

    return detect


# ------------------------------------------------------------------------- vault


@dataclass
class Vault:
    """Placeholder <-> value mapping for one model call. Lives in memory only."""

    _by_value: dict[tuple[str, str], str] = field(default_factory=dict)
    _by_token: dict[str, tuple[str, str]] = field(default_factory=dict)
    _counters: Counter = field(default_factory=Counter)

    def token_for(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._by_value:
            self._counters[kind] += 1
            tok = f"[[{kind}_{self._counters[kind]}]]"
            self._by_value[key] = tok
            self._by_token[tok] = key
        return self._by_value[key]

    def __len__(self) -> int:
        return len(self._by_token)

    def counts(self) -> dict[str, int]:
        """Distinct values tokenised, per kind."""
        return dict(self._counters)

    def restore(self, text: str, json_safe: bool = False) -> str:
        """Swap placeholders back for their values. `json_safe` escapes values for insertion into JSON text."""
        if not self._by_token or "[[" not in text:
            return text

        def sub(m: re.Match[str]) -> str:
            tok = m.group(0)
            if tok not in self._by_token:
                return tok
            kind, value = self._by_token[tok]
            if kind in NON_RESTORABLE:
                return tok
            return json.dumps(value)[1:-1] if json_safe else value

        return _TOKEN.sub(sub, text)


_TOKEN = re.compile(r"\[\[[A-Z_]+_\d+\]\]")


@dataclass
class Redactor:
    """Runs the detectors and tokenises what they find."""

    enabled: bool = True
    kinds: frozenset[str] = frozenset(BUILTIN_DETECTORS)
    names: tuple[str, ...] = ()
    extra_detectors: tuple[Detector, ...] = ()

    def detect(self, text: str) -> list[Span]:
        spans: list[Span] = []
        for kind, det in BUILTIN_DETECTORS.items():  # priority order: earlier kinds win on overlap
            if kind in self.kinds:
                spans.extend(det(text))
        if self.names:
            spans.extend(names_detector(self.names)(text))
        for det in self.extra_detectors:
            spans.extend(det(text))
        # resolve overlaps: keep the earliest-starting, then the longest; priority order breaks ties
        order = {k: i for i, k in enumerate(BUILTIN_DETECTORS)}
        spans.sort(key=lambda s: (s.start, -(s.end - s.start), order.get(s.kind, 99)))
        kept: list[Span] = []
        for sp in spans:
            if kept and sp.start < kept[-1].end:
                continue
            kept.append(sp)
        return kept

    def redact(self, text: str, vault: Vault) -> tuple[str, dict[str, int]]:
        """Return (redacted text, occurrences per kind). Clean text is returned unchanged (same object)."""
        if not self.enabled or not text:
            return text, {}
        # values already in the vault (e.g. echoed back in a repair turn) map to their existing tokens
        spans = self.detect(text)
        if not spans:
            return text, {}
        out, pos, counts = [], 0, Counter()
        for sp in spans:
            out.append(text[pos : sp.start])
            out.append(vault.token_for(sp.kind, text[sp.start : sp.end]))
            counts[sp.kind] += 1
            pos = sp.end
        out.append(text[pos:])
        return "".join(out), dict(counts)

    def scan(self, text: str) -> dict[str, int]:
        """Count PII without changing anything (used when redaction is disabled, to classify the payload)."""
        return dict(Counter(sp.kind for sp in self.detect(text)))
