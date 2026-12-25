"""Officer and member pages render, and a rule can be confirmed through the form."""

from django.test import TestCase
from django.urls import reverse
from governance.tests.test_voting import make_org, make_rule
from governance.models import Vote
from governance import services

class PageTests(TestCase):
    def test_pages_render(self):
        officer, org, m = make_org(3)
        rule = make_rule(org, denominator="", confirmed=False)
        self.client.force_login(officer)
        for name, args in [("officer_dashboard", []), ("bylaws_upload", [org.pk]), ("rule_confirm", [org.pk, rule.pk]),
                           ("roster_upload", [org.pk]), ("member_standing", [org.pk]), ("vote_create", [org.pk]), ("home", []), ("member_signin", [])]:
            r = self.client.get(reverse(name, args=args)); assert r.status_code == 200, (name, r.status_code)
        r = self.client.post(reverse("rule_confirm", args=[org.pk, rule.pk]), {"decision": "Revoke", "who_votes": "", "section": "",
            "conditions": "", "threshold_preset": "two_thirds", "threshold_numerator": 2, "threshold_denominator": 3, "threshold_comparison": "at_least", "denominator": "members_present",
            "quorum_kind": "none", "quorum_numerator": 1, "quorum_denominator": 2, "quorum_comparison": "more_than", "quorum_count": 0})
        assert r.status_code == 302, r.content[:500]
        rule.refresh_from_db(); assert rule.is_confirmed
        v = Vote.objects.create(organization=org, rule=rule, motion="Test")
        assert self.client.get(reverse("vote_open", args=[org.pk, v.pk])).status_code == 200
        services.open_vote(v, {m[0].pk}, officer)
        assert self.client.get(reverse("vote_manage", args=[org.pk, v.pk])).status_code == 200
        r = self.client.post(reverse("vote_close", args=[org.pk, v.pk])); assert r.status_code == 302
        assert self.client.get(reverse("vote_result", args=[v.pk])).status_code == 200
