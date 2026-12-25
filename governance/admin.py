from django.contrib import admin

from .models import BylawsDocument, Member, Organization, Rule, Vote, VoterRecord


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ["name", "created_at"]
    filter_horizontal = ["officers"]


@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "organization", "good_standing"]
    list_filter = ["organization", "good_standing"]
    search_fields = ["name", "email"]


@admin.register(BylawsDocument)
class BylawsDocumentAdmin(admin.ModelAdmin):
    list_display = ["title", "organization", "uploaded_at"]


@admin.register(Rule)
class RuleAdmin(admin.ModelAdmin):
    list_display = ["decision", "organization", "status", "denominator"]
    list_filter = ["organization", "status"]


@admin.register(Vote)
class VoteAdmin(admin.ModelAdmin):
    list_display = ["motion", "organization", "status", "result_passed"]
    list_filter = ["organization", "status"]


@admin.register(VoterRecord)
class VoterRecordAdmin(admin.ModelAdmin):
    list_display = ["vote", "member", "recorded_at"]


# Ballot is left out of the admin on purpose, to keep choices out of routine screens.
