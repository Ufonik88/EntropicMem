"""Generated-text properties for the PII span algebra and the redaction splice.

The write path trusts these invariants that hand-written examples only sample:
merged findings are sorted and disjoint, every raw match is contained in exactly
one merged span, a merged finding's representative (type, confidence) comes
from a member and secret classes win, a finding's ``match`` is exactly its own
slice of the text, and redaction -- including ``check_pii``'s report and
redact modes -- rewrites exactly the selected spans over every configuration.

Each property is checked over seeded generated text built from PII-shaped
fragments (so overlaps, nesting and touching spans actually occur), under the
generic pattern set and the ``za`` locale pack. The seed is fixed: a failure is
reproducible, and the generator never depends on time.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "plugins" / "entropicmem" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from pii import (  # noqa: E402
    AUTO_REDACT_MIN_CONFIDENCE,
    MATCH_PLACEHOLDER,
    SECRET_TYPES,
    PIIFinding,
    _merge_findings,
    _merge_spans,
    _raw_findings,
    check_pii,
    redact_pii,
    scan_pii,
)

# Fragments that collide on purpose: an email inside a password value, a phone
# number sharing digits with an id number, an api key glued to prose. The
# compact ZA number has no generic pattern -- it only exists in the locale pack.
_FRAGMENTS = [
    "john@example.com",
    "user.name+tag@example.co.za",
    "192.168.1.100",
    "password=hunter2",
    "pwd: s3cret",
    "sk-" + "A" * 12 + "B" * 12,
    "082 000 0000",
    "0820000000",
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

_LOCALES = ((), ("za",))

#: (types, min_confidence) pairs the selection splice must honour, including
#: thresholds equal to a pattern confidence so an off-by-one boundary shows.
_SELECTION_CASES = (
    (None, 0.0),
    (SECRET_TYPES, AUTO_REDACT_MIN_CONFIDENCE),
    (frozenset({"email"}), 0.0),
    (frozenset({"password"}), 0.0),
    (frozenset({"phone"}), 0.0),
    (frozenset({"email", "phone", "id_number"}), 0.0),
    (None, 0.85),
    (None, 0.9),
    (None, 0.95),
)


def _random_text(rng: random.Random) -> str:
    return "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(0, 12)))


def _expected_splice(text: str, spans, replacement: str) -> str:
    for start, end in reversed(spans):
        text = text[:start] + replacement + text[end:]
    return text


def _members_of(finding, raw):
    return [r for r in raw if finding.start <= r.start and r.end <= finding.end]


def _assert_representative(finding, members, text: str) -> None:
    assert members, f"merged span {finding.start}:{finding.end} has no raw member"
    assert finding.start == min(m.start for m in members)
    assert finding.end == max(m.end for m in members)
    best_key = max((m.pii_type in SECRET_TYPES, m.confidence) for m in members)
    assert (finding.pii_type in SECRET_TYPES, finding.confidence) == best_key, (
        f"representative {(finding.pii_type, finding.confidence)} does not win over {members}"
    )
    assert (finding.pii_type, finding.confidence) in {
        (m.pii_type, m.confidence) for m in members
    }, "representative must be one of its raw members"
    assert text[finding.start:finding.end] == finding.match


def _assert_span_algebra(text: str, locales) -> None:
    raw = _raw_findings(text, locales)
    merged = scan_pii(text, locales)
    spans = [(f.start, f.end) for f in merged]

    assert spans == sorted(spans), f"findings are not sorted: {spans}"
    for start, end in spans:
        assert 0 <= start < end <= len(text), (
            f"span out of bounds: {(start, end)} in {len(text)}"
        )
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert end <= start, f"overlapping findings survived: {spans}"

    for f in merged:
        _assert_representative(f, _members_of(f, raw), text)

    # The merge the scanner reports is the merge the redactor splices.
    assert spans == _merge_spans(raw), "scanner and redactor merged different spans"

    # Every raw match lies in exactly one merged span -- never zero (dropped),
    # never two (which the disjointness above would already forbid, but the
    # containment check is the property that matters).
    for f in raw:
        containing = [s for s in spans if s[0] <= f.start and f.end <= s[1]]
        assert len(containing) == 1, f"raw span {(f.start, f.end)} in {containing}"

    for replacement in ("[REDACTED]", "\x00"):
        assert redact_pii(text, replacement=replacement, locales=locales) == _expected_splice(
            text, spans, replacement
        ), "redaction must splice exactly the merged spans"


def _assert_findings_match_scan(result, scanned, text: str) -> None:
    findings = result["findings"]
    assert result["has_pii"] is bool(scanned)
    assert [(f["type"], f["start"], f["end"], f["confidence"]) for f in findings] == [
        (f.pii_type, f.start, f.end, f.confidence) for f in scanned
    ]
    for f in findings:
        assert f["match"] == MATCH_PLACEHOLDER
        assert text[f["start"]:f["end"]] not in f.values()


def test_generated_text_never_breaks_the_span_algebra():
    rng = random.Random(20261211)
    for _ in range(300):
        text = _random_text(rng)
        for locales in _LOCALES:
            _assert_span_algebra(text, locales)


def test_type_filter_splices_only_the_selected_spans():
    rng = random.Random(99)
    for _ in range(100):
        text = _random_text(rng)
        for locales in _LOCALES:
            raw = _raw_findings(text, locales)
            for types, min_confidence in _SELECTION_CASES:
                selected = [
                    f for f in raw
                    if (types is None or f.pii_type in types)
                    and f.confidence >= min_confidence
                ]
                assert redact_pii(
                    text, types=types, min_confidence=min_confidence, locales=locales
                ) == _expected_splice(text, _merge_spans(selected), "[REDACTED]")


def test_check_pii_redact_splices_the_selected_spans_across_locales():
    rng = random.Random(20261211)
    configs = (
        (None, 0.0),
        (SECRET_TYPES, AUTO_REDACT_MIN_CONFIDENCE),
        (frozenset({"phone"}), 0.0),
        (frozenset({"email", "phone"}), 0.0),
        (None, 0.9),
    )
    for _ in range(100):
        text = _random_text(rng)
        for locales in _LOCALES:
            raw = _raw_findings(text, locales)
            scanned = scan_pii(text, locales)
            for redact_types, min_confidence in configs:
                result = check_pii(
                    text, mode="redact", redact_types=redact_types,
                    min_confidence=min_confidence, locales=locales,
                )
                _assert_findings_match_scan(result, scanned, text)
                selected = [
                    f for f in raw
                    if (redact_types is None or f.pii_type in redact_types)
                    and f.confidence >= min_confidence
                ]
                expected = _expected_splice(
                    text, _merge_spans(selected), MATCH_PLACEHOLDER
                )
                assert result["text"] == expected, (
                    f"{locales=} {redact_types=} {min_confidence=} {text!r}"
                )


def test_check_pii_report_modes_agree_with_the_scan():
    rng = random.Random(77)
    for _ in range(100):
        text = _random_text(rng)
        for locales in _LOCALES:
            scanned = scan_pii(text, locales)
            for mode in ("warn", "block"):
                result = check_pii(text, mode=mode, locales=locales)
                _assert_findings_match_scan(result, scanned, text)
                assert result["text"] == text
                assert result["blocked"] is (mode == "block" and bool(scanned))


def _finding(start: int, end: int, pii_type: str = "email",
             confidence: float = 0.9):
    return PIIFinding(
        pii_type=pii_type,
        match="x" * (end - start),
        start=start,
        end=end,
        confidence=confidence,
    )


def _reference_merge(spans) -> list:
    """Independent union of strictly intersecting intervals; touching stay separate."""
    groups = [tuple(span) for span in spans]
    merged = []
    while groups:
        start, end = groups.pop()
        i = 0
        while i < len(groups):
            other_start, other_end = groups[i]
            if start < other_end and other_start < end:
                start, end = min(start, other_start), max(end, other_end)
                groups.pop(i)
                i = 0
            else:
                i += 1
        merged.append((start, end))
    return sorted(merged)


def test_generated_interval_lists_merge_like_an_independent_reference():
    rng = random.Random(20261214)
    types = ("email", "password", "api_key", "ip_address")
    confidences = (0.5, 0.6, 0.85, 0.9, 0.95)
    text = "x" * 40
    for _ in range(300):
        findings = []
        for _ in range(rng.randint(0, 8)):
            start = rng.randint(0, 30)
            end = start + rng.randint(1, 8)
            findings.append(_finding(
                start, end, rng.choice(types), rng.choice(confidences)
            ))
        expected = _reference_merge((f.start, f.end) for f in findings)
        assert _merge_spans(findings) == expected
        merged = _merge_findings(findings, text)
        assert [(f.start, f.end) for f in merged] == expected
        for f in merged:
            _assert_representative(f, _members_of(f, findings), text)


def test_touching_spans_stay_separate_while_intersecting_spans_merge():
    assert _merge_spans([_finding(0, 2), _finding(2, 4)]) == [(0, 2), (2, 4)]
    assert _merge_spans([_finding(2, 4), _finding(0, 2)]) == [(0, 2), (2, 4)]
    assert _merge_spans(
        [_finding(0, 4), _finding(4, 6), _finding(6, 8)]
    ) == [(0, 4), (4, 6), (6, 8)]
    assert _merge_spans([_finding(0, 3), _finding(2, 4)]) == [(0, 4)]
    assert _merge_spans([_finding(0, 10), _finding(2, 4)]) == [(0, 10)]
    assert _merge_spans([_finding(2, 4), _finding(0, 10)]) == [(0, 10)]
    assert _merge_spans([_finding(0, 4), _finding(0, 4)]) == [(0, 4)]
    # A chain that overlaps across a touching pair is one interval.
    assert _merge_spans([_finding(4, 6), _finding(0, 4), _finding(2, 8)]) == [(0, 8)]


def test_check_findings_never_carry_raw_match_text():
    rng = random.Random(7)
    for _ in range(100):
        text = _random_text(rng)
        for locales in _LOCALES:
            raw = _raw_findings(text, locales)
            result = check_pii(text, locales=locales)
            dumped = json.dumps(result["findings"])
            for match in raw:
                if match.match:
                    assert match.match not in dumped, (
                        f"raw match leaked for type {match.pii_type}"
                    )
            for f in result["findings"]:
                assert f["match"] == MATCH_PLACEHOLDER
                assert set(f) == {"type", "start", "end", "confidence", "match"}
                assert text[f["start"]:f["end"]] not in f.values()
