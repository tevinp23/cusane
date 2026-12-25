"""Bylaws text extraction and vote rule proposals.

Every proposed rule carries the exact bylaw text it came from. The quote is checked
against the PDF text, and an officer confirms each rule before any vote uses it.
"""

import io
import json
import re
from dataclasses import dataclass

from django.conf import settings

# Fixed output format for the model. Enums keep the answer machine readable.
RULES_SCHEMA = {
    "type": "object",
    "properties": {
        "rules": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "decision": {"type": "string", "description": "What is being decided, e.g. 'Amend the bylaws'."},
                    "who_votes": {"type": "string", "description": "Body or members who vote."},
                    "threshold": {
                        "type": "string",
                        "enum": ["majority", "two_thirds", "three_fourths", "unanimous", "other", "not_stated"],
                    },
                    "threshold_as_written": {"type": "string", "description": "Threshold wording as it appears."},
                    "counted_out_of": {
                        "type": "string",
                        "enum": ["votes_cast", "members_present", "all_eligible", "not_stated"],
                    },
                    "counted_out_of_as_written": {"type": "string"},
                    "section": {"type": "string", "description": "Article or section label, or empty."},
                    "quoted_text": {
                        "type": "string",
                        "description": "The exact sentence from the bylaws, copied character for character.",
                    },
                },
                "required": [
                    "decision",
                    "who_votes",
                    "threshold",
                    "threshold_as_written",
                    "counted_out_of",
                    "counted_out_of_as_written",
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

SYSTEM_PROMPT = """You read the bylaws or constitution of a student organization and list its vote rules.

A vote rule is any sentence that says a decision passes by a vote: who votes, the threshold, and what the count is out of.
Include quorum rules. Leave out rules about who holds an office or what an officer does unless a vote decides it.

For each rule:
- Copy quoted_text exactly from the document, character for character. Do not paraphrase, fix typos or join sentences.
- Set threshold to not_stated when the text gives no threshold.
- Set counted_out_of to not_stated unless the text says plainly whether the count is out of votes cast, members present, or all members. "A two-thirds vote" alone is not_stated. "Of the meeting" alone is not_stated.
- Never guess. A wrong rule is worse than a missing one."""


@dataclass
class ProposedRule:
    decision: str
    who_votes: str
    threshold: str
    threshold_as_written: str
    counted_out_of: str
    counted_out_of_as_written: str
    section: str
    quoted_text: str
    quote_found: bool


class ExtractionError(Exception):
    pass


def pdf_to_text(data: bytes) -> str:
    """Return the text layer of a PDF. Scanned PDFs with no text layer return an empty string."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _normalize(text: str) -> str:
    """Collapse whitespace and unify quotes and dashes so a quote check survives PDF line breaks."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"-\s*\n\s*", "", text)  # Words split across lines.
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    if not quote.strip():
        return False
    return _normalize(quote) in _normalize(text)


def _default_client():
    import anthropic

    return anthropic.Anthropic()


def propose_rules(bylaws_text: str, client=None, model: str | None = None) -> list[ProposedRule]:
    """Ask Claude for vote rules in the fixed format and check each quote against the text."""
    if not bylaws_text.strip():
        raise ExtractionError("The PDF has no readable text. A scanned PDF needs OCR first.")

    client = client or _default_client()
    model = model or getattr(settings, "CUSANE_EXTRACTION_MODEL", "claude-opus-5-6")

    # Fallbacks reroute a request that the first model declines, instead of returning nothing.
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM_PROMPT,
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": RULES_SCHEMA},
        },
        messages=[
            {
                "role": "user",
                "content": f"<bylaws>\n{bylaws_text}\n</bylaws>\n\nList every vote rule in these bylaws.",
            }
        ],
    )

    if response.stop_reason != "end_turn":
        raise ExtractionError(f"Rule extraction stopped early: {response.stop_reason}.")

    text_blocks = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    if not text_blocks:
        raise ExtractionError("Rule extraction returned no text.")
    try:
        data = json.loads(text_blocks[-1])
    except json.JSONDecodeError as exc:
        raise ExtractionError("Rule extraction returned invalid JSON.") from exc

    proposals = []
    for item in data.get("rules", []):
        proposals.append(
            ProposedRule(
                decision=item["decision"][:300],
                who_votes=item["who_votes"][:300],
                threshold=item["threshold"],
                threshold_as_written=item["threshold_as_written"][:200],
                counted_out_of=item["counted_out_of"],
                counted_out_of_as_written=item["counted_out_of_as_written"][:200],
                section=item["section"][:100],
                quoted_text=item["quoted_text"],
                quote_found=quote_in_text(item["quoted_text"], bylaws_text),
            )
        )
    return proposals
