"""Vote counting rules.

Pure functions with no database access, so every rule is easy to test.
"""

from dataclasses import dataclass
from fractions import Fraction

# What a threshold is counted out of. The officer must pick one for every rule.
VOTES_CAST = "votes_cast"
MEMBERS_PRESENT = "members_present"
ALL_ELIGIBLE = "all_eligible"

DENOMINATOR_CHOICES = [
    (VOTES_CAST, "Votes cast (yes plus no, abstentions left out)"),
    (MEMBERS_PRESENT, "Eligible members present"),
    (ALL_ELIGIBLE, "All members in good standing"),
]

# How the yes share is compared with the threshold fraction.
MORE_THAN = "more_than"
AT_LEAST = "at_least"

COMPARISON_CHOICES = [
    (MORE_THAN, "More than"),
    (AT_LEAST, "At least"),
]

# Common thresholds, as (numerator, denominator, comparison).
THRESHOLD_PRESETS = {
    "majority": (1, 2, MORE_THAN),
    "two_thirds": (2, 3, AT_LEAST),
    "three_fourths": (3, 4, AT_LEAST),
    "unanimous": (1, 1, AT_LEAST),
}

PRESET_LABELS = {
    "majority": "Majority (more than half)",
    "two_thirds": "Two-thirds (at least 2/3)",
    "three_fourths": "Three-fourths (at least 3/4)",
    "unanimous": "Unanimous",
}

# Quorum kinds.
QUORUM_NONE = "none"
QUORUM_FRACTION = "fraction"
QUORUM_COUNT = "count"

QUORUM_CHOICES = [
    (QUORUM_NONE, "No quorum rule"),
    (QUORUM_FRACTION, "A share of members in good standing"),
    (QUORUM_COUNT, "A fixed number of members"),
]


@dataclass(frozen=True)
class Threshold:
    numerator: int
    denominator: int
    comparison: str = AT_LEAST

    def __post_init__(self):
        if self.denominator <= 0 or self.numerator < 0:
            raise ValueError("Threshold needs a positive denominator and a non-negative numerator.")
        if self.numerator > self.denominator:
            raise ValueError("Threshold cannot be above 1.")
        if self.comparison not in (MORE_THAN, AT_LEAST):
            raise ValueError(f"Unknown comparison: {self.comparison}")

    @property
    def fraction(self) -> Fraction:
        return Fraction(self.numerator, self.denominator)

    def is_met(self, part: int, whole: int) -> bool:
        """Return True when part out of whole clears the threshold. A zero whole never passes."""
        if whole <= 0:
            return False
        share = Fraction(part, whole)
        if self.comparison == MORE_THAN:
            return share > self.fraction
        return share >= self.fraction

    def minimum_needed(self, whole: int) -> int:
        """Smallest number of yes votes that passes, out of the given whole."""
        if whole <= 0:
            return 0
        for needed in range(whole + 1):
            if self.is_met(needed, whole):
                return needed
        return whole + 1


@dataclass(frozen=True)
class Quorum:
    kind: str = QUORUM_NONE
    numerator: int = 0
    denominator: int = 1
    comparison: str = AT_LEAST
    count: int = 0

    def is_met(self, present: int, eligible: int) -> bool:
        if self.kind == QUORUM_NONE:
            return True
        if self.kind == QUORUM_COUNT:
            return present >= self.count
        if self.kind == QUORUM_FRACTION:
            return Threshold(self.numerator, self.denominator, self.comparison).is_met(present, eligible)
        raise ValueError(f"Unknown quorum kind: {self.kind}")


@dataclass(frozen=True)
class Tally:
    yes: int
    no: int
    abstain: int
    present: int
    eligible: int

    def __post_init__(self):
        for name in ("yes", "no", "abstain", "present", "eligible"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} cannot be negative.")
        if self.yes + self.no + self.abstain > self.present:
            raise ValueError("More ballots than members present.")
        if self.present > self.eligible:
            raise ValueError("More members present than members in good standing.")


@dataclass(frozen=True)
class Result:
    passed: bool
    quorum_met: bool
    denominator_label: str
    denominator_value: int
    yes_needed: int
    reason: str


def denominator_value(tally: Tally, denominator: str) -> int:
    if denominator == VOTES_CAST:
        return tally.yes + tally.no
    if denominator == MEMBERS_PRESENT:
        return tally.present
    if denominator == ALL_ELIGIBLE:
        return tally.eligible
    raise ValueError(f"Unknown denominator: {denominator}")


def decide(tally: Tally, threshold: Threshold, quorum: Quorum, denominator: str) -> Result:
    """Apply quorum, then the threshold against the chosen denominator."""
    labels = dict(DENOMINATOR_CHOICES)
    if denominator not in labels:
        raise ValueError(f"Unknown denominator: {denominator}")
    whole = denominator_value(tally, denominator)
    needed = threshold.minimum_needed(whole)

    if not quorum.is_met(tally.present, tally.eligible):
        return Result(False, False, labels[denominator], whole, needed, "Quorum not met.")
    if whole == 0:
        return Result(False, True, labels[denominator], whole, needed, "No votes to count.")
    if threshold.is_met(tally.yes, whole):
        return Result(True, True, labels[denominator], whole, needed, f"{tally.yes} yes out of {whole} meets the threshold.")
    return Result(False, True, labels[denominator], whole, needed, f"{tally.yes} yes out of {whole} is short of the {needed} needed.")
