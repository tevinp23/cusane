"""Run rule extraction on a bylaws PDF and compare the result with hand-extracted rules.

Live run (needs Claude API credentials, costs one API call):
    python manage.py evaluate_extraction --pdf bylaws.pdf --expected rules.csv --record run.json

Offline replay of a saved answer:
    python manage.py evaluate_extraction --pdf bylaws.pdf --expected rules.csv --replay run.json

Keep real bylaws and recordings out of the repository. eval_data/ is ignored by git.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from governance import evaluation, extraction


class Command(BaseCommand):
    help = "Compare extracted vote rules with a CSV of hand-extracted rules."

    def add_arguments(self, parser):
        parser.add_argument("--pdf", required=True, help="Bylaws PDF.")
        parser.add_argument("--expected", required=True, help="CSV of hand-extracted rules.")
        parser.add_argument("--replay", help="Saved model answer (JSON) to use instead of calling the API.")
        parser.add_argument("--record", help="Where to save the model answer from a live run.")
        parser.add_argument("--model", help="Model to use for a live run.")
        parser.add_argument("--text-out", help="Where to save the extracted PDF text, for checking.")

    def handle(self, *args, **opts):
        text = extraction.pdf_to_text(Path(opts["pdf"]).read_bytes())
        if opts.get("text_out"):
            Path(opts["text_out"]).write_text(text)
        if opts.get("replay"):
            data = json.loads(Path(opts["replay"]).read_text())
        else:
            try:
                data = extraction.request_rules(text, model=opts.get("model"))
            except extraction.ExtractionError as exc:
                raise CommandError(str(exc)) from exc
            if opts.get("record"):
                Path(opts["record"]).write_text(json.dumps(data, indent=2, ensure_ascii=False))
        proposals = extraction.parse_rules(data, text)
        expected = evaluation.load_expected(Path(opts["expected"]).read_text())
        report = evaluation.compare(expected, proposals)
        for line in report.lines():
            self.stdout.write(line)
