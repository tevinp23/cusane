"""Compare extracted rules with rules a person pulled out of the same bylaws by hand.

The expected rules come from a CSV with these columns, as in the Phase 0 sheet:
Decision, Who votes, Threshold, Counted out of, Other conditions, Section.
"""

import csv
import io
import re
from dataclasses import dataclass, field

from .extraction import ProposedRule

_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _roman_to_int(text: str) -> int | None:
    text = text.lower()
    if not text or any(ch not in _ROMAN for ch in text):
        return None
    total = 0
    for a, b in zip(text, text[1:] + " "):
        value = _ROMAN[a]
        total += -value if b in _ROMAN and _ROMAN[b] > value else value
    return total


def section_keys(text: str) -> set[str]:
    """Return comparable keys for a section label, e.g. '1-4.3' or 'art7.sec3'.

    A bare article or law number is a weak key and starts with '~'.
    """
    keys = set()
    for a, b, c in re.findall(r"(\d+)-(\d+)\.(\d+)", text):
        keys.add(f"{int(a)}-{int(b)}.{int(c)}")
    for word in ("art", "law"):
        pattern = r"\b" + word + r"(?:icle)?\.?\s+([ivxlc]+|\d+)\b(?:[,.]?\s*sec(?:tion)?\.?\s*(\d+))?"
        for number, sec in re.findall(pattern, text, flags=re.IGNORECASE):
            n = int(number) if number.isdigit() else _roman_to_int(number)
            if n is None:
                continue
            keys.add(f"{word}{n}.sec{int(sec)}" if sec else f"~{word}{n}")
    return keys


def expected_threshold(text: str) -> str | None:
    """Map a hand-written threshold to the extraction enum. None when no comparison applies."""
    t = text.strip().lower()
    if " or " in t or t in ("", "n/a"):
        return None
    if t in ("3/4", "three-fourths", "three fourths", "75%"):
        return "three_fourths"
    if t in ("2/3", "two-thirds", "two thirds"):
        return "two_thirds"
    if "unanim" in t:
        return "unanimous"
    if "majority" in t:
        return "majority"
    if "not stated" in t:
        return "not_stated"
    return "other"


def expected_denominator(text: str) -> str | None:
    t = text.strip().lower()
    if t in ("", "n/a"):
        return None
    if "not stated" in t:
        return "not_stated"
    if "voting" in t or "votes cast" in t:
        return "votes_cast"
    if "present" in t:
        return "members_present"
    if t.startswith("all") or "good standing" in t or "members" in t:
        return "all_eligible"
    return None


@dataclass
class ExpectedRule:
    decision: str
    who_votes: str
    threshold: str | None
    counted_out_of: str | None
    section: str
    keys: set[str] = field(default_factory=set)


def load_expected(csv_text: str) -> list[ExpectedRule]:
    """Read the hand-extracted rules. Rows without a comparable threshold are skipped."""
    rows = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        decision = row.get("decision", "")
        threshold = row.get("threshold", "")
        if not decision or threshold.lower() in ("", "n/a"):
            continue
        section = row.get("section", "")
        rows.append(
            ExpectedRule(
                decision=decision,
                who_votes=row.get("who votes", ""),
                threshold=expected_threshold(threshold),
                counted_out_of=expected_denominator(row.get("counted out of", "")),
                section=section,
                keys=section_keys(section),
            )
        )
    return rows


def _words(text: str) -> set[str]:
    stop = {"a", "an", "the", "of", "to", "and", "or", "for", "by", "on", "in"}
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in stop}


def _score(expected: ExpectedRule, proposed: ProposedRule) -> float:
    score = 0.0
    shared = expected.keys & section_keys(proposed.section)
    if any(not k.startswith("~") for k in shared):
        score += 2.0
    elif shared:
        score += 0.5
    a, b = _words(expected.decision), _words(proposed.decision)
    if a and b:
        score += len(a & b) / len(a | b)
    if expected.threshold and expected.threshold == proposed.threshold:
        score += 0.5
    return score


@dataclass
class Match:
    expected: ExpectedRule
    proposed: ProposedRule | None

    @property
    def threshold_ok(self) -> bool | None:
        if self.proposed is None or self.expected.threshold is None:
            return None
        return self.expected.threshold == self.proposed.threshold

    @property
    def denominator_ok(self) -> bool | None:
        if self.proposed is None or self.expected.counted_out_of is None:
            return None
        return self.expected.counted_out_of == self.proposed.counted_out_of


@dataclass
class Report:
    matches: list[Match]
    extra: list[ProposedRule]

    def _count(self, attr: str) -> tuple[int, int]:
        values = [getattr(m, attr) for m in self.matches]
        checked = [v for v in values if v is not None]
        return sum(checked), len(checked)

    def summary(self) -> dict:
        found = sum(1 for m in self.matches if m.proposed is not None)
        quotes = [m.proposed.quote_found for m in self.matches if m.proposed is not None]
        threshold_ok, threshold_n = self._count("threshold_ok")
        denominator_ok, denominator_n = self._count("denominator_ok")
        return {
            "expected": len(self.matches),
            "found": found,
            "threshold_ok": threshold_ok,
            "threshold_checked": threshold_n,
            "denominator_ok": denominator_ok,
            "denominator_checked": denominator_n,
            "quotes_found": sum(quotes),
            "extra": len(self.extra),
        }

    def lines(self) -> list[str]:
        s = self.summary()
        out = [
            f"Found {s['found']} of {s['expected']} hand-extracted rules.",
            f"Threshold right: {s['threshold_ok']} of {s['threshold_checked']}.",
            f"Counted out of right: {s['denominator_ok']} of {s['denominator_checked']}.",
            f"Quotes found in the PDF text: {s['quotes_found']} of {s['found']}.",
            f"Extracted rules with no hand-extracted match: {s['extra']}.",
            "",
        ]
        for m in self.matches:
            if m.proposed is None:
                out.append(f"MISSING  {m.expected.decision} ({m.expected.section})")
                continue
            problems = []
            if m.threshold_ok is False:
                problems.append(f"threshold {m.proposed.threshold}, expected {m.expected.threshold}")
            if m.denominator_ok is False:
                problems.append(f"counted out of {m.proposed.counted_out_of}, expected {m.expected.counted_out_of}")
            if not m.proposed.quote_found:
                problems.append("quote not in PDF text")
            status = "OK      " if not problems else "CHECK   "
            out.append(f"{status}{m.expected.decision} -> {m.proposed.decision}" + (f": {'; '.join(problems)}" if problems else ""))
        for p in self.extra:
            out.append(f"EXTRA   {p.decision} ({p.section})")
        return out


def compare(expected: list[ExpectedRule], proposed: list[ProposedRule], min_score: float = 1.0) -> Report:
    """Pair each expected rule with the best-scoring extracted rule, greedily by score."""
    pairs = sorted(
        ((_score(e, p), i, j) for i, e in enumerate(expected) for j, p in enumerate(proposed)),
        reverse=True,
    )
    used_e, used_p, chosen = set(), set(), {}
    for score, i, j in pairs:
        if score < min_score:
            break
        if i in used_e or j in used_p:
            continue
        used_e.add(i)
        used_p.add(j)
        chosen[i] = proposed[j]
    matches = [Match(e, chosen.get(i)) for i, e in enumerate(expected)]
    extra = [p for j, p in enumerate(proposed) if j not in used_p]
    return Report(matches, extra)
