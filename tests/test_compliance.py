from adpipe.compliance import check
from adpipe.models import AdScript, ComplianceRules, Scene

RULES = ComplianceRules(
    banned_phrases=["cure", "guaranteed results"],
    require_disclaimer_if=["save", "%"],
    default_disclaimer="Terms apply.",
    max_duration_seconds=30,
    max_words_per_scene=10,
)


def make(**kw):
    base = dict(id="t1", approved=True, scenes=[Scene(voiceover="Hello there")], cta="Buy")
    base.update(kw)
    return AdScript(**base)


def test_clean_script_passes():
    assert check(make(), RULES).ok


def test_unapproved_is_blocked():
    rep = check(make(approved=False), RULES)
    assert not rep.ok and "approved" in rep.errors[0]


def test_banned_phrase_whole_word_only():
    assert not check(make(scenes=[Scene(voiceover="A cure for boredom")]), RULES).ok
    assert check(make(scenes=[Scene(voiceover="Keep it secure")]), RULES).ok


def test_banned_phrase_in_headline_or_cta():
    assert not check(make(scenes=[Scene(voiceover="Hi", headline="Guaranteed results")]), RULES).ok
    assert not check(make(cta="Find the cure"), RULES).ok


def test_default_disclaimer_added_for_triggers():
    rep = check(make(scenes=[Scene(voiceover="Get 20% off")]), RULES)
    assert rep.ok and rep.disclaimer == "Terms apply." and rep.warnings


def test_own_disclaimer_kept():
    rep = check(make(scenes=[Scene(voiceover="Save now")], disclaimer="Mine."), RULES)
    assert rep.disclaimer == "Mine." and not rep.warnings


def test_missing_cta_and_long_scene():
    rep = check(make(cta=None, scenes=[Scene(voiceover=" ".join(["word"] * 11))]), RULES)
    assert len(rep.errors) == 2


def test_duration_limits():
    assert not check(make(), RULES, estimated_seconds=31).ok
    assert not check(make(), RULES, estimated_seconds=2).ok
    assert check(make(), RULES, estimated_seconds=15).ok
