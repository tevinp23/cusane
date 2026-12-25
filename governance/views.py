from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from . import extraction, services
from .forms import BallotForm, BylawsUploadForm, MemberAddForm, RosterUploadForm, RuleConfirmForm, SignInForm, VoteCreateForm
from .models import BylawsDocument, Member, Organization, Rule, SignInLink, Vote

MEMBER_SESSION_KEY = "cusane_member_id"


def _officer_org(request, org_id) -> Organization:
    """Return the org only when the signed-in user is one of its officers."""
    org = get_object_or_404(Organization, pk=org_id)
    if not org.officers.filter(pk=request.user.pk).exists():
        raise Http404("Not found.")
    return org


def _session_member(request):
    member_id = request.session.get(MEMBER_SESSION_KEY)
    if not member_id:
        return None
    return Member.objects.filter(pk=member_id).first()


def home(request):
    return render(request, "governance/home.html")


# Officer screens.


@login_required
def officer_dashboard(request):
    orgs = request.user.organizations.all()
    return render(request, "governance/officer_dashboard.html", {"orgs": orgs})


@login_required
def org_detail(request, org_id):
    org = _officer_org(request, org_id)
    return render(
        request,
        "governance/org_detail.html",
        {
            "org": org,
            "bylaws": org.bylaws.order_by("-uploaded_at"),
            "rules": org.rules.exclude(status=Rule.REJECTED).filter(kind=Rule.VOTE).order_by("status", "decision"),
            "quorum_rules": org.rules.exclude(status=Rule.REJECTED).filter(kind=Rule.QUORUM).order_by("status", "decision"),
            "votes": org.votes.order_by("-pk"),
            "member_count": org.members.count(),
            "standing_count": org.members.filter(good_standing=True).count(),
        },
    )


@login_required
def bylaws_upload(request, org_id):
    org = _officer_org(request, org_id)
    form = BylawsUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["pdf"]
        data = upload.read()
        upload.seek(0)
        doc = BylawsDocument.objects.create(organization=org, title=form.cleaned_data["title"], pdf=upload, uploaded_by=request.user)
        try:
            doc.extracted_text = extraction.pdf_to_text(data)
            doc.save(update_fields=["extracted_text"])
            proposals = extraction.propose_rules(doc.extracted_text)
            rules = services.save_proposed_rules(doc, proposals)
            messages.success(request, f"{len(rules)} vote rules proposed. Confirm each one before use.")
        except Exception as exc:  # Any failure is shown to the officer and kept on the document.
            doc.extraction_error = str(exc)[:2000]
            doc.save(update_fields=["extraction_error"])
            messages.error(request, f"Rule extraction failed: {exc}")
        return redirect("org_detail", org_id=org.pk)
    return render(request, "governance/bylaws_upload.html", {"org": org, "form": form})


@login_required
def rule_confirm(request, org_id, rule_id):
    org = _officer_org(request, org_id)
    rule = get_object_or_404(Rule, pk=rule_id, organization=org)
    quorum_rules = org.rules.filter(kind=Rule.QUORUM, status=Rule.CONFIRMED)
    if request.method == "POST" and "reject" in request.POST:
        rule.status = Rule.REJECTED
        rule.save(update_fields=["status"])
        messages.info(request, "Rule rejected.")
        return redirect("org_detail", org_id=org.pk)
    if request.method == "POST" and request.POST.get("apply_quorum", "").isdigit():
        quorum_rule = get_object_or_404(Rule, pk=int(request.POST["apply_quorum"]), organization=org)
        try:
            services.apply_quorum_rule(rule, quorum_rule)
            messages.success(request, f"Quorum set from {quorum_rule.decision}. Check the rule and confirm it.")
        except services.VotingError as exc:
            messages.error(request, str(exc))
        return redirect("rule_confirm", org_id=org.pk, rule_id=rule.pk)
    form = RuleConfirmForm(request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid():
        form.save()
        try:
            services.confirm_rule(rule, request.user)
            messages.success(request, "Rule confirmed.")
            return redirect("org_detail", org_id=org.pk)
        except services.VotingError as exc:
            messages.error(request, str(exc))
    return render(
        request,
        "governance/rule_confirm.html",
        {"org": org, "rule": rule, "form": form, "quorum_rules": [] if rule.is_quorum else quorum_rules},
    )


@login_required
def roster_upload(request, org_id):
    org = _officer_org(request, org_id)
    form = RosterUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            text = form.cleaned_data["roster"].read().decode("utf-8-sig")
            added, existing = services.import_roster(org, text)
            messages.success(request, f"{added} members added, {existing} already on the roster.")
            return redirect("member_standing", org_id=org.pk)
        except (UnicodeDecodeError, services.VotingError) as exc:
            messages.error(request, f"Roster not imported: {exc}")
    return render(request, "governance/roster_upload.html", {"org": org, "form": form})


@login_required
def member_standing(request, org_id):
    org = _officer_org(request, org_id)
    add_form = MemberAddForm(request.POST if "add_member" in request.POST else None)
    if request.method == "POST" and "add_member" in request.POST:
        if add_form.is_valid():
            email = add_form.cleaned_data["email"].strip().lower()
            _, created = Member.objects.get_or_create(
                organization=org, email=email, defaults={"name": add_form.cleaned_data["name"].strip()}
            )
            messages.success(request, "Member added." if created else "That email is already on the roster.")
            return redirect("member_standing", org_id=org.pk)
    elif request.method == "POST":
        ids = {int(i) for i in request.POST.getlist("good_standing") if i.isdigit()}
        services.set_good_standing(org, ids, request.user)
        messages.success(request, "Good standing saved.")
        return redirect("org_detail", org_id=org.pk)
    return render(
        request, "governance/member_standing.html", {"org": org, "members": org.members.all(), "add_form": add_form}
    )


@login_required
def vote_create(request, org_id):
    org = _officer_org(request, org_id)
    form = VoteCreateForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        vote = form.save(commit=False)
        vote.organization = org
        vote.save()
        return redirect("vote_open", org_id=org.pk, vote_id=vote.pk)
    return render(request, "governance/vote_create.html", {"org": org, "form": form})


@login_required
def vote_open(request, org_id, vote_id):
    org = _officer_org(request, org_id)
    vote = get_object_or_404(Vote, pk=vote_id, organization=org)
    eligible = org.members.filter(good_standing=True)
    if request.method == "POST":
        ids = {int(i) for i in request.POST.getlist("present") if i.isdigit()}
        try:
            services.open_vote(vote, ids, request.user)
            messages.success(request, "Vote is open. Members can vote on their phones now.")
            return redirect("vote_manage", org_id=org.pk, vote_id=vote.pk)
        except services.VotingError as exc:
            messages.error(request, str(exc))
    return render(request, "governance/vote_open.html", {"org": org, "vote": vote, "eligible": eligible})


@login_required
def vote_manage(request, org_id, vote_id):
    org = _officer_org(request, org_id)
    vote = get_object_or_404(Vote, pk=vote_id, organization=org)
    vote_url = request.build_absolute_uri(reverse("member_vote", args=[vote.pk]))
    return render(
        request,
        "governance/vote_manage.html",
        {
            "org": org,
            "vote": vote,
            "voted": vote.voter_records.count(),
            "present": vote.present_members.count(),
            "vote_url": vote_url,
        },
    )


@login_required
@require_POST
def vote_close(request, org_id, vote_id):
    org = _officer_org(request, org_id)
    vote = get_object_or_404(Vote, pk=vote_id, organization=org)
    try:
        services.close_vote(vote)
    except services.VotingError as exc:
        messages.error(request, str(exc))
    return redirect("vote_result", vote_id=vote.pk)


# Member screens.


def member_signin(request):
    form = SignInForm(request.POST or None)
    sent = False
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        next_url = request.POST.get("next", "")
        # Same reply whether or not the email is on a roster, so the form does not reveal membership.
        for member in Member.objects.filter(email=email):
            token = SignInLink.issue(member)
            link = request.build_absolute_uri(reverse("member_signin_link", args=[token]))
            if next_url.startswith("/") and not next_url.startswith("//"):
                link += "?" + urlencode({"next": next_url})
            send_mail(
                subject=f"Your Cusane sign-in link for {member.organization.name}",
                message=f"Open this link to sign in. It works once and expires soon.\n\n{link}\n",
                from_email=None,
                recipient_list=[member.email],
            )
        sent = True
    return render(request, "governance/member_signin.html", {"form": form, "sent": sent, "next": request.GET.get("next", "")})


def member_signin_link(request, token):
    member = SignInLink.redeem(token)
    if member is None:
        messages.error(request, "That sign-in link has expired or was already used. Ask for a new one.")
        return redirect("member_signin")
    request.session.cycle_key()
    request.session[MEMBER_SESSION_KEY] = member.pk
    next_url = request.GET.get("next", "")
    if next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect("home")


def member_vote(request, vote_id):
    vote = get_object_or_404(Vote, pk=vote_id)
    member = _session_member(request)
    if member is None or member.organization_id != vote.organization_id:
        return redirect(reverse("member_signin") + "?" + urlencode({"next": reverse("member_vote", args=[vote.pk])}))
    if vote.has_voted(member):
        return render(request, "governance/member_voted.html", {"vote": vote})
    if not vote.can_vote(member):
        return render(request, "governance/member_blocked.html", {"vote": vote})
    form = BallotForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.cast_ballot(vote, member, form.cleaned_data["choice"])
            return render(request, "governance/member_voted.html", {"vote": vote})
        except services.VotingError as exc:
            messages.error(request, str(exc))
    return render(request, "governance/member_vote.html", {"vote": vote, "form": form, "member": member})


def vote_result(request, vote_id):
    """Public record: the count, the rule applied and who voted. Never how anyone voted."""
    vote = get_object_or_404(Vote, pk=vote_id)
    voters = vote.voter_records.select_related("member").order_by("member__name")
    return render(
        request,
        "governance/vote_result.html",
        {"vote": vote, "voters": voters, "minutes": services.minutes_text(vote)},
    )
