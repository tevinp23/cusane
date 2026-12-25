"""Quorum rules, the rule confirm screen, roster edits, minutes and ballot order at close."""

from django.test import TestCase
from django.urls import reverse

from governance import counting, services
from governance.extraction import ProposedRule
from governance.models import Ballot, BylawsDocument, Member, Rule, Vote
from governance.tests.test_voting import make_org, make_rule


def proposal(**overrides):
    base = dict(
        kind="vote", decision="Amend the bylaws", who_votes="Chapter", threshold="two_thirds",
        threshold_as_written="two-thirds vote", counted_out_of="not_stated", counted_out_of_as_written="",
        conditions="Notice one week ahead", secret_ballot=False, section="§8-1.2",
        quoted_text="The Bylaws may be amended by a two-thirds vote of the chapter", quote_found=True,
    )
    base.update(overrides)
    return ProposedRule(**base)


def confirm_post(**overrides):
    data = {
        "decision": "Amend the bylaws", "who_votes": "Chapter", "section": "§8-1.2", "conditions": "",
        "threshold_preset": "two_thirds", "threshold_numerator": 1, "threshold_denominator": 2,
        "threshold_comparison": "more_than", "denominator": counting.VOTES_CAST, "quorum_kind": "none",
        "quorum_numerator": 1, "quorum_denominator": 2, "quorum_comparison": "more_than", "quorum_count": 0,
    }
    data.update(overrides)
    return data


class SaveProposalTests(TestCase):
    def setUp(self):
        self.officer, self.org, self.members = make_org(4)
        self.doc = BylawsDocument.objects.create(organization=self.org, title="Bylaws", pdf="bylaws/x.pdf")

    def test_quorum_proposal_saved_as_quorum_rule(self):
        rule = services.save_proposed_rules(self.doc, [proposal(kind="quorum", decision="Chapter quorum", threshold="majority")])[0]
        self.assertTrue(rule.is_quorum)
        self.assertEqual(rule.denominator, counting.ALL_ELIGIBLE)

    def test_conditions_and_secret_ballot_kept(self):
        rule = services.save_proposed_rules(self.doc, [proposal(secret_ballot=True)])[0]
        self.assertTrue(rule.secret_ballot_required)
        self.assertEqual(rule.conditions, "Notice one week ahead")

    def test_quorum_rule_cannot_be_voted_on(self):
        rule = services.save_proposed_rules(self.doc, [proposal(kind="quorum", decision="Chapter quorum")])[0]
        services.confirm_rule(rule, self.officer)
        vote = Vote.objects.create(organization=self.org, rule=rule, motion="Test")
        with self.assertRaises(services.VotingError):
            services.open_vote(vote, {m.pk for m in self.members}, self.officer)


class ConfirmScreenTests(TestCase):
    def setUp(self):
        self.officer, self.org, self.members = make_org(4)
        self.client.force_login(self.officer)
        self.rule = make_rule(self.org, denominator="", confirmed=False)

    def url(self, rule=None):
        return reverse("rule_confirm", args=[self.org.pk, (rule or self.rule).pk])

    def test_preset_sets_threshold_numbers(self):
        r = self.client.post(self.url(), confirm_post(threshold_preset="three_fourths"))
        self.assertEqual(r.status_code, 302)
        self.rule.refresh_from_db()
        self.assertEqual((self.rule.threshold_numerator, self.rule.threshold_denominator), (3, 4))
        self.assertEqual(self.rule.threshold_comparison, counting.AT_LEAST)
        self.assertTrue(self.rule.is_confirmed)

    def test_custom_threshold_uses_numbers(self):
        self.client.post(self.url(), confirm_post(threshold_preset="custom", threshold_numerator=3, threshold_denominator=5, threshold_comparison="at_least"))
        self.rule.refresh_from_db()
        self.assertEqual((self.rule.threshold_numerator, self.rule.threshold_denominator), (3, 5))

    def test_missing_denominator_blocks_confirm(self):
        r = self.client.post(self.url(), confirm_post(denominator=""))
        self.assertEqual(r.status_code, 200)
        self.rule.refresh_from_db()
        self.assertFalse(self.rule.is_confirmed)

    def test_quorum_rule_confirms_without_denominator_field(self):
        quorum = Rule.objects.create(organization=self.org, kind=Rule.QUORUM, decision="Chapter quorum", denominator=counting.ALL_ELIGIBLE)
        page = self.client.get(self.url(quorum))
        self.assertNotIn("Counted out of", page.content.decode())
        r = self.client.post(self.url(quorum), {"decision": "Chapter quorum", "who_votes": "Chapter", "section": "", "conditions": "",
                                                "threshold_preset": "majority", "threshold_numerator": 1, "threshold_denominator": 2,
                                                "threshold_comparison": "more_than"})
        self.assertEqual(r.status_code, 302)
        quorum.refresh_from_db()
        self.assertTrue(quorum.is_confirmed)

    def test_apply_quorum_rule(self):
        quorum = Rule.objects.create(organization=self.org, kind=Rule.QUORUM, decision="Chapter quorum", denominator=counting.ALL_ELIGIBLE,
                                     threshold_numerator=1, threshold_denominator=2, threshold_comparison=counting.MORE_THAN, status=Rule.CONFIRMED)
        self.assertContains(self.client.get(self.url()), "Chapter quorum")
        self.client.post(self.url(), {"apply_quorum": quorum.pk})
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.quorum_kind, counting.QUORUM_FRACTION)
        self.assertEqual((self.rule.quorum_numerator, self.rule.quorum_denominator), (1, 2))

    def test_vote_form_lists_only_confirmed_vote_rules(self):
        make_rule(self.org)  # Confirmed vote rule.
        Rule.objects.create(organization=self.org, kind=Rule.QUORUM, decision="Chapter quorum", status=Rule.CONFIRMED, denominator=counting.ALL_ELIGIBLE)
        page = self.client.get(reverse("vote_create", args=[self.org.pk])).content.decode()
        self.assertNotIn("Chapter quorum", page)


class RosterEditTests(TestCase):
    def test_add_one_member(self):
        officer, org, _ = make_org(1)
        self.client.force_login(officer)
        url = reverse("member_standing", args=[org.pk])
        self.client.post(url, {"add_member": "1", "name": "New Person", "email": "New@School.edu"})
        member = Member.objects.get(organization=org, email="new@school.edu")
        self.assertFalse(member.good_standing)


class CloseTests(TestCase):
    def setUp(self):
        self.officer, self.org, self.members = make_org(6)
        self.rule = make_rule(self.org, denominator=counting.VOTES_CAST, preset="two_thirds")
        self.rule.section = "§1-4.3"
        self.rule.save()
        self.vote = Vote.objects.create(organization=self.org, rule=self.rule, motion="Revoke the bid")
        services.open_vote(self.vote, {m.pk for m in self.members[:5]}, self.officer)
        for member, choice in zip(self.members[:5], ["yes", "yes", "yes", "no", "abstain"]):
            services.cast_ballot(self.vote, member, choice)

    def test_ballots_rewritten_with_same_counts(self):
        before = set(Ballot.objects.filter(vote=self.vote).values_list("pk", flat=True))
        services.close_vote(self.vote)
        after = Ballot.objects.filter(vote=self.vote)
        self.assertEqual(sorted(after.values_list("choice", flat=True)), ["abstain", "no", "yes", "yes", "yes"])
        self.assertFalse(before & set(after.values_list("pk", flat=True)))

    def test_minutes_hold_the_counts(self):
        services.close_vote(self.vote)
        self.vote.refresh_from_db()
        text = services.minutes_text(self.vote)
        self.assertIn("In favor: 3. Against: 1. Abstaining: 1.", text)
        self.assertIn("Members in good standing: 6. Present: 5. Ballots cast: 5.", text)
        self.assertIn("Two-thirds (at least 2/3), counted out of votes cast", text)
        self.assertIn("(§1-4.3)", text)
        self.assertIn("the motion passed", text)

    def test_result_page_shows_minutes(self):
        services.close_vote(self.vote)
        page = self.client.get(reverse("vote_result", args=[self.vote.pk])).content.decode()
        self.assertIn("For the minutes", page)
        self.assertIn("In favor: 3.", page)

    def test_minutes_empty_while_open(self):
        self.assertEqual(services.minutes_text(self.vote), "")
