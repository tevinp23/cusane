"""Actions that change data: saving proposed rules, opening, casting and closing votes."""

import csv
import io
import random

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import counting
from .extraction import ProposedRule
from .models import Ballot, BylawsDocument, Member, Organization, Rule, Vote, VoterRecord


class VotingError(Exception):
    pass


def save_proposed_rules(document: BylawsDocument, proposals: list[ProposedRule]) -> list[Rule]:
    """Store proposals as unconfirmed rules. The denominator is filled only when the bylaws state it.

    A threshold the bylaws do not state, or one outside the presets, starts as majority
    and needs an officer check. The confirm screen shows the wording as written.
    """
    rules = []
    for p in proposals:
        num, den, comparison = counting.THRESHOLD_PRESETS.get(p.threshold, counting.THRESHOLD_PRESETS["majority"])
        rule = Rule(
            organization=document.organization,
            bylaws=document,
            kind=Rule.QUORUM if p.kind == "quorum" else Rule.VOTE,
            decision=p.decision,
            who_votes=p.who_votes,
            section=p.section,
            conditions=p.conditions,
            secret_ballot_required=p.secret_ballot,
            quoted_text=p.quoted_text,
            quote_found_in_bylaws=p.quote_found,
            threshold_as_written=p.threshold_as_written,
            denominator_as_written=p.counted_out_of_as_written,
            threshold_numerator=num,
            threshold_denominator=den,
            threshold_comparison=comparison,
            denominator="" if p.counted_out_of == "not_stated" else p.counted_out_of,
        )
        if rule.is_quorum:
            # A quorum is a share of members, so the count is always out of all eligible members.
            rule.denominator = counting.ALL_ELIGIBLE
        rule.save()
        rules.append(rule)
    return rules


def confirm_rule(rule: Rule, user) -> None:
    if not rule.denominator:
        raise VotingError("Pick what the count is out of before confirming this rule.")
    rule.threshold()  # Raises on an invalid threshold.
    rule.status = Rule.CONFIRMED
    rule.confirmed_by = user
    rule.confirmed_at = timezone.now()
    rule.save()


def apply_quorum_rule(rule: Rule, quorum_rule: Rule) -> None:
    """Copy a confirmed quorum rule's share onto a vote rule as the quorum."""
    if not quorum_rule.is_quorum or not quorum_rule.is_confirmed:
        raise VotingError("Only a confirmed quorum rule can be applied.")
    if quorum_rule.organization_id != rule.organization_id:
        raise VotingError("That quorum rule belongs to another organization.")
    rule.quorum_kind = counting.QUORUM_FRACTION
    rule.quorum_numerator = quorum_rule.threshold_numerator
    rule.quorum_denominator = quorum_rule.threshold_denominator
    rule.quorum_comparison = quorum_rule.threshold_comparison
    rule.save()


def import_roster(organization: Organization, csv_text: str) -> tuple[int, int]:
    """Read a CSV with name and email columns. Returns (added, already present). Standing is left to an officer."""
    reader = csv.DictReader(io.StringIO(csv_text))
    fields = {f.strip().lower(): f for f in (reader.fieldnames or [])}
    if "name" not in fields or "email" not in fields:
        raise VotingError("The roster needs a header row with name and email columns.")
    added = existing = 0
    for row in reader:
        email = (row.get(fields["email"]) or "").strip().lower()
        name = (row.get(fields["name"]) or "").strip()
        if not email:
            continue
        _, created = Member.objects.get_or_create(organization=organization, email=email, defaults={"name": name or email})
        if created:
            added += 1
        else:
            existing += 1
    return added, existing


def set_good_standing(organization: Organization, member_ids: set[int], user) -> None:
    now = timezone.now()
    for member in organization.members.all():
        wanted = member.pk in member_ids
        if member.good_standing != wanted:
            member.good_standing = wanted
            member.standing_updated_at = now
            member.standing_updated_by = user
            member.save()


@transaction.atomic
def open_vote(vote: Vote, present_ids: set[int], user) -> None:
    """Snapshot who is eligible and present, then open the vote."""
    if vote.status != Vote.DRAFT:
        raise VotingError("Only a draft vote can be opened.")
    if not vote.rule.is_confirmed:
        raise VotingError("The rule for this vote is not confirmed.")
    if vote.rule.is_quorum:
        raise VotingError("A quorum rule cannot be voted on. Pick a vote rule.")
    eligible = list(vote.organization.members.filter(good_standing=True))
    eligible_ids = {m.pk for m in eligible}
    vote.eligible_members.set(eligible)
    vote.present_members.set([m for m in eligible if m.pk in present_ids & eligible_ids])
    vote.status = Vote.OPEN
    vote.opened_by = user
    vote.opened_at = timezone.now()
    vote.save()


def cast_ballot(vote: Vote, member: Member, choice: str) -> None:
    """Record that the member voted and store the choice in a separate, unlinked row."""
    if choice not in dict(Ballot.CHOICES):
        raise VotingError("Unknown choice.")
    try:
        with transaction.atomic():
            locked = Vote.objects.select_for_update().get(pk=vote.pk)
            if not locked.can_vote(member):
                raise VotingError("This member cannot vote on this motion.")
            VoterRecord.objects.create(vote=locked, member=member)
            Ballot.objects.create(vote=locked, choice=choice)
    except IntegrityError as exc:
        raise VotingError("This member has already voted.") from exc


def tally(vote: Vote) -> counting.Tally:
    ballots = vote.ballots.all()
    return counting.Tally(
        yes=ballots.filter(choice=Ballot.YES).count(),
        no=ballots.filter(choice=Ballot.NO).count(),
        abstain=ballots.filter(choice=Ballot.ABSTAIN).count(),
        present=vote.present_members.count(),
        eligible=vote.eligible_members.count(),
    )


def _shuffle_ballots(vote: Vote) -> None:
    """Rewrite the ballots in random order with new ids.

    Databases keep rows roughly in insertion order, and the who-voted record has
    times. Rewriting at close removes that order, so stored ballots cannot be
    lined up with voters afterwards.
    """
    choices = list(vote.ballots.values_list("choice", flat=True))
    random.SystemRandom().shuffle(choices)
    vote.ballots.all().delete()
    Ballot.objects.bulk_create([Ballot(vote=vote, choice=c) for c in choices])


@transaction.atomic
def close_vote(vote: Vote) -> counting.Result:
    vote = Vote.objects.select_for_update().get(pk=vote.pk)
    if vote.status != Vote.OPEN:
        raise VotingError("Only an open vote can be closed.")
    t = tally(vote)
    result = counting.decide(t, vote.rule.threshold(), vote.rule.quorum(), vote.rule.denominator)
    _shuffle_ballots(vote)
    vote.status = Vote.CLOSED
    vote.closed_at = timezone.now()
    vote.result_passed = result.passed
    vote.result_reason = result.reason
    vote.result_yes, vote.result_no, vote.result_abstain = t.yes, t.no, t.abstain
    vote.result_present, vote.result_eligible = t.present, t.eligible
    vote.result_denominator_label = result.denominator_label
    vote.result_denominator_value = result.denominator_value
    vote.result_yes_needed = result.yes_needed
    vote.result_quorum_met = result.quorum_met
    vote.save()
    return result


def minutes_text(vote: Vote) -> str:
    """Plain text for the meeting minutes: the motion, the rule applied and the vote totals."""
    if vote.status != Vote.CLOSED:
        return ""
    rule = vote.rule
    outcome = "passed" if vote.result_passed else "did not pass"
    section = f" ({rule.section})" if rule.section else ""
    lines = [
        f"Motion: {vote.motion}",
        f"Rule: {rule.decision}{section}. Threshold: {rule.threshold_label()}, counted out of {vote.result_denominator_label.lower()}.",
        f"In favor: {vote.result_yes}. Against: {vote.result_no}. Abstaining: {vote.result_abstain}.",
        f"Members in good standing: {vote.result_eligible}. Present: {vote.result_present}. "
        f"Ballots cast: {vote.result_yes + vote.result_no + vote.result_abstain}.",
        f"Quorum met: {'yes' if vote.result_quorum_met else 'no'}. Yes votes needed: {vote.result_yes_needed}.",
        f"Result: the motion {outcome}. {vote.result_reason}",
    ]
    if vote.closed_at:
        lines.append(f"Closed at {vote.closed_at:%Y-%m-%d %H:%M} UTC.")
    return "\n".join(lines)
