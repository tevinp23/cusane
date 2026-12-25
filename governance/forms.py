from django import forms
from django.conf import settings

from . import counting
from .models import Rule, Vote


class BylawsUploadForm(forms.Form):
    title = forms.CharField(max_length=200)
    pdf = forms.FileField(help_text="PDF with a text layer. Scanned images need OCR first.")

    def clean_pdf(self):
        f = self.cleaned_data["pdf"]
        if not f.name.lower().endswith(".pdf"):
            raise forms.ValidationError("Upload a PDF file.")
        if f.size > settings.CUSANE_MAX_BYLAWS_BYTES:
            raise forms.ValidationError("The file is too large.")
        return f


class RosterUploadForm(forms.Form):
    roster = forms.FileField(help_text="CSV with a header row: name,email")


PRESET_CHOICES = [(name, counting.PRESET_LABELS[name]) for name in counting.THRESHOLD_PRESETS] + [
    ("custom", "Other (use the numbers below)")
]


def preset_for(rule) -> str:
    for name, preset in counting.THRESHOLD_PRESETS.items():
        if preset == (rule.threshold_numerator, rule.threshold_denominator, rule.threshold_comparison):
            return name
    return "custom"


class RuleConfirmForm(forms.ModelForm):
    threshold_preset = forms.ChoiceField(
        choices=PRESET_CHOICES,
        label="Threshold",
        help_text="Pick Other for anything else, then set the numbers below.",
    )
    denominator = forms.ChoiceField(
        choices=[("", "Pick one")] + counting.DENOMINATOR_CHOICES,
        label="Counted out of",
        help_text="Required. The bylaws often leave this out, so the officer decides.",
    )

    class Meta:
        model = Rule
        fields = [
            "decision",
            "who_votes",
            "section",
            "conditions",
            "threshold_preset",
            "threshold_numerator",
            "threshold_denominator",
            "threshold_comparison",
            "denominator",
            "quorum_kind",
            "quorum_numerator",
            "quorum_denominator",
            "quorum_comparison",
            "quorum_count",
        ]
        labels = {
            "threshold_numerator": "Threshold top number",
            "threshold_denominator": "Threshold bottom number",
            "threshold_comparison": "Yes share must be",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["threshold_preset"].initial = preset_for(self.instance)
        if self.instance.is_quorum:
            # A quorum is a share of all members in good standing. No separate denominator or quorum.
            del self.fields["denominator"]
            for name in ["quorum_kind", "quorum_numerator", "quorum_denominator", "quorum_comparison", "quorum_count"]:
                del self.fields[name]
            self.fields["threshold_preset"].label = "Share of members needed"

    def clean(self):
        data = super().clean()
        preset = data.get("threshold_preset")
        if preset in counting.THRESHOLD_PRESETS:
            num, den, comparison = counting.THRESHOLD_PRESETS[preset]
            data["threshold_numerator"], data["threshold_denominator"], data["threshold_comparison"] = num, den, comparison
            self.instance.threshold_numerator = num
            self.instance.threshold_denominator = den
            self.instance.threshold_comparison = comparison
        if self.instance.is_quorum:
            data["denominator"] = counting.ALL_ELIGIBLE
            self.instance.denominator = counting.ALL_ELIGIBLE
        try:
            counting.Threshold(
                data.get("threshold_numerator") or 0,
                data.get("threshold_denominator") or 0,
                data.get("threshold_comparison") or counting.AT_LEAST,
            )
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc
        if data.get("quorum_kind") == counting.QUORUM_FRACTION:
            try:
                counting.Threshold(
                    data.get("quorum_numerator") or 0,
                    data.get("quorum_denominator") or 0,
                    data.get("quorum_comparison") or counting.AT_LEAST,
                )
            except ValueError as exc:
                raise forms.ValidationError(f"Quorum: {exc}") from exc
        return data


class VoteCreateForm(forms.ModelForm):
    class Meta:
        model = Vote
        fields = ["rule", "motion"]

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rule"].queryset = Rule.objects.filter(
            organization=organization, status=Rule.CONFIRMED, kind=Rule.VOTE
        )


class MemberAddForm(forms.Form):
    name = forms.CharField(max_length=200)
    email = forms.EmailField()


class SignInForm(forms.Form):
    email = forms.EmailField()


class BallotForm(forms.Form):
    choice = forms.ChoiceField(choices=[("yes", "Yes"), ("no", "No"), ("abstain", "Abstain")], widget=forms.RadioSelect)
