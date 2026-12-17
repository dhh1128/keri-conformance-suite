"""Spec drift (this.i 0ty3r0qr and its children 28skqjhx, 72fwsj2d): finding release tags newer
than a pin, and diffing the keyword sentences of a pinned text against another text of the same
spec. None of these tests touches the network or a real git repository; git and the raw-file
fetch are replaced with fakes."""

import dataclasses
import io
import pathlib
import subprocess
import sys
import urllib.error

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import clause_coverage as cc
from generators.spec_tables import spec_drift as sd
from generators.spec_tables import spec_source

OLD = """# Spec

## Signatures

A validator MUST verify every controller signature before it accepts an event.
A validator MUST verify every controller signature before it accepts an event.
A witness SHOULD keep a copy of each receipt it makes.

## Witnesses

A controller MAY name any number of witnesses in an inception event.
A validator MUST refuse a witness threshold larger than the witness list.

## Delegation

A delegator MUST anchor the delegated event in its own KEL.
"""

NEW = """# Spec

## Signatures

A validator MUST verify every controller signature before it accepts an event.
A validator MUST verify every controller signature before it accepts an event.
A witness MAY keep a copy of each receipt it makes.

## Witnesses

A validator MUST refuse a witness threshold larger than the witness list.

## Delegation

A controller MAY name any number of witnesses in an inception event.
A delegate MUST NOT rotate before its delegator anchors the rotation.
"""


def sentences(text):
    return cc.keyword_sentences(text)


def classified(old=OLD, new=NEW, **kw):
    return sd.classify(sentences(old), sentences(new), **kw)


# --- Classifying sentences ----------------------------------------------------------------------


def test_identical_texts_are_all_unchanged():
    drift = classified(OLD, OLD)
    assert len(drift.unchanged) == len(sentences(OLD))
    assert not (drift.moved or drift.changed or drift.added or drift.removed)


def test_a_repeated_sentence_is_matched_occurrence_by_occurrence():
    drift = classified()
    repeated = [o for o, n in drift.unchanged if o.text.startswith("A validator MUST verify")]
    assert len(repeated) == 2


def test_a_sentence_under_another_heading_is_moved():
    drift = classified()
    assert [(sd.section_text(o), sd.section_text(n)) for o, n in drift.moved] == [
        ("Witnesses", "Delegation")]


def test_a_reworded_sentence_in_its_section_is_changed_with_both_levels():
    drift = classified()
    [(o, n, ratio)] = drift.changed
    assert o.text == "A witness SHOULD keep a copy of each receipt it makes."
    assert n.text == "A witness MAY keep a copy of each receipt it makes."
    assert (o.level, n.level) == ("SHOULD", "MAY")
    assert sd.SAME_SECTION <= ratio < 1


def test_a_sentence_with_no_counterpart_is_added_or_removed():
    drift = classified()
    assert [s.text for s in drift.added] == [
        "A delegate MUST NOT rotate before its delegator anchors the rotation."]
    assert [s.text for s in drift.removed] == [
        "A delegator MUST anchor the delegated event in its own KEL."]


def test_a_rewording_below_the_threshold_is_a_removal_and_an_addition():
    old = "## A\n\nA parser MUST refuse a counter it cannot size.\n"
    new = "## A\n\nAn encoder SHOULD prefer the shortest code for every primitive.\n"
    drift = classified(old, new)
    assert not drift.changed
    assert len(drift.added) == len(drift.removed) == 1


def test_a_close_rewording_under_another_heading_is_changed():
    old = "## A\n\nA parser MUST refuse a counter that it cannot size at all.\n"
    new = "## B\n\nA parser MUST refuse a counter that it cannot size.\n"
    [(o, n, ratio)] = classified(old, new).changed
    assert (sd.section_text(o), sd.section_text(n)) == ("A", "B")
    assert ratio >= sd.CROSS_SECTION


def test_a_loose_rewording_under_another_heading_is_not_changed():
    old = "## A\n\nA parser MUST refuse a counter that it cannot size.\n"
    new = "## B\n\nA parser MUST refuse a counter whose size it does not know yet.\n"
    drift = classified(old, new)
    assert not drift.changed
    assert len(drift.added) == len(drift.removed) == 1


def test_the_closest_pair_wins_when_two_rewordings_compete():
    old = "## A\n\nA parser MUST refuse a counter it cannot size.\n"
    new = ("## A\n\nA parser MUST refuse any counter it cannot size.\n"
           "A parser MUST refuse a counter it cannot size or read at all.\n")
    [(_o, n, _)] = classified(old, new).changed
    assert n.text == "A parser MUST refuse any counter it cannot size."


def test_a_sentence_before_any_heading_has_no_section():
    drift = classified("A parser MUST refuse it.\n", "A parser MUST refuse it.\n")
    [(o, _)] = drift.unchanged
    assert sd.section_text(o) is None


# --- Quotes the cases cite ----------------------------------------------------------------------


def case(case_id, *assertions, status="active"):
    return {"id": case_id, "status": status, "assertions": list(assertions)}


def clause(quote, section, commit="c0", spec="keri"):
    return {"spec": spec, "commit": commit, "quote": quote, "section": section}


QUOTE = "A delegator MUST anchor the delegated event in its own KEL."


def test_a_quote_present_once_under_its_heading_resolves():
    cases = [case("KERI-0001", {"id": "a1", "clause": clause(
        "A validator MUST refuse a witness threshold", "Witnesses"),
        "inferred_from": {"quote": "A delegate MUST NOT rotate", "line": 15}})]
    assert sd.unresolved_quotes(cases, "keri", "c0", NEW) == []


def test_a_quote_that_is_gone_is_listed_with_its_cases():
    cases = [case("KERI-0002", {"id": "a1", "clause": clause(QUOTE, "Delegation")}),
             case("KERI-0001", {"id": "a1", "clause": clause(QUOTE, "Delegation")},
                  {"id": "a2", "clause": clause(QUOTE, "Delegation")})]
    [u] = sd.unresolved_quotes(cases, "keri", "c0", NEW)
    assert (u.quote, u.section, u.problem, u.cases) == (
        QUOTE, "Delegation", "not found", ("KERI-0001", "KERI-0002"))


def test_a_quote_that_now_appears_twice_is_listed():
    quote = "A validator MUST verify every controller signature"
    [u] = sd.unresolved_quotes([case("KERI-0001", {"id": "a1", "clause": clause(
        quote, "Signatures")})], "keri", "c0", NEW)
    assert u.problem.startswith("found more than once")


def test_a_quote_under_another_heading_is_listed():
    quote = "A controller MAY name any number of witnesses"
    [u] = sd.unresolved_quotes([case("KERI-0001", {"id": "a1", "clause": clause(
        quote, "Witnesses")})], "keri", "c0", NEW)
    assert u.problem == "now under the heading 'Delegation'"


def test_a_quote_before_any_heading_is_listed_as_under_none():
    [u] = sd.unresolved_quotes([case("KERI-0001", {"id": "a1", "clause": clause(
        "A parser MUST refuse it.", "Witnesses")})], "keri", "c0",
        "A parser MUST refuse it.\n\n## Witnesses\n")
    assert u.problem == "now under no heading"


def test_an_inference_under_another_heading_is_listed():
    a = {"id": "a1", "clause": clause(QUOTE, "Delegation"),
         "inferred_from": {"quote": QUOTE, "line": 1, "section": "Witnesses"}}
    found = sd.unresolved_quotes([case("KERI-0009", a)], "keri", "c0", OLD)
    assert [(u.cited_as, u.problem) for u in found] == [
        ("inference", "now under the heading 'Delegation'")]


def test_inferences_and_bases_are_checked_and_other_texts_are_not():
    cases = [case("KERI-0001",
                  {"id": "a1", "clause": clause("A validator MUST refuse a witness threshold",
                                                "Witnesses"),
                   "inferred_from": {"quote": QUOTE, "line": 9}},
                  {"id": "a2", "basis": clause("A witness SHOULD keep a copy", "Signatures")},
                  {"id": "a3", "basis": "practice, stated in prose"},
                  {"id": "a4", "clause": clause(QUOTE, "Delegation", spec="cesr")},
                  {"id": "a5", "clause": clause(QUOTE, "Delegation", commit="c9")},
                  {"id": "a6"})]
    found = sd.unresolved_quotes(cases, "keri", "c0", NEW)
    assert [(u.quote, u.section, u.cited_as) for u in found] == [
        (QUOTE, None, "inference"), ("A witness SHOULD keep a copy", "Signatures", "basis")]


# --- The report ---------------------------------------------------------------------------------


def text_record(ref, commit, body):
    pin = dataclasses.replace(spec_source.KERI, tag=ref, commit=commit,
                              sha256=spec_source.sha256(body))
    return sd.Text(pin, body)


def test_the_report_names_both_texts_and_counts_each_class():
    entries = {
        "A witness SHOULD keep a copy of each receipt it makes.": {
            "scope": "validator", "security": False, "note": "a | note"},
        "A delegator MUST anchor the delegated event in its own KEL.": {
            "scope": "out-of-scope", "security": True},
        "A controller MAY name any number of witnesses in an inception event.": {
            "scope": "validator", "security": False},
        "A validator MUST refuse a witness threshold larger than the witness list.": [
            {"scope": "validator", "security": True}],
    }
    base, compared = text_record("v1.0.1", "a" * 40, OLD), text_record("v1.1", "b" * 40, NEW)
    drift = sd.classify(sentences(OLD), sentences(NEW))
    unresolved = [sd.Unresolved(QUOTE, "Delegation", "clause", "not found", ("KERI-0001",))]
    report = sd.render(base, compared, drift, entries, unresolved)
    assert report.startswith("# Drift of the KERI specification from v1.0.1 to v1.1\n")
    assert f"`{'a' * 40}`" in report and f"`{'b' * 40}`" in report
    assert "| unchanged | 3 | 0 | 0 | 3 |" in report
    assert "| moved | 0 | 0 | 1 | 1 |" in report
    assert "| changed | 0 | 1 | 0 | 1 |" in report
    assert "| added | 1 | 0 | 0 | 1 |" in report
    assert "| removed | 1 | 0 | 0 | 1 |" in report
    # The two repeated sentences have no triage in either text, and the added one has none for
    # its new text. The changed sentence is now a MAY, a permission, which is not counted.
    assert ("3 obligations (MUST and SHOULD sentences) of the compared text have no triage, 1 of "
            "them changed or added by this drift.") in report
    assert "SHOULD to MAY" in report
    assert "Old triage, as a hint only: scope validator, not security-bearing; a | note." in report
    assert "triage retired for the compared text: scope out-of-scope, security-bearing" in report
    assert "> A delegate MUST NOT rotate before its delegator anchors the rotation." in report
    assert "## Cited quotes that do not resolve" in report and "KERI-0001" in report


def test_a_moved_sentence_whose_triage_names_its_section_is_flagged():
    old = "## A\n\nA parser MUST refuse it.\n\n## B\n\nA parser MUST refuse it.\n"
    new = "## A\n\nA parser MUST refuse it.\n\n## C\n\nA parser MUST refuse it.\n"
    entries = {"A parser MUST refuse it.": [
        {"scope": "validator", "security": False, "section": "A"},
        {"scope": "validator", "security": False, "section": "B"}]}
    report = sd.render(text_record("v1", "a" * 40, old), text_record("v2", "b" * 40, new),
                       sd.classify(sentences(old), sentences(new)), entries, [])
    assert "Its triage names a section, so it needs correcting." in report
    assert "## Cited quotes that do not resolve" not in report


def test_sentences_with_no_triage_or_a_mismatched_one_render_without_a_hint():
    old = ("A parser MUST refuse a counter that it cannot size at all.\n\n## A\n\n"
           "A parser MUST drop a frame it cannot parse.\n")
    new = "A parser MUST refuse a counter that it cannot size.\n\n## A\n"
    entries = {"A parser MUST drop a frame it cannot parse.": [
        {"scope": "untestable", "security": False, "reason": "no observable", "section": "B"}]}
    report = sd.render(text_record("v1", "a" * 40, old), text_record("v2", "b" * 40, new),
                       sd.classify(sentences(old), sentences(new)), entries, [
                           sd.Unresolved("A parser MUST drop", None, "inference", "not found",
                                         ("KERI-0003",))])
    assert "From line 1, before any heading to line 1, before any heading, MUST," in report
    assert "Old triage" not in report
    # The judgment names a section the sentence is not under, so the coverage tool would not
    # apply it, and the report does not either.
    assert "The triage retired" not in report
    assert "Cited as inference: not found. Cases: KERI-0003." in report


def test_triage_is_applied_by_section_and_occurrence_and_what_would_be_refused_is_listed():
    old = "## A\n\nA parser MUST refuse it.\n"
    new = ("## A\n\nA parser MUST refuse it.\n\n## B\n\nA parser MUST refuse it.\n\n"
           "A parser MUST drop it.\n")
    entries = {"A parser MUST refuse it.": {"scope": "validator", "security": False},
               "A parser MUST drop it.": [{"scope": "validator", "security": False},
                                          {"scope": "validator", "security": True}]}
    report = sd.render(text_record("v1", "a" * 40, old), text_record("v2", "b" * 40, new),
                       sd.classify(sentences(old), sentences(new)), entries, [])
    # The one judgment of the repeated sentence names no section, so neither occurrence is
    # judged in the compared text; the twice-judged sentence still counts as judged.
    assert "2 obligations (MUST and SHOULD sentences) of the compared text have no triage" in report
    assert "## Triage the compared text would refuse" in report
    assert "occurs more than once in a pinned keri text, so its entry needs a section" in report
    assert "Two triage entries for 'A parser MUST drop it.' judge the occurrence on line 9." in report


def test_a_removed_sentence_with_no_triage_retires_nothing():
    report = sd.render(text_record("v1", "a" * 40, "## A\n\nA parser MUST refuse it.\n"),
                       text_record("v2", "b" * 40, "## A\n"),
                       sd.classify(sentences("## A\n\nA parser MUST refuse it.\n"), []), {}, [])
    assert "From line 3, under 'A', MUST.\n" in report


def test_a_report_of_identical_texts_says_so():
    record = text_record("v1", "a" * 40, OLD)
    report = sd.render(record, record, sd.classify(sentences(OLD), sentences(OLD)), {}, [])
    assert "The two texts have the same keyword sentences." in report
    assert "## Changed sentences" not in report


# --- Where the compared text comes from ---------------------------------------------------------


class FakeGit:
    """Stands in for subprocess.run: answers git commands from a table."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        for prefix, answer in self.answers:
            if argv[:len(prefix)] == prefix:
                if isinstance(answer, BaseException):
                    raise answer
                code, out = answer
                return subprocess.CompletedProcess(argv, code, out, b"" if code == 0 else b"no")
        raise AssertionError(f"unexpected git call {argv}")


def fake_git(monkeypatch, *answers):
    git = FakeGit(list(answers))
    monkeypatch.setattr(sd.subprocess, "run", git)
    return git


REPO = spec_source.KERI.repo
C1, C2 = "1" * 40, "2" * 40


def ls(*pairs):
    return (0, "".join(f"{sha}\t{ref}\n" for sha, ref in pairs).encode())


def test_a_full_commit_id_is_used_as_it_is(monkeypatch):
    git = fake_git(monkeypatch)
    assert sd.resolve_remote(REPO, C1) == C1
    assert git.calls == []


def test_a_branch_resolves_to_its_commit(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls(
        (C1, "refs/heads/v1.1"), (C2, "refs/heads/feature/v1.1"))))
    assert sd.resolve_remote(REPO, "v1.1") == C1


def test_an_annotated_tag_resolves_to_the_commit_it_tags(monkeypatch):
    git = fake_git(monkeypatch, (["git", "ls-remote"], ls(
        (C2, "refs/tags/v1.1"), (C1, "refs/tags/v1.1^{}"))))
    assert sd.resolve_remote(REPO, "v1.1") == C1
    # git ls-remote prints a peeled tag only when its peeled name is asked for.
    assert git.calls == [["git", "ls-remote", REPO, "refs/heads/v1.1", "refs/tags/v1.1",
                          "refs/heads/v1.1^{}", "refs/tags/v1.1^{}"]]


def test_a_full_ref_name_means_only_itself(monkeypatch):
    git = fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    assert sd.resolve_remote(REPO, "refs/heads/v1.1") == C1
    assert git.calls[0][3:] == ["refs/heads/v1.1", "refs/heads/v1.1^{}"]


def test_an_upper_case_commit_id_is_used_in_lower_case(monkeypatch):
    fake_git(monkeypatch)
    assert sd.resolve_remote(REPO, "AB" * 20) == "ab" * 20


@pytest.mark.parametrize("ref", ["--upload-pack=x", " "])
def test_a_ref_git_would_read_as_an_option_or_an_empty_ref_is_refused(monkeypatch, tmp_path, ref):
    git = fake_git(monkeypatch)
    for resolve in (lambda: sd.resolve_remote(REPO, ref),
                    lambda: sd.local_text(spec_source.KERI, ref, tmp_path)):
        with pytest.raises(sd.DriftError) as e:
            resolve()
        assert e.value.code == sd.E_REF
    assert git.calls == []


def test_a_ref_name_that_is_not_utf8_matches_nothing(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], (0, b"%s\trefs/heads/v\xff\n" % C1.encode())))
    with pytest.raises(sd.DriftError) as e:
        sd.resolve_remote(REPO, "v1.1")
    assert e.value.code == sd.E_REF


def test_a_lightweight_tag_resolves_to_its_commit(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C2, "refs/tags/v1.1"))))
    assert sd.resolve_remote(REPO, "v1.1") == C2


def test_a_name_that_is_both_a_branch_and_a_tag_is_refused(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls(
        (C1, "refs/heads/v1.1"), (C2, "refs/tags/v1.1"))))
    with pytest.raises(sd.DriftError) as e:
        sd.resolve_remote(REPO, "v1.1")
    assert e.value.code == sd.E_REF_AMBIGUOUS


def test_a_name_that_matches_nothing_is_refused(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C2, "refs/heads/other/v1.1"))))
    with pytest.raises(sd.DriftError) as e:
        sd.resolve_remote(REPO, "v1.1")
    assert e.value.code == sd.E_REF


@pytest.mark.parametrize("answer", [(128, b""), FileNotFoundError("git"),
                                    subprocess.TimeoutExpired("git", 60)])
def test_a_git_that_fails_or_is_missing_is_a_retryable_error(monkeypatch, answer):
    fake_git(monkeypatch, (["git", "ls-remote"], answer))
    with pytest.raises(sd.DriftError) as e:
        sd.resolve_remote(REPO, "v1.1")
    assert e.value.code == sd.E_GIT


def serve(monkeypatch, payload=None, error=None):
    calls = []

    def urlopen(url, timeout):
        calls.append(url)
        if error is not None:
            raise error
        return io.BytesIO(payload)

    monkeypatch.setattr(sd.urllib.request, "urlopen", urlopen)
    return calls


def test_a_remote_text_is_fetched_at_its_commit_and_hashed(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    calls = serve(monkeypatch, NEW.encode())
    text = sd.remote_text(spec_source.KERI, "v1.1")
    assert calls == [(f"https://raw.githubusercontent.com/trustoverip/"
                     f"kswg-keri-specification/{C1}/spec/spec-body.md")]
    assert (text.pin.tag, text.pin.commit, text.text) == ("v1.1", C1, NEW)
    assert text.pin.sha256 == spec_source.sha256(NEW)


def test_a_remote_text_that_cannot_be_fetched_is_unavailable(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    serve(monkeypatch, error=urllib.error.URLError("down"))
    with pytest.raises(spec_source.SpecUnavailable) as e:
        sd.remote_text(spec_source.KERI, "v1.1")
    assert e.value.code == spec_source.E_FETCH


def test_a_commit_without_the_spec_file_is_refused_as_permanent(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    serve(monkeypatch, error=urllib.error.HTTPError("u", 404, "Not Found", {}, None))
    with pytest.raises(sd.DriftError) as e:
        sd.remote_text(spec_source.KERI, "v1.1")
    assert e.value.code == sd.E_NO_FILE
    assert "no such commit" not in str(e.value)


def test_a_commit_id_that_is_not_found_may_be_no_commit_at_all(monkeypatch):
    fake_git(monkeypatch)
    serve(monkeypatch, error=urllib.error.HTTPError("u", 404, "Not Found", {}, None))
    with pytest.raises(sd.DriftError) as e:
        sd.remote_text(spec_source.KERI, C1)
    assert e.value.code == sd.E_NO_FILE and "or there is no such commit" in str(e.value)


def test_another_http_error_is_retryable(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    serve(monkeypatch, error=urllib.error.HTTPError("u", 503, "Unavailable", {}, None))
    with pytest.raises(spec_source.SpecUnavailable) as e:
        sd.remote_text(spec_source.KERI, "v1.1")
    assert e.value.code == spec_source.E_FETCH


def test_an_oversized_remote_text_is_refused(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    serve(monkeypatch, b"x" * (spec_source.MAX_SPEC_BYTES + 1))
    with pytest.raises(spec_source.SpecUnavailable) as e:
        sd.remote_text(spec_source.KERI, "v1.1")
    assert e.value.code == spec_source.E_OVERSIZE


def test_a_local_clone_supplies_the_text_at_the_commit_its_ref_names(monkeypatch, tmp_path):
    git = fake_git(monkeypatch,
                   (["git", "-C", str(tmp_path), "for-each-ref"], (0, b"")),
                   (["git", "-C", str(tmp_path), "rev-parse"], (0, f"{C1}\n".encode())),
                   (["git", "-C", str(tmp_path), "cat-file"], (0, b"%d\n" % len(NEW))),
                   (["git", "-C", str(tmp_path), "show"], (0, NEW.encode())))
    text = sd.local_text(spec_source.KERI, "upstream/v1.1", tmp_path)
    assert (text.pin.tag, text.pin.commit, text.text) == ("upstream/v1.1", C1, NEW)
    assert git.calls[1][-2:] == ["--end-of-options", "upstream/v1.1^{commit}"]
    assert git.calls[3][-1] == f"{C1}:spec/spec-body.md"


def test_a_local_commit_id_is_not_looked_up_as_a_ref(monkeypatch, tmp_path):
    git = fake_git(monkeypatch,
                   (["git", "-C", str(tmp_path), "rev-parse"], (0, f"{C1}\n".encode())),
                   (["git", "-C", str(tmp_path), "cat-file"], (0, b"%d\n" % len(NEW))),
                   (["git", "-C", str(tmp_path), "show"], (0, NEW.encode())))
    assert sd.local_text(spec_source.KERI, C1.upper(), tmp_path).pin.commit == C1
    assert [c[3] for c in git.calls] == ["rev-parse", "cat-file", "show"]


def test_a_local_name_that_is_both_a_branch_and_a_tag_is_refused(monkeypatch, tmp_path):
    fake_git(monkeypatch, (["git", "-C", str(tmp_path), "for-each-ref"],
                           (0, b"refs/heads/v1.1\nrefs/tags/v1.1\n")))
    with pytest.raises(sd.DriftError) as e:
        sd.local_text(spec_source.KERI, "v1.1", tmp_path)
    assert e.value.code == sd.E_REF_AMBIGUOUS


def test_a_clone_whose_refs_git_cannot_list_is_a_git_error(monkeypatch, tmp_path):
    fake_git(monkeypatch, (["git", "-C", str(tmp_path), "for-each-ref"], (128, b"")))
    with pytest.raises(sd.DriftError) as e:
        sd.local_text(spec_source.KERI, "v1.1", tmp_path)
    assert e.value.code == sd.E_GIT


def test_a_local_commit_without_the_spec_file_is_refused_as_permanent(monkeypatch, tmp_path):
    fake_git(monkeypatch,
             (["git", "-C", str(tmp_path), "for-each-ref"], (0, b"refs/tags/v1.1\n")),
             (["git", "-C", str(tmp_path), "rev-parse"], (0, f"{C1}\n".encode())),
             (["git", "-C", str(tmp_path), "cat-file"], (128, b"")))
    with pytest.raises(sd.DriftError) as e:
        sd.local_text(spec_source.KERI, "v1.1", tmp_path)
    assert e.value.code == sd.E_NO_FILE


def test_a_local_ref_that_names_nothing_is_refused(monkeypatch, tmp_path):
    fake_git(monkeypatch, (["git", "-C", str(tmp_path), "for-each-ref"], (0, b"")),
             (["git", "-C", str(tmp_path), "rev-parse"], (1, b"")))
    with pytest.raises(sd.DriftError) as e:
        sd.local_text(spec_source.KERI, "nope", tmp_path)
    assert e.value.code == sd.E_REF


def test_a_local_file_git_cannot_show_is_a_git_error(monkeypatch, tmp_path):
    fake_git(monkeypatch,
             (["git", "-C", str(tmp_path), "for-each-ref"], (0, b"")),
             (["git", "-C", str(tmp_path), "rev-parse"], (0, f"{C1}\n".encode())),
             (["git", "-C", str(tmp_path), "cat-file"], (0, b"10\n")),
             (["git", "-C", str(tmp_path), "show"], (128, b"")))
    with pytest.raises(sd.DriftError) as e:
        sd.local_text(spec_source.KERI, "v1.1", tmp_path)
    assert e.value.code == sd.E_GIT


def test_an_oversized_local_text_is_refused(monkeypatch, tmp_path):
    git = fake_git(monkeypatch,
                   (["git", "-C", str(tmp_path), "for-each-ref"], (0, b"")),
                   (["git", "-C", str(tmp_path), "rev-parse"], (0, f"{C1}\n".encode())),
                   (["git", "-C", str(tmp_path), "cat-file"],
                    (0, b"%d\n" % (spec_source.MAX_SPEC_BYTES + 1))))
    with pytest.raises(spec_source.SpecUnavailable) as e:
        sd.local_text(spec_source.KERI, "v1.1", tmp_path)
    assert e.value.code == spec_source.E_OVERSIZE
    assert [c[3] for c in git.calls] == ["for-each-ref", "rev-parse", "cat-file"]  # never shown


# --- Release tags -------------------------------------------------------------------------------


def test_only_version_tags_after_the_pin_are_newer(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote", "--tags"], ls(
        (C1, "refs/tags/0.9"), (C1, "refs/tags/draft-ssmith-keri-00"), (C1, "refs/tags/v1.0"),
        (C1, "refs/tags/v1.0.1"), (C2, "refs/tags/v1.1"), (C1, "refs/tags/v1.1^{}"),
        (C2, "refs/tags/v1.0.2"), (C1, "refs/tags/v1.0.1.0"), (C2, "refs/tags/v1.2-rc1"))))
    # v1.0.1.0 is v1.0.1 again, and a release candidate is not a release.
    assert sd.newer_tags(spec_source.KERI) == [("v1.0.2", C2), ("v1.1", C1)]


def test_a_tag_listing_that_fails_is_a_git_error(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote", "--tags"], (128, b"")))
    with pytest.raises(sd.DriftError) as e:
        sd.newer_tags(spec_source.KERI)
    assert e.value.code == sd.E_GIT


def test_a_compared_text_that_is_not_utf8_is_refused(monkeypatch):
    fake_git(monkeypatch, (["git", "ls-remote"], ls((C1, "refs/heads/v1.1"))))
    serve(monkeypatch, b"\xff\xfe")
    with pytest.raises(sd.DriftError) as e:
        sd.remote_text(spec_source.KERI, "v1.1")
    assert e.value.code == sd.E_TEXT


def test_a_pin_whose_tag_is_not_a_version_is_refused(monkeypatch):
    git = fake_git(monkeypatch)
    with pytest.raises(sd.DriftError) as e:
        sd.newer_tags(dataclasses.replace(spec_source.KERI, tag="draft"))
    assert e.value.code == sd.E_PIN_TAG and git.calls == []


# --- The command line ---------------------------------------------------------------------------


def stub_pins(monkeypatch, newer):
    monkeypatch.setattr(sd, "newer_tags", lambda pin: newer.get(pin.label, []))


def test_tags_exits_0_when_no_spec_has_a_newer_release(monkeypatch, capsys):
    stub_pins(monkeypatch, {})
    assert sd.main(["tags"]) == 0
    out = capsys.readouterr().out
    assert "KERI: no release tag after v1.0.1" in out


def test_tags_exits_1_and_names_each_newer_release(monkeypatch, capsys):
    stub_pins(monkeypatch, {"keri": [("v1.1", C1)]})
    assert sd.main(["tags"]) == 1
    assert f"KERI: v1.1 ({C1}) is after the pinned v1.0.1" in capsys.readouterr().out


@pytest.fixture
def offline(monkeypatch):
    """A diff whose pinned and compared texts are OLD and NEW, and whose cases are none."""
    monkeypatch.setattr(sd, "load_pinned", lambda pin: OLD)
    monkeypatch.setattr(sd.cc, "load_cases", lambda root: [])
    monkeypatch.setattr(sd.cc, "load_triage", lambda root, label: {})
    monkeypatch.setattr(sd, "remote_text", lambda pin, ref: text_record(ref, C1, NEW))
    monkeypatch.setattr(sd, "local_text", lambda pin, ref, d: text_record(f"{d}:{ref}", C2, NEW))


def test_diff_writes_the_report_to_standard_output(offline, capsys):
    assert sd.main(["diff", "--spec", "keri", "--ref", "v1.1"]) == 0
    assert capsys.readouterr().out.startswith("# Drift of the KERI specification")


def test_diff_can_read_a_local_clone_and_write_a_file(offline, tmp_path, capsys):
    out = tmp_path / "drift.md"
    assert sd.main(["diff", "--spec", "cesr", "--ref", "v1.1", "--repo-dir", "/x",
                    "--out", str(out)]) == 0
    assert out.read_text().startswith("# Drift of the CESR specification from v1.0 to /x:v1.1")
    assert str(out) in capsys.readouterr().out


def test_diff_reports_a_file_it_cannot_write(offline, tmp_path, capsys):
    assert sd.main(["diff", "--spec", "acdc", "--ref", "v1.1",
                    "--out", str(tmp_path / "missing" / "drift.md")]) == 4
    assert sd.E_OUT in capsys.readouterr().err


def test_an_unavailable_text_exits_2(monkeypatch, capsys):
    def unavailable(pin, ref):
        raise spec_source.SpecUnavailable(spec_source.E_FETCH, "down")

    monkeypatch.setattr(sd, "remote_text", unavailable)
    assert sd.main(["diff", "--spec", "keri", "--ref", "v1.1"]) == 2
    assert spec_source.E_FETCH in capsys.readouterr().err


@pytest.mark.parametrize("code, status", [(sd.E_GIT, 2), (sd.E_REF, 3)])
def test_a_drift_error_exits_by_whether_retrying_could_help(monkeypatch, capsys, code, status):
    def refused(pin, ref):
        raise sd.DriftError("no", code)

    monkeypatch.setattr(sd, "remote_text", refused)
    assert sd.main(["diff", "--spec", "keri", "--ref", "v1.1"]) == status
    assert code in capsys.readouterr().err


def test_a_case_the_coverage_tool_cannot_read_exits_3(offline, monkeypatch, capsys):
    def broken(root):
        raise cc.CoverageError("bad case", cc.E_CASE)

    monkeypatch.setattr(sd.cc, "load_cases", broken)
    assert sd.main(["diff", "--spec", "keri", "--ref", "v1.1"]) == 3
    assert cc.E_CASE in capsys.readouterr().err


def test_tags_reports_a_git_failure(monkeypatch, capsys):
    def failing(pin):
        raise sd.DriftError("git failed", sd.E_GIT)

    monkeypatch.setattr(sd, "newer_tags", failing)
    assert sd.main(["tags"]) == 2


def test_load_pinned_reads_the_pinned_text(monkeypatch):
    monkeypatch.setattr(sd.spec_source, "load_spec", lambda pin: f"text of {pin.label}")
    assert sd.load_pinned(spec_source.KERI) == "text of keri"


def test_the_script_runs_main():
    script = (ROOT / "scripts" / "spec-drift").read_text()
    assert "from generators.spec_tables.spec_drift import main" in script
