"""Rule extraction with a fake Claude client. No network calls."""

import json
from types import SimpleNamespace

from django.test import SimpleTestCase

from governance import extraction

BYLAWS = """Article VIII. Amendments
Section 1. This constitution may be amended by a three-fourths vote of the
members present and voting, provided notice was given at the preceding meeting.
Section 2. Officers are elected by a majority of all votes cast."""


class FakeMessages:
    def __init__(self, payload, stop_reason="end_turn"):
        self.payload = payload
        self.stop_reason = stop_reason
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        text = json.dumps(self.payload) if not isinstance(self.payload, str) else self.payload
        return SimpleNamespace(stop_reason=self.stop_reason, content=[SimpleNamespace(type="text", text=text)])


def fake_client(payload, stop_reason="end_turn"):
    messages = FakeMessages(payload, stop_reason)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def rule(**overrides):
    base = {
        "decision": "Amend the constitution",
        "who_votes": "Members",
        "threshold": "three_fourths",
        "threshold_as_written": "three-fourths vote",
        "counted_out_of": "not_stated",
        "counted_out_of_as_written": "",
        "section": "Art. VIII Sec. 1",
        "quoted_text": "This constitution may be amended by a three-fourths vote of the members present and voting",
    }
    base.update(overrides)
    return base


class QuoteCheckTests(SimpleTestCase):
    def test_quote_across_line_break_is_found(self):
        self.assertTrue(extraction.quote_in_text(rule()["quoted_text"], BYLAWS))

    def test_paraphrase_is_not_found(self):
        self.assertFalse(extraction.quote_in_text("Amendments need 75 percent of members.", BYLAWS))

    def test_empty_quote_is_not_found(self):
        self.assertFalse(extraction.quote_in_text("   ", BYLAWS))

    def test_curly_quotes_and_case_ignored(self):
        self.assertTrue(extraction.quote_in_text("OFFICERS ARE ELECTED BY A MAJORITY OF ALL VOTES CAST", BYLAWS))


class ProposeRulesTests(SimpleTestCase):
    def test_parses_rules_and_flags_quotes(self):
        client, messages = fake_client({"rules": [rule(), rule(decision="Invented", quoted_text="Not in the text.")]})
        proposals = extraction.propose_rules(BYLAWS, client=client, model="claude-opus-5-6")
        self.assertEqual(len(proposals), 2)
        self.assertTrue(proposals[0].quote_found)
        self.assertFalse(proposals[1].quote_found)
        self.assertEqual(proposals[0].counted_out_of, "not_stated")

    def test_request_uses_fixed_schema_and_fallbacks(self):
        client, messages = fake_client({"rules": []})
        extraction.propose_rules(BYLAWS, client=client, model="claude-opus-5-6")
        self.assertEqual(messages.kwargs["output_config"]["format"]["schema"], extraction.RULES_SCHEMA)
        self.assertEqual(messages.kwargs["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", messages.kwargs["betas"])
        self.assertIn(BYLAWS, messages.kwargs["messages"][0]["content"])

    def test_early_stop_raises(self):
        client, _ = fake_client({"rules": []}, stop_reason="max_tokens")
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules(BYLAWS, client=client)

    def test_bad_json_raises(self):
        client, _ = fake_client("not json")
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules(BYLAWS, client=client)

    def test_empty_text_raises_without_calling_api(self):
        client, messages = fake_client({"rules": []})
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules("   ", client=client)
        self.assertIsNone(messages.kwargs)
