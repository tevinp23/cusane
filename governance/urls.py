from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("officer/", views.officer_dashboard, name="officer_dashboard"),
    path("officer/org/<int:org_id>/", views.org_detail, name="org_detail"),
    path("officer/org/<int:org_id>/bylaws/upload/", views.bylaws_upload, name="bylaws_upload"),
    path("officer/org/<int:org_id>/rules/<int:rule_id>/", views.rule_confirm, name="rule_confirm"),
    path("officer/org/<int:org_id>/roster/upload/", views.roster_upload, name="roster_upload"),
    path("officer/org/<int:org_id>/standing/", views.member_standing, name="member_standing"),
    path("officer/org/<int:org_id>/votes/new/", views.vote_create, name="vote_create"),
    path("officer/org/<int:org_id>/votes/<int:vote_id>/open/", views.vote_open, name="vote_open"),
    path("officer/org/<int:org_id>/votes/<int:vote_id>/", views.vote_manage, name="vote_manage"),
    path("officer/org/<int:org_id>/votes/<int:vote_id>/close/", views.vote_close, name="vote_close"),
    path("signin/", views.member_signin, name="member_signin"),
    path("signin/<str:token>/", views.member_signin_link, name="member_signin_link"),
    path("vote/<int:vote_id>/", views.member_vote, name="member_vote"),
    path("vote/<int:vote_id>/result/", views.vote_result, name="vote_result"),
]
