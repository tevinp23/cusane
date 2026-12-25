"""Data model for orgs, members, rules and votes.

Privacy rule: Ballot and VoterRecord are separate tables with no link between them.
Ballot has a random primary key and no timestamp, so row order and time cannot
be used to match a ballot to a voter.
"""

import hashlib
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from . import counting


class Organization(models.Model):
    name = models.CharField(max_length=200)
    officers = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="organizations", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Member(models.Model):
    """One person on an org roster. Good standing is set by an officer, not inferred."""

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="members")
    name = models.CharField(max_length=200)
    email = models.EmailField()
    good_standing = models.BooleanField(default=False)
    standing_updated_at = models.DateTimeField(null=True, blank=True)
    standing_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "email"], name="unique_member_email_per_org"),
        ]
        ordering = ["name"]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} <{self.email}>"


class BylawsDocument(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="bylaws")
    title = models.CharField(max_length=200)
    pdf = models.FileField(upload_to="bylaws/")
    extracted_text = models.TextField(blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    extraction_error = models.TextField(blank=True)

    def __str__(self):
        return self.title


class Rule(models.Model):
    """A vote rule. Proposed by extraction, then confirmed or edited by an officer."""

    VOTE = "vote"
    QUORUM = "quorum"
    KIND_CHOICES = [(VOTE, "Vote rule"), (QUORUM, "Quorum rule")]

    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    STATUS_CHOICES = [(PROPOSED, "Proposed"), (CONFIRMED, "Confirmed"), (REJECTED, "Rejected")]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="rules")
    bylaws = models.ForeignKey(BylawsDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="rules")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=VOTE)
    decision = models.CharField(max_length=300)
    who_votes = models.CharField(max_length=300, blank=True)
    section = models.CharField(max_length=100, blank=True)
    conditions = models.CharField(max_length=500, blank=True)
    secret_ballot_required = models.BooleanField(default=False)

    # Exact bylaw text the rule came from, shown to the officer next to the rule.
    quoted_text = models.TextField(blank=True)
    quote_found_in_bylaws = models.BooleanField(default=False)

    # What the bylaws said, as written. Kept for the record.
    threshold_as_written = models.CharField(max_length=200, blank=True)
    denominator_as_written = models.CharField(max_length=200, blank=True)

    threshold_numerator = models.PositiveIntegerField(default=1)
    threshold_denominator = models.PositiveIntegerField(default=2)
    threshold_comparison = models.CharField(
        max_length=20, choices=counting.COMPARISON_CHOICES, default=counting.MORE_THAN
    )

    # Blank until an officer picks it. A rule cannot be confirmed without it.
    denominator = models.CharField(max_length=20, choices=counting.DENOMINATOR_CHOICES, blank=True)

    quorum_kind = models.CharField(max_length=20, choices=counting.QUORUM_CHOICES, default=counting.QUORUM_NONE)
    quorum_numerator = models.PositiveIntegerField(default=1)
    quorum_denominator = models.PositiveIntegerField(default=2)
    quorum_comparison = models.CharField(max_length=20, choices=counting.COMPARISON_CHOICES, default=counting.MORE_THAN)
    quorum_count = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PROPOSED)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.decision

    def threshold(self) -> counting.Threshold:
        return counting.Threshold(self.threshold_numerator, self.threshold_denominator, self.threshold_comparison)

    def quorum(self) -> counting.Quorum:
        return counting.Quorum(
            kind=self.quorum_kind,
            numerator=self.quorum_numerator,
            denominator=self.quorum_denominator,
            comparison=self.quorum_comparison,
            count=self.quorum_count,
        )

    @property
    def is_confirmed(self) -> bool:
        return self.status == self.CONFIRMED

    @property
    def is_quorum(self) -> bool:
        return self.kind == self.QUORUM

    def threshold_label(self) -> str:
        for name, preset in counting.THRESHOLD_PRESETS.items():
            if preset == (self.threshold_numerator, self.threshold_denominator, self.threshold_comparison):
                return counting.PRESET_LABELS[name]
        comparison = dict(counting.COMPARISON_CHOICES)[self.threshold_comparison].lower()
        return f"{comparison} {self.threshold_numerator}/{self.threshold_denominator}"


class Vote(models.Model):
    """One motion put to a vote during a meeting, under one confirmed rule."""

    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    STATUS_CHOICES = [(DRAFT, "Draft"), (OPEN, "Open"), (CLOSED, "Closed")]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="votes")
    rule = models.ForeignKey(Rule, on_delete=models.PROTECT, related_name="votes")
    motion = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=DRAFT)

    # Snapshots taken by the officer when the vote opens.
    eligible_members = models.ManyToManyField(Member, related_name="eligible_votes", blank=True)
    present_members = models.ManyToManyField(Member, related_name="present_votes", blank=True)

    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    opened_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    # Result, stored at close so the record does not change if the rule is edited later.
    result_passed = models.BooleanField(null=True, blank=True)
    result_reason = models.CharField(max_length=300, blank=True)
    result_yes = models.PositiveIntegerField(default=0)
    result_no = models.PositiveIntegerField(default=0)
    result_abstain = models.PositiveIntegerField(default=0)
    result_present = models.PositiveIntegerField(default=0)
    result_eligible = models.PositiveIntegerField(default=0)
    result_denominator_label = models.CharField(max_length=100, blank=True)
    result_denominator_value = models.PositiveIntegerField(default=0)
    result_yes_needed = models.PositiveIntegerField(default=0)
    result_quorum_met = models.BooleanField(null=True, blank=True)

    def __str__(self):
        return self.motion[:80]

    def can_vote(self, member: Member) -> bool:
        """Only members marked eligible and present may vote, and only while the vote is open."""
        if self.status != self.OPEN:
            return False
        return (
            self.eligible_members.filter(pk=member.pk).exists()
            and self.present_members.filter(pk=member.pk).exists()
        )

    def has_voted(self, member: Member) -> bool:
        return self.voter_records.filter(member=member).exists()


class VoterRecord(models.Model):
    """Who voted. Public. Never holds the choice."""

    vote = models.ForeignKey(Vote, on_delete=models.CASCADE, related_name="voter_records")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="voter_records")
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["vote", "member"], name="one_vote_per_member"),
        ]


class Ballot(models.Model):
    """How someone voted. Holds no member, no timestamp and no sequential id."""

    YES = "yes"
    NO = "no"
    ABSTAIN = "abstain"
    CHOICES = [(YES, "Yes"), (NO, "No"), (ABSTAIN, "Abstain")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    vote = models.ForeignKey(Vote, on_delete=models.CASCADE, related_name="ballots")
    choice = models.CharField(max_length=10, choices=CHOICES)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class SignInLink(models.Model):
    """One-time emailed sign-in link. Only a hash of the token is stored."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="signin_links")
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, member: Member) -> str:
        """Create a link and return the raw token for the email. The raw token is not saved."""
        raw = secrets.token_urlsafe(32)
        minutes = getattr(settings, "CUSANE_SIGNIN_LINK_MINUTES", 15)
        cls.objects.create(
            member=member,
            token_hash=_hash_token(raw),
            expires_at=timezone.now() + timedelta(minutes=minutes),
        )
        return raw

    @classmethod
    def redeem(cls, raw: str):
        """Return the member for a valid, unused, unexpired token, and mark it used. Otherwise None."""
        link = cls.objects.filter(token_hash=_hash_token(raw)).select_related("member").first()
        if link is None or link.used_at is not None or link.expires_at < timezone.now():
            return None
        link.used_at = timezone.now()
        link.save(update_fields=["used_at"])
        return link.member
