"""Voting flow against the database: eligibility, one vote each, privacy and results."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from governance import counting, services
from governance.extraction import ProposedRule
from governance.models import Ballot, BylawsDocument, Member, Organization, Rule, SignInLink, Vote, VoterRecord


def make_org(n_members=5, standing=None):
    officer = get_user_model().objects.create_user("officer", password="pw-for-tests-only")
    org = Organization.objects.create(name="Test Chapter")
    org.officers.add(officer)
    members = []
    for i in range(n_members):
        good = True if standing is None else i in standing
        members.append(Member.objects.create(organization=org, name=f"Member {i}", email=f"m{i}@school.edu", good_standing=good))
    return officer, org, members


def make_rule(org, denominator=counting.VOTES_CAST, preset="two_thirds", confirmed=True):
    num, den, comp = counting.THRESHOLD_PRESETS[preset]
    return Rule.objects.create(
        organization=org,
        decision="Revoke a bid",
        threshold_numerator=num,
        threshold_denominator=den,
        threshold_comparison=comp,
        denominator=denominator,
        status=Rule.CONFIRMED if confirmed else Rule.PROPOSED,
    )


class RuleTests(TestCase):
    def test_confirm_requires_denominator(self):
        officer, org, _ = make_org()
        rule = make_rule(org, denominator="", confirmed=False)
        with self.assertRaises(services.VotingError):
            services.confirm_rule(rule, officer)
        rule.denominator = counting.MEMBERS_PRESENT
        services.confirm_rule(rule, officer)
        self.assertTrue(rule.is_confirmed)

    def test_unstated_denominator_saved_blank(self):
        _, org, _ = make_org()
        doc = BylawsDocument.objects.create(organization=org, title="Bylaws", pdf="bylaws/x.pdf")
        p = ProposedRule("vote", "Amend", "Chapter", "two_thirds", "2/3", "not_stated", "", "", False, "Art. 8", "quote", True)
        rules = services.save_proposed_rules(doc, [p])
        self.assertEqual(rules[0].denominator, "")
        self.assertEqual((rules[0].threshold_numerator, rules[0].threshold_denominator), (2, 3))
        self.assertEqual(rules[0].status, Rule.PROPOSED)


class RosterTests(TestCase):
    def test_import_roster_adds_without_standing(self):
        _, org, _ = make_org(n_members=0)
        added, existing = services.import_roster(org, "name,email\nAna,ANA@school.edu\nBo,bo@school.edu\nAna,ana@school.edu\n")
        self.assertEqual((added, existing), (2, 1))
        self.assertFalse(org.members.filter(good_standing=True).exists())

    def test_roster_needs_columns(self):
        _, org, _ = make_org(n_members=0)
        with self.assertRaises(services.VotingError):
            services.import_roster(org, "first,last\nA,B\n")


class VotingTests(TestCase):
    def setUp(self):
        # Members 0 to 3 in good standing, member 4 not.
        self.officer, self.org, self.m = make_org(n_members=5, standing={0, 1, 2, 3})
        self.rule = make_rule(self.org)
        self.vote = Vote.objects.create(organization=self.org, rule=self.rule, motion="Revoke the bid.")

    def open(self, present):
        services.open_vote(self.vote, {self.m[i].pk for i in present}, self.officer)
        self.vote.refresh_from_db()

    def test_cannot_open_with_unconfirmed_rule(self):
        self.rule.status = Rule.PROPOSED
        self.rule.save()
        with self.assertRaises(services.VotingError):
            self.open({0, 1})

    def test_not_in_good_standing_is_blocked_even_if_marked_present(self):
        self.open({0, 1, 4})
        self.assertFalse(self.vote.can_vote(self.m[4]))
        with self.assertRaises(services.VotingError):
            services.cast_ballot(self.vote, self.m[4], Ballot.YES)

    def test_absent_member_is_blocked(self):
        self.open({0, 1})
        with self.assertRaises(services.VotingError):
            services.cast_ballot(self.vote, self.m[2], Ballot.YES)

    def test_one_vote_per_member(self):
        self.open({0, 1})
        services.cast_ballot(self.vote, self.m[0], Ballot.YES)
        with self.assertRaises(services.VotingError):
            services.cast_ballot(self.vote, self.m[0], Ballot.NO)
        self.assertEqual(self.vote.ballots.count(), 1)
        self.assertEqual(self.vote.voter_records.count(), 1)

    def test_no_voting_before_open_or_after_close(self):
        with self.assertRaises(services.VotingError):
            services.cast_ballot(self.vote, self.m[0], Ballot.YES)
        self.open({0, 1})
        services.close_vote(self.vote)
        self.vote.refresh_from_db()
        with self.assertRaises(services.VotingError):
            services.cast_ballot(self.vote, self.m[1], Ballot.YES)

    def test_ballot_has_no_link_to_member(self):
        field_names = {f.name for f in Ballot._meta.get_fields()}
        self.assertEqual(field_names, {"id", "vote", "choice"})
        self.assertNotIn("choice", {f.name for f in VoterRecord._meta.get_fields()})

    def test_close_applies_rule(self):
        self.open({0, 1, 2, 3})
        services.cast_ballot(self.vote, self.m[0], Ballot.YES)
        services.cast_ballot(self.vote, self.m[1], Ballot.YES)
        services.cast_ballot(self.vote, self.m[2], Ballot.NO)
        services.cast_ballot(self.vote, self.m[3], Ballot.ABSTAIN)
        result = services.close_vote(self.vote)
        self.vote.refresh_from_db()
        self.assertTrue(result.passed)  # 2 of 3 votes cast meets two thirds.
        self.assertEqual((self.vote.result_yes, self.vote.result_no, self.vote.result_abstain), (2, 1, 1))
        self.assertEqual(self.vote.result_denominator_value, 3)

    def test_same_ballots_fail_when_denominator_is_present(self):
        self.rule.denominator = counting.MEMBERS_PRESENT
        self.rule.save()
        self.open({0, 1, 2, 3})
        for i, choice in enumerate([Ballot.YES, Ballot.YES, Ballot.NO, Ballot.ABSTAIN]):
            services.cast_ballot(self.vote, self.m[i], choice)
        self.assertFalse(services.close_vote(self.vote).passed)  # 2 of 4 present.

    def test_result_page_shows_names_not_choices(self):
        self.open({0, 1})
        services.cast_ballot(self.vote, self.m[0], Ballot.YES)
        services.cast_ballot(self.vote, self.m[1], Ballot.NO)
        services.close_vote(self.vote)
        page = self.client.get(reverse("vote_result", args=[self.vote.pk])).content.decode()
        self.assertIn("Member 0", page)
        self.assertIn("Member 1", page)
        self.assertNotIn("Member 4", page)


class SignInTests(TestCase):
    def setUp(self):
        self.officer, self.org, self.m = make_org(n_members=2)

    def test_link_works_once(self):
        token = SignInLink.issue(self.m[0])
        self.assertEqual(SignInLink.redeem(token), self.m[0])
        self.assertIsNone(SignInLink.redeem(token))

    def test_expired_link_fails(self):
        token = SignInLink.issue(self.m[0])
        SignInLink.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertIsNone(SignInLink.redeem(token))

    def test_raw_token_not_stored(self):
        token = SignInLink.issue(self.m[0])
        self.assertFalse(SignInLink.objects.filter(token_hash=token).exists())

    def test_signin_form_same_reply_for_unknown_email(self):
        r1 = self.client.post(reverse("member_signin"), {"email": "m0@school.edu"})
        r2 = self.client.post(reverse("member_signin"), {"email": "stranger@school.edu"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)

    def test_full_phone_vote_flow(self):
        rule = make_rule(self.org, preset="majority")
        vote = Vote.objects.create(organization=self.org, rule=rule, motion="Adopt the budget.")
        services.open_vote(vote, {self.m[0].pk, self.m[1].pk}, self.officer)
        token = SignInLink.issue(self.m[0])
        self.client.get(reverse("member_signin_link", args=[token]))
        r = self.client.post(reverse("member_vote", args=[vote.pk]), {"choice": "yes"})
        self.assertContains(r, "Vote recorded")
        r = self.client.post(reverse("member_vote", args=[vote.pk]), {"choice": "no"})
        self.assertContains(r, "Vote recorded")
        self.assertEqual(vote.ballots.count(), 1)

    def test_officer_pages_need_officer(self):
        other = get_user_model().objects.create_user("other", password="pw-for-tests-only")
        self.client.force_login(other)
        r = self.client.get(reverse("org_detail", args=[self.org.pk]))
        self.assertEqual(r.status_code, 404)
        self.client.force_login(self.officer)
        r = self.client.get(reverse("org_detail", args=[self.org.pk]))
        self.assertEqual(r.status_code, 200)
