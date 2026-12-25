# Cusane Phase 1 starter

Votes that follow an org's bylaws. An officer uploads the bylaws PDF, Cusane proposes vote rules with the exact bylaw line quoted, the officer confirms each rule and picks what its count is out of, then members vote on their phones during the meeting.

## What is here

- `governance/counting.py`: threshold, quorum and denominator logic. Pure Python, no database.
- `governance/models.py`: Organization, Member, BylawsDocument, Rule, Vote, VoterRecord, Ballot, SignInLink.
- `governance/pdftext.py`: PDF text in reading order. Two-column pages written row by row are rebuilt column by column; page-number lines are dropped.
- `governance/extraction.py`: one streamed Claude API call with a fixed JSON schema. Each rule keeps its quoted bylaw line, and the quote is checked against the PDF text. Quorum rules come back as their own kind.
- `governance/evaluation.py` and `manage.py evaluate_extraction`: compare extracted rules with a CSV of hand-extracted rules.
- `governance/services.py`: saving rules, roster import, good standing, opening, voting and closing.
- `governance/views.py` and `templates/`: officer screens and member phone screens.
- `governance/tests/`: 88 tests. Counting logic, two-column PDFs, extraction against a response fixture in the API's own format, the evaluation, the voting flow and page rendering.

## Phase 1 choices from the Phase 0 bylaws review

- **In-meeting voting only.** An officer opens the vote, ticks who is in the room, and members vote on their phones. No remote voting.
- **Officer marks good standing.** A roster alone cannot show GPA, attendance or dues, so an officer ticks who is in good standing. Only members both in good standing and marked present can vote.
- **Officer picks the denominator.** Most bylaws never say what a threshold is out of. A rule cannot be confirmed until the officer picks votes cast, members present, or all members in good standing.

## Check extraction against hand-extracted rules

Put real bylaws and answers in `eval_data/`, which git ignores. The CSV uses the Phase 0 sheet columns: Decision, Who votes, Threshold, Counted out of, Other conditions, Section.

```bash
# Live run: one API call. Saves the answer for later replays.
python manage.py evaluate_extraction --pdf eval_data/bylaws.pdf --expected eval_data/rules.csv --record eval_data/run.json
# Replay a saved answer with no API call.
python manage.py evaluate_extraction --pdf eval_data/bylaws.pdf --expected eval_data/rules.csv --replay eval_data/run.json
```

The report lists each hand-extracted rule as OK, CHECK (wrong threshold, wrong denominator or quote not found) or MISSING, then extra rules with no match.

## Privacy model

`VoterRecord` (who voted) and `Ballot` (the choice) are separate tables with no link. `Ballot` has a random UUID key and no timestamp. Databases still keep rows roughly in insertion order, so closing a vote rewrites every ballot in random order with new ids. The public result page shows the count and the list of who voted, never choices.

Limit: while a vote is open, whoever runs the server can read the database or watch requests and could match a ballot to a voter. Say this plainly to pilot orgs.

## Run it locally

Needs Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Then:

1. Open http://127.0.0.1:8000/admin/, add an Organization, and add your user under Officers.
2. Open http://127.0.0.1:8000/officer/ and pick the org.
3. Upload a roster CSV with a header row `name,email`, then mark good standing.
4. Upload a bylaws PDF. Confirm a rule and pick its denominator.
5. Create a vote, tick who is present, open it, and share the vote link.
6. Members sign in at /signin/. Locally the sign-in email prints in the terminal running `runserver`. Copy the link from there.
7. Close the vote to see the result page.

### Claude API credentials for rule extraction

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Extraction uses `claude-opus-5-6` at effort `high` by default, set by `CUSANE_EXTRACTION_MODEL` and `CUSANE_EXTRACTION_EFFORT`. That model needs 30-day data retention on the API account. Requests turn on server-side refusal fallbacks (`fallbacks: "default"`), so a request one model declines is retried on another instead of returning nothing.

Tests never call the API. Extraction has not yet been run live against real bylaws.

## Run the tests

```bash
python manage.py test governance
```

## Postgres

SQLite is used unless `POSTGRES_DB` is set. See `.env.example` for the other variables. Export them in the shell before running; this starter does not load `.env` files on its own.

## Not built yet

- Scanned PDFs. pypdf reads only a text layer, so a scanned file returns no text and extraction stops with a clear error.
- Elections with several candidates, two-body votes, and quorum rules like "25 members or 2/3, whichever is smaller."
- Deployment, a real email provider, and rate limits on the sign-in form.
