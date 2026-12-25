"""Bylaws text extraction and vote rule proposals.

Every proposed rule carries the exact bylaw text behind the rule. The quote is checked
against the PDF text, and an officer confirms each rule before any vote uses the rule.
"""

import json
import re
from dataclasses import asdict, dataclass

from django.conf import settings

from . import pdftext

THRESHOLDS = ["majority", "two_thirds", "three_fourths", "unanimous", "other", "not_stated"]
COUNTED_OUT_OF = ["votes_cast", "members_present", "all_eligible", "not_stated"]
KINDS = ["vote", "quorum"]

# Fixed output format for the model. Enums keep the answer machine readable.
RULES_SCHEMA = {
    "type": "object",
    "properties": {
        "rules": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": KINDS},
                    "decision": {"type": "string", "description": "What is decided, e.g. 'Amend the bylaws'. For quorum, the body, e.g. 'Chapter quorum'."},
                    "who_votes": {"type": "string", "description": "Body or members who vote, e.g. 'Chapter' or 'Executive Council'."},
                    "threshold": {"type": "string", "enum": THRESHOLDS},
                    "threshold_as_written": {"type": "string", "description": "Threshold wording copied from the text."},
                    "counted_out_of": {"type": "string", "enum": COUNTED_OUT_OF},
                    "counted_out_of_as_written": {"type": "string", "description": "Wording that says what the count is out of, or empty."},
                    "conditions": {"type": "string", "description": "Other conditions in the same rule, such as notice or outside approval. Empty if none."},
                    "secret_ballot": {"type": "boolean", "description": "True only when the text requires a secret ballot for this vote."},
                    "section": {"type": "string", "description": "Section label as printed, e.g. '§1-4.3' or 'Article VII, Section 3'."},
                    "quoted_text": {"type": "string", "description": "The exact sentence from the bylaws, copied character for character."},
                },
                "required": [
                    "kind",
                    "decision",
                    "who_votes",
                    "threshold",
                    "threshold_as_written",
                    "counted_out_of",
                    "counted_out_of_as_written",
                    "conditions",
                    "secret_ballot",
                    "section",
                    "quoted_text",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["rules"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You read the constitution and bylaws of a student organization and list every rule that a vote decides.

The output feeds a voting app. An officer checks each rule against the quoted text before any vote uses it, so a wrong rule costs more than a missing one, and the quote must let the officer check it.

What to include:
- Every sentence that says a decision is made by a vote, with its threshold.
- Quorum rules, as kind "quorum".
- When one sentence gives different bodies different thresholds, such as "a majority of the chapter or two-thirds of the Executive Council", list one rule per body, each with the same quote.
- Skip the table of contents, headings with no rule, and duties of officers that no vote decides.

How to fill the fields:
- quoted_text: the shortest span that holds the threshold and what it is counted out of, copied exactly from the document. Keep typos, capitals and punctuation. Do not join text from separate places.
- threshold: majority covers "majority" and "simple majority". Use other for anything else, such as a fixed number, and copy it into threshold_as_written. Use not_stated when no threshold is given.
- counted_out_of, which decides how the app counts:
  - votes_cast: "present and voting", "votes cast", "of those voting". Abstentions do not count.
  - members_present: "of the members present" without "and voting".
  - all_eligible: the whole membership or body, such as "of all members", "of the members of the chapter", "of the good standing members", or "two-thirds of the Executive Council must vote in favor".
  - not_stated: anything else. "A two-thirds vote of the chapter" is not_stated, because "of the chapter" names who votes, not what the count is out of.
- section: the label printed in the document for the section holding the quote.
- conditions: notice periods, outside approvals, who presides, in a few plain words.
- Never guess. When unsure, use not_stated and say why in conditions."""


@dataclass
class ProposedRule:
    kind: str
    decision: str
    who_votes: str
    threshold: str
    threshold_as_written: str
    counted_out_of: str
    counted_out_of_as_written: str
    conditions: str
    secret_ballot: bool
    section: str
    quoted_text: str
    quote_found: bool

    def as_dict(self) -> dict:
        return asdict(self)


class ExtractionError(Exception):
    pass


def pdf_to_text(data: bytes) -> str:
    """Reading-order text of a PDF. Scanned PDFs with no text layer return an empty string."""
    return pdftext.pdf_to_text(data)


def _normalize(text: str, join_hyphens: bool = True) -> str:
    """Collapse whitespace and unify quotes and dashes so a quote check survives PDF line breaks.

    A hyphen at a line end is either a split word or a real hyphen, so callers try both.
    """
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"(\w)-[ \t]*\n\s*(\w)", r"\1\2" if join_hyphens else r"\1-\2", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    if not quote.strip():
        return False
    needle = _normalize(quote, join_hyphens=False)
    return needle in _normalize(text, join_hyphens=True) or needle in _normalize(text, join_hyphens=False)


def _default_client():
    import anthropic

    return anthropic.Anthropic()


def build_request(bylaws_text: str, model: str) -> dict:
    """Request body for rule extraction. Kept separate so tests and recordings can check the body."""
    return {
        "model": model,
        "max_tokens": 64000,
        # Fallbacks reroute a request that the first model declines, instead of returning nothing.
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
        "system": SYSTEM_PROMPT,
        "output_config": {
            "effort": getattr(settings, "CUSANE_EXTRACTION_EFFORT", "high"),
            "format": {"type": "json_schema", "schema": RULES_SCHEMA},
        },
        "messages": [
            {
                "role": "user",
                "content": f"<bylaws>\n{bylaws_text}\n</bylaws>\n\nList every vote rule and quorum rule in these bylaws.",
            }
        ],
    }


def request_rules(bylaws_text: str, client=None, model: str | None = None) -> dict:
    """Call Claude and return the parsed JSON object. One retry when the schema check fails."""
    if not bylaws_text.strip():
        raise ExtractionError("The PDF has no readable text. A scanned PDF needs OCR first.")
    client = client or _default_client()
    model = model or getattr(settings, "CUSANE_EXTRACTION_MODEL", "claude-opus-5-6")
    body = build_request(bylaws_text, model)

    for attempt in range(2):
        # Streaming avoids HTTP timeouts on long bylaws and long answers.
        with client.beta.messages.stream(**body) as stream:
            response = stream.get_final_message()
        if response.stop_reason == "schema_enforcement_failed" and attempt == 0:
            continue
        break

    if response.stop_reason == "refusal":
        raise ExtractionError("Claude declined to read these bylaws. Enter the rules by hand.")
    if response.stop_reason == "max_tokens":
        raise ExtractionError("The answer was too long. Upload the bylaws in smaller parts.")
    if response.stop_reason != "end_turn":
        raise ExtractionError(f"Rule extraction stopped early: {response.stop_reason}.")

    text_blocks = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    if not text_blocks:
        raise ExtractionError("Rule extraction returned no text.")
    try:
        data = json.loads(text_blocks[-1])
    except json.JSONDecodeError as exc:
        raise ExtractionError("Rule extraction returned invalid JSON.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ExtractionError("Rule extraction returned an unexpected shape.")
    return data


def parse_rules(data: dict, bylaws_text: str) -> list[ProposedRule]:
    """Turn the model's JSON into proposals and check each quote against the bylaws text."""
    proposals = []
    for item in data.get("rules", []):
        threshold = item.get("threshold", "not_stated")
        counted = item.get("counted_out_of", "not_stated")
        kind = item.get("kind", "vote")
        quote = item.get("quoted_text", "")
        proposals.append(
            ProposedRule(
                kind=kind if kind in KINDS else "vote",
                decision=item.get("decision", "")[:300],
                who_votes=item.get("who_votes", "")[:300],
                threshold=threshold if threshold in THRESHOLDS else "other",
                threshold_as_written=item.get("threshold_as_written", "")[:200],
                counted_out_of=counted if counted in COUNTED_OUT_OF else "not_stated",
                counted_out_of_as_written=item.get("counted_out_of_as_written", "")[:200],
                conditions=item.get("conditions", "")[:500],
                secret_ballot=bool(item.get("secret_ballot", False)),
                section=item.get("section", "")[:100],
                quoted_text=quote,
                quote_found=quote_in_text(quote, bylaws_text),
            )
        )
    return proposals


def propose_rules(bylaws_text: str, client=None, model: str | None = None) -> list[ProposedRule]:
    """Ask Claude for vote rules in the fixed format and check each quote against the text."""
    return parse_rules(request_rules(bylaws_text, client=client, model=model), bylaws_text)
