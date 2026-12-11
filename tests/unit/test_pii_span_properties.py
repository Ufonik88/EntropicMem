"""Generated-text properties for the PII span algebra and the redaction splice.

The write path trusts four invariants that hand-written examples only sample:
merged findings are sorted and disjoint, every raw match is contained in exactly
one merged span, a finding's ``match`` is exactly its own slice of the text, and
redaction rewrites exactly the selected spans -- nothing outside them moves.

Each property is checked over seeded generated text built from PII-shaped
fragments (so overlaps, nesting and touching spans actually occur). The seed is
fixed: a failure is reproducible, and the generator never depends on time.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from pii import (  # noqa: E402
    MATCH_PLACEHOLDER,
    PIIFinding,
    _merge_spans,
    _raw_findings,
    check_pii,
    redact_pii,
    scan_pii,
)

# Fragments that collide on purpose: an email inside a password value, a phone
# number sharing digits with an id number, an api key glued to prose.
_FRAGMENTS = [
    "john@example.com",
    "user.name+tag@example.co.za",
    "192.168.1.100",
    "password=hunter2",
    "pwd: s3cret",
    "sk-" + "A" * 12 + "B" * 12,
    "082 000 0000",
    "+27 82 000 0000",
    "1234567890123",
    "plain prose",
    " ",
    "\n",
    ".",
    "-",
    "@",
    ":",
    "🚀",
]


def _random_text(rng: random.Random) -> str:
    return "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(0, 12)))


def _expected_splice(text: str, spans, replacement: str) -> str:
    for start, end in reversed(spans):
        text = text[:start] + replacement + text[end:]
    return text


def _check_invariants(text: str) -> None:
    raw = _raw_findings(text)
    merged = scan_pii(text)
    spans = [(f.start, f.end) for f in merged]

    assert spans == sorted(spans), f"findings are not sorted: {spans}"
    for start, end in spans:
        assert 0 <= start < end <= len(text), f"span out of bounds: {(start, end)} in {len(text)}"
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert end <= start, f"overlapping findings survived: {spans}"

    for f in merged:
        assert text[f.start:f.end] == f.match, "match must be exactly its span"

    # The merge the scanner reports is the merge the redactor splices.
    assert spans == _merge_spans(raw), "scanner and redactor merged different spans"

    # Every raw match lies in exactly one merged span -- never zero (dropped),
    # never two (which the disjointness above would already forbid, but the
    # containment check is the property that matters).
    for f in raw:
        containing = [s for s in spans if s[0] <= f.start and f.end <= s[1]]
        assert len(containing) == 1, f"raw span {(f.start, f.end)} in {containing}"

    for replacement in ("[REDACTED]", "\x00"):
        assert redact_pii(text, replacement=replacement) == _expected_splice(
            text, spans, replacement
        ), "redaction must splice exactly the merged spans"


def test_generated_text_never_breaks_the_span_algebra():
    rng = random.Random(20261211)
    for _ in range(300):
        _check_invariants(_random_text(rng))


def test_type_filter_splices_only_the_selected_spans():
    rng = random.Random(99)
    for _ in range(100):
        text = _random_text(rng)
        for types in (frozenset({"email"}), frozenset({"password"})):
            selected = [f for f in _raw_findings(text) if f.pii_type in types]
            assert redact_pii(text, types=types) == _expected_splice(
                text, _merge_spans(selected), "[REDACTED]"
            )


def _finding(start: int, end: int, pii_type: str = "email", confidence: float = 0.9):
    return PIIFinding(
        pii_type=pii_type,
        match="x" * (end - start),
        start=start,
        end=end,
        confidence=confidence,
    )


def test_touching_spans_stay_separate_while_intersecting_spans_merge():
    assert _merge_spans([_finding(0, 2), _finding(2, 4)]) == [(0, 2), (2, 4)]
    assert _merge_spans([_finding(2, 4), _finding(0, 2)]) == [(0, 2), (2, 4)]
    assert _merge_spans([_finding(0, 3), _finding(2, 4)]) == [(0, 4)]
    assert _merge_spans([_finding(0, 10), _finding(2, 4)]) == [(0, 10)]
    assert _merge_spans([_finding(2, 4), _finding(0, 10)]) == [(0, 10)]
    # A chain of pairwise-touching spans is one interval.
    assert _merge_spans([_finding(4, 6), _finding(0, 4), _finding(2, 8)]) == [(0, 8)]


def test_check_findings_never_carry_raw_match_text():
    rng = random.Random(7)
    for _ in range(100):
        text = _random_text(rng)
        result = check_pii(text)
        for f in result["findings"]:
            assert f["match"] == MATCH_PLACEHOLDER
            assert set(f) == {"type", "start", "end", "confidence", "match"}
            assert text[f["start"]:f["end"]] not in f.values()
