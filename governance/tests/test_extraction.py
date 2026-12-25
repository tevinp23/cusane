"""Rule extraction with a fake Claude client and a fixture in the real response format. No network calls."""

import json
from pathlib import Path

from anthropic.types.beta import BetaMessage
from django.test import SimpleTestCase

from governance import evaluation, extraction

FIXTURES = Path(__file__).parent / "fixtures"
BYLAWS = (FIXTURES / "sample_bylaws.txt").read_text()
RESPONSE = json.loads((FIXTURES / "sample_rules_response.json").read_text())


def message(text=None, stop_reason="end_turn"):
    """A response object of the SDK's own type, built from the fixture."""
    data = json.loads(json.dumps(RESPONSE))
    data["stop_reason"] = stop_reason
    if text is not None:
        data["content"][-1]["text"] = text
    return BetaMessage.model_validate(data)


class FakeStream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response


class FakeMessages:
    """Returns the given responses in order, one per stream call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.responses.pop(0))


def fake_client(*responses):
    messages = FakeMessages(responses or [message()])
    return type("Client", (), {"beta": type("Beta", (), {"messages": messages})()})(), messages


class QuoteCheckTests(SimpleTestCase):
    def test_quote_across_line_breaks_is_found(self):
        quote = "withdrawn upon a two-thirds affirmative vote of those members present and voting."
        self.assertTrue(extraction.quote_in_text(quote, BYLAWS))

    def test_hyphenated_word_split_across_lines(self):
        self.assertTrue(extraction.quote_in_text("the proposed amendment", "the proposed amend-\nment"))

    def test_real_hyphen_at_line_end_is_kept(self):
        self.assertTrue(extraction.quote_in_text("a two-thirds vote", "a two-\nthirds vote"))

    def test_paraphrase_is_not_found(self):
        self.assertFalse(extraction.quote_in_text("Amendments need 75 percent of members.", BYLAWS))

    def test_empty_quote_is_not_found(self):
        self.assertFalse(extraction.quote_in_text("   ", BYLAWS))

    def test_curly_quotes_and_case_ignored(self):
        self.assertTrue(extraction.quote_in_text("Shall Constitute A Quorum", "shall constitute a quorum"))
        self.assertTrue(extraction.quote_in_text("chapter's budget", "chapter\u2019s budget"))


class RequestTests(SimpleTestCase):
    def test_request_uses_fixed_schema_streaming_and_fallbacks(self):
        client, messages = fake_client()
        extraction.propose_rules(BYLAWS, client=client, model="claude-opus-5-6")
        body = messages.calls[0]
        self.assertEqual(body["output_config"]["format"]["schema"], extraction.RULES_SCHEMA)
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", body["betas"])
        self.assertIn(BYLAWS, body["messages"][0]["content"])
        self.assertNotIn("thinking", body)  # Thinking is on by default and cannot be disabled on this model.

    def test_schema_requires_every_field(self):
        item = extraction.RULES_SCHEMA["properties"]["rules"]["items"]
        self.assertEqual(set(item["required"]), set(item["properties"]))
        self.assertFalse(item["additionalProperties"])

    def test_schema_failure_is_retried_once(self):
        client, messages = fake_client(message(stop_reason="schema_enforcement_failed"), message())
        proposals = extraction.propose_rules(BYLAWS, client=client)
        self.assertEqual(len(messages.calls), 2)
        self.assertTrue(proposals)

    def test_second_schema_failure_raises(self):
        client, _ = fake_client(message(stop_reason="schema_enforcement_failed"), message(stop_reason="schema_enforcement_failed"))
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules(BYLAWS, client=client)

    def test_refusal_raises_clear_error(self):
        client, _ = fake_client(message(stop_reason="refusal"))
        with self.assertRaisesRegex(extraction.ExtractionError, "by hand"):
            extraction.propose_rules(BYLAWS, client=client)

    def test_max_tokens_raises(self):
        client, _ = fake_client(message(stop_reason="max_tokens"))
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules(BYLAWS, client=client)

    def test_bad_json_raises(self):
        client, _ = fake_client(message(text="not json"))
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules(BYLAWS, client=client)

    def test_empty_text_raises_without_calling_api(self):
        client, messages = fake_client()
        with self.assertRaises(extraction.ExtractionError):
            extraction.propose_rules("   ", client=client)
        self.assertEqual(messages.calls, [])


class ParseTests(SimpleTestCase):
    def setUp(self):
        client, _ = fake_client()
        self.proposals = extraction.propose_rules(BYLAWS, client=client)

    def test_all_fields_parsed(self):
        quorum = self.proposals[0]
        self.assertEqual(quorum.kind, "quorum")
        self.assertEqual(quorum.counted_out_of, "all_eligible")
        self.assertTrue(quorum.quote_found)
        election = next(p for p in self.proposals if p.decision == "Elect an officer")
        self.assertTrue(election.secret_ballot)
        self.assertEqual(election.counted_out_of, "votes_cast")

    def test_invented_quote_flagged(self):
        social = next(p for p in self.proposals if p.decision == "Hold a social event")
        self.assertFalse(social.quote_found)

    def test_unknown_enum_values_fall_back(self):
        data = {"rules": [{"kind": "x", "threshold": "sixty_percent", "counted_out_of": "everyone", "quoted_text": ""}]}
        p = extraction.parse_rules(data, BYLAWS)[0]
        self.assertEqual((p.kind, p.threshold, p.counted_out_of), ("vote", "other", "not_stated"))


class EvaluationTests(SimpleTestCase):
    def setUp(self):
        client, _ = fake_client()
        self.proposals = extraction.propose_rules(BYLAWS, client=client)
        self.expected = evaluation.load_expected((FIXTURES / "sample_expected.csv").read_text())

    def test_rows_without_threshold_are_skipped(self):
        self.assertNotIn("Remote voting", [e.decision for e in self.expected])
        self.assertEqual(len(self.expected), 6)

    def test_fixture_matches_hand_extracted_rules(self):
        report = evaluation.compare(self.expected, self.proposals)
        s = report.summary()
        self.assertEqual(s["found"], 6)
        self.assertEqual(s["threshold_ok"], s["threshold_checked"])
        self.assertEqual(s["denominator_ok"], s["denominator_checked"])
        self.assertEqual(s["quotes_found"], 6)
        # The second removal rule and the invented social rule have no hand-extracted row.
        self.assertEqual(sorted(p.decision for p in report.extra), ["Hold a social event", "Remove a committee chairman"])

    def test_wrong_denominator_is_reported(self):
        for p in self.proposals:
            if p.decision == "Withdraw a membership offer":
                p.counted_out_of = "members_present"
        report = evaluation.compare(self.expected, self.proposals)
        line = next(x for x in report.lines() if x.startswith("CHECK") and "Withdraw a membership offer" in x)
        self.assertIn("expected votes_cast", line)

    def test_missing_rule_is_reported(self):
        report = evaluation.compare(self.expected, [p for p in self.proposals if p.decision != "Withdraw a membership offer"])
        self.assertIn("MISSING  Withdraw a membership offer (Law I 1-2.3)", report.lines())

    def test_section_keys(self):
        self.assertEqual(evaluation.section_keys("Const. Art. VII Sec. 3"), {"art7.sec3"})
        self.assertEqual(evaluation.section_keys("Article VII, Section 3"), {"art7.sec3"})
        self.assertIn("1-4.3", evaluation.section_keys("Law I 1-4.3"))
        self.assertIn("1-4.3", evaluation.section_keys("§1-4.3"))

    def test_expected_mappings(self):
        self.assertEqual(evaluation.expected_denominator("Initiated members present and voting"), "votes_cast")
        self.assertEqual(evaluation.expected_denominator("Good standing members"), "all_eligible")
        self.assertEqual(evaluation.expected_denominator("Not stated"), "not_stated")
        self.assertIsNone(evaluation.expected_threshold("Majority (chapter) or 2/3 (Executive Council)"))
