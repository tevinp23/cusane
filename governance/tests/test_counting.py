"""Counting logic: thresholds, quorum and denominators."""

from django.test import SimpleTestCase

from governance import counting as c

MAJ = c.Threshold(1, 2, c.MORE_THAN)
TWO_THIRDS = c.Threshold(2, 3, c.AT_LEAST)
THREE_FOURTHS = c.Threshold(3, 4, c.AT_LEAST)
NO_QUORUM = c.Quorum()


class ThresholdTests(SimpleTestCase):
    def test_majority_needs_more_than_half(self):
        self.assertFalse(MAJ.is_met(5, 10))
        self.assertTrue(MAJ.is_met(6, 10))
        self.assertTrue(MAJ.is_met(5, 9))

    def test_two_thirds_at_least(self):
        self.assertTrue(TWO_THIRDS.is_met(2, 3))
        self.assertFalse(TWO_THIRDS.is_met(19, 29))  # 0.655
        self.assertTrue(TWO_THIRDS.is_met(20, 30))

    def test_exact_fractions_no_float_error(self):
        self.assertTrue(TWO_THIRDS.is_met(200, 300))
        self.assertFalse(c.Threshold(2, 3, c.MORE_THAN).is_met(200, 300))

    def test_zero_whole_never_passes(self):
        self.assertFalse(MAJ.is_met(0, 0))
        self.assertFalse(c.Threshold(0, 1, c.AT_LEAST).is_met(0, 0))

    def test_minimum_needed(self):
        self.assertEqual(MAJ.minimum_needed(10), 6)
        self.assertEqual(MAJ.minimum_needed(9), 5)
        self.assertEqual(TWO_THIRDS.minimum_needed(28), 19)
        self.assertEqual(THREE_FOURTHS.minimum_needed(28), 21)
        self.assertEqual(c.Threshold(1, 1).minimum_needed(7), 7)

    def test_invalid_thresholds_rejected(self):
        with self.assertRaises(ValueError):
            c.Threshold(1, 0)
        with self.assertRaises(ValueError):
            c.Threshold(3, 2)
        with self.assertRaises(ValueError):
            c.Threshold(1, 2, "roughly")


class QuorumTests(SimpleTestCase):
    def test_none_always_met(self):
        self.assertTrue(NO_QUORUM.is_met(0, 50))

    def test_fraction_majority_of_members(self):
        q = c.Quorum(kind=c.QUORUM_FRACTION, numerator=1, denominator=2, comparison=c.MORE_THAN)
        self.assertFalse(q.is_met(14, 28))
        self.assertTrue(q.is_met(15, 28))

    def test_fraction_two_thirds_present(self):
        q = c.Quorum(kind=c.QUORUM_FRACTION, numerator=2, denominator=3, comparison=c.AT_LEAST)
        self.assertTrue(q.is_met(8, 12))
        self.assertFalse(q.is_met(7, 12))

    def test_fixed_count(self):
        q = c.Quorum(kind=c.QUORUM_COUNT, count=25)
        self.assertFalse(q.is_met(24, 300))
        self.assertTrue(q.is_met(25, 300))

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            c.Quorum(kind="vibes").is_met(1, 1)


class TallyTests(SimpleTestCase):
    def test_more_ballots_than_present_rejected(self):
        with self.assertRaises(ValueError):
            c.Tally(yes=5, no=5, abstain=1, present=10, eligible=20)

    def test_more_present_than_eligible_rejected(self):
        with self.assertRaises(ValueError):
            c.Tally(yes=1, no=0, abstain=0, present=21, eligible=20)

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            c.Tally(yes=-1, no=0, abstain=0, present=1, eligible=1)


class DecideTests(SimpleTestCase):
    """The same ballots can pass or fail depending on the denominator the officer picked."""

    # 20 in good standing, 15 present, 9 yes, 4 no, 2 abstain.
    T = c.Tally(yes=9, no=4, abstain=2, present=15, eligible=20)

    def test_two_thirds_of_votes_cast_passes(self):
        r = c.decide(self.T, TWO_THIRDS, NO_QUORUM, c.VOTES_CAST)
        self.assertTrue(r.passed)  # 9 of 13
        self.assertEqual(r.denominator_value, 13)
        self.assertEqual(r.yes_needed, 9)

    def test_two_thirds_of_present_fails(self):
        r = c.decide(self.T, TWO_THIRDS, NO_QUORUM, c.MEMBERS_PRESENT)
        self.assertFalse(r.passed)  # 9 of 15
        self.assertEqual(r.yes_needed, 10)

    def test_two_thirds_of_all_eligible_fails(self):
        r = c.decide(self.T, TWO_THIRDS, NO_QUORUM, c.ALL_ELIGIBLE)
        self.assertFalse(r.passed)  # 9 of 20
        self.assertEqual(r.yes_needed, 14)

    def test_abstentions_count_against_when_denominator_is_present(self):
        t = c.Tally(yes=6, no=4, abstain=1, present=11, eligible=11)
        self.assertTrue(c.decide(t, MAJ, NO_QUORUM, c.VOTES_CAST).passed)  # 6 of 10
        self.assertTrue(c.decide(t, MAJ, NO_QUORUM, c.MEMBERS_PRESENT).passed)  # 6 of 11
        t2 = c.Tally(yes=5, no=4, abstain=2, present=11, eligible=11)
        self.assertTrue(c.decide(t2, MAJ, NO_QUORUM, c.VOTES_CAST).passed)  # 5 of 9
        self.assertFalse(c.decide(t2, MAJ, NO_QUORUM, c.MEMBERS_PRESENT).passed)  # 5 of 11

    def test_quorum_failure_blocks_pass(self):
        q = c.Quorum(kind=c.QUORUM_FRACTION, numerator=1, denominator=2, comparison=c.MORE_THAN)
        t = c.Tally(yes=10, no=0, abstain=0, present=10, eligible=28)
        r = c.decide(t, MAJ, q, c.VOTES_CAST)
        self.assertFalse(r.passed)
        self.assertFalse(r.quorum_met)

    def test_tie_fails_majority(self):
        t = c.Tally(yes=5, no=5, abstain=0, present=10, eligible=10)
        self.assertFalse(c.decide(t, MAJ, NO_QUORUM, c.VOTES_CAST).passed)

    def test_no_votes_cast(self):
        t = c.Tally(yes=0, no=0, abstain=3, present=3, eligible=3)
        r = c.decide(t, MAJ, NO_QUORUM, c.VOTES_CAST)
        self.assertFalse(r.passed)
        self.assertEqual(r.reason, "No votes to count.")

    def test_unknown_denominator(self):
        with self.assertRaises(ValueError):
            c.decide(self.T, MAJ, NO_QUORUM, "not_stated")

    def test_expel_three_fourths_chapter_example(self):
        # 28 in good standing, all present: 21 yes is the minimum.
        t = c.Tally(yes=21, no=7, abstain=0, present=28, eligible=28)
        self.assertTrue(c.decide(t, THREE_FOURTHS, NO_QUORUM, c.ALL_ELIGIBLE).passed)
        t2 = c.Tally(yes=20, no=8, abstain=0, present=28, eligible=28)
        self.assertFalse(c.decide(t2, THREE_FOURTHS, NO_QUORUM, c.ALL_ELIGIBLE).passed)
