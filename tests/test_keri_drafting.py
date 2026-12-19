"""The drafting step (this.i 4c482nrj, 9enl9tw7): a cloud model drafts a scenario pair per target
mutant, and three gates in code decide whether the pair is admitted. No test calls a model; the
model's subprocess is replaced with a fake that answers from a table, as tests/test_spec_drift.py
replaces git. The gates run on real scenarios through the real builder, model and mutants."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import keri_drafting as kd
from generators.spec_tables import keri_mutation, spec_source, tables
from generators.spec_tables.errors import GeneratorError

try:
    CESR_TEXT = spec_source.load_spec()
except spec_source.SpecUnavailable as e:
    if os.environ.get("KCS_REQUIRE_SPEC") == "1":
        raise
    pytest.skip(f"a pinned specification text is unavailable: {e}", allow_module_level=True)

T = tables.load(CESR_TEXT)
ACCEPTED = ["6/accepted", "6/accepted"]


@pytest.fixture(scope="module")
def drafting():
    return kd.Drafting(T, ROOT)


def ev(name, t, aid="A", **kw):
    return {"name": name, "aid": aid, "t": t, **kw}


def msg(event, sigs, expect=ACCEPTED, **kw):
    return {"event": event, "sigs": sigs, "expect": expect, **kw}


def scenario(events, messages, title="Drafted"):
    return {"title": title, "description": "A drafted scenario.", "events": events,
            "messages": messages}


ICP = ev("icp", "icp", keys=["a0"], next=["a1"])
DELEGATOR = [ev("Dicp", "icp", aid="D", keys=["d0"], next=["d1"]),
             ev("Dixn1", "ixn", aid="D", a=[{"event": "Edip"}])]
DELIVERED = [msg("Dicp", ["d0"]), msg("Dixn1", ["d0"])]
DIP = ev("Edip", "dip", aid="E", delegator="D", keys=["e0"], next=["e1"])
# A delegated inception with two fields swapped: dip has no field-order sentence of its own that
# a quote can name, so its refusal cites the general one, fields-order, the field-order mutant's.
DIP_SWAPPED = {**DIP, "tamper": {"fields": {"swap": ["kt", "k"]}}}
FIELD_ORDER = {
    "negative": scenario(DELEGATOR + [DIP_SWAPPED], DELIVERED + [
        msg("Edip", ["e0"], ["1/fields", "1/fields"], source_seal="Dixn1")]),
    "positive": scenario(DELEGATOR + [DIP], DELIVERED + [msg("Edip", ["e0"], source_seal="Dixn1")]),
    "rationale": "Line 261 fixes the order of the top-level fields.",
}


def pair(negative, positive, rationale="Because the clause says so."):
    return {"negative": negative, "positive": positive, "rationale": rationale}


def answer(obj) -> bytes:
    return json.dumps(obj).encode()


# --- What the drafting model is shown --------------------------------------------------------


def test_the_expect_vocabulary_comes_from_the_model_and_the_scenarios(drafting):
    vocab = drafting.vocabulary
    # Reasons only the model's source names, including ones no scenario uses yet.
    assert {"1/sn-max", "1/backer-threshold", "3/nontransferable", "4/pre-rotation",
            "2/unsigned", "6/accepted"} <= set(vocab)
    # Reasons only the scenarios name: a parse failure and the supersessions.
    assert {"1/unparseable", "5/supersedes", "5/supersedes-b1"} <= set(vocab)
    # The placeholder a message holds before it is evaluated is no reading.
    assert not [tag for tag in vocab if tag.startswith("0/")]
    assert vocab == sorted(vocab, key=lambda tag: (int(tag.split("/")[0]), tag))


def test_examples_are_scenarios_whose_cases_cite_the_mutants_keys_first(drafting):
    examples = drafting.examples("said")
    assert len(examples) == kd.EXAMPLES
    assert len({e["id"] for e in examples}) == kd.EXAMPLES
    # The cases the committed matrix lists as citing act-as-verifier, the said mutant's key.
    said_cases = {"KERI-0011", "KERI-0012", "KERI-0065", "KERI-0067", "KERI-0121", "KERI-0122",
                  "KERI-0153", "KERI-0154"}
    assert all(e["id"] in said_cases for e in examples)


def test_a_mutant_no_case_cites_gets_the_smallest_scenarios(drafting):
    examples = drafting.examples("sn")
    sizes = [len(json.dumps(e)) for e in examples]
    assert sizes == sorted(sizes)
    assert all("companion" not in e or isinstance(e["companion"], dict) for e in examples)


def test_the_prompt_carries_the_clauses_examples_and_vocabulary_but_not_the_model(drafting):
    prompt = drafting.prompt("sn-max")
    registry = drafting.registry
    assert registry["clauses"]["sn-max"]["quote"] in prompt
    assert registry["inferences"]["producer-sn-max"]["inference"] in prompt
    assert "reads on past a sequence number above the maximum" in prompt
    assert "1/sn-max" in prompt
    assert "Intrinsic failure" in prompt  # the decision procedure, from docs/design.md
    assert '"negative"' in prompt and '"positive"' in prompt and '"rationale"' in prompt
    for example in drafting.examples("sn-max"):
        assert example["title"] in prompt
    # Nothing of the reference model's source.
    assert "enforced(" not in prompt and "def intrinsic" not in prompt


def test_a_mutant_keyed_by_no_clause_says_so(drafting):
    assert "No clause or inference" in drafting.prompt("receipt-unverified")


def test_the_decision_procedure_must_be_found_in_the_design(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "design.md").write_text("# Design\n\nNothing here.\n", encoding="utf-8")
    with pytest.raises(GeneratorError) as e:
        kd.procedure(tmp_path)
    assert e.value.code == kd.E_DESIGN


# --- Reading the answer ----------------------------------------------------------------------


def test_an_answer_may_come_in_a_fenced_block_after_prose():
    obj = pair({"a": 1}, {"b": 2})
    raw = ("Here it is. {not json}\n```json\n" + json.dumps(obj) + "\n```\nDone.").encode()
    assert kd.parse_answer(raw) == obj


def test_an_answer_is_the_first_json_object_in_the_text():
    obj = pair({"a": 1}, {"b": 2})
    raw = ("Some prose {with braces} and [1, 2], then " + json.dumps(obj) + " and {\"x\": 1}")
    assert kd.parse_answer(raw.encode()) == obj


def test_a_fence_that_holds_no_object_falls_back_to_the_text():
    obj = pair({"a": 1}, {"b": 2})
    raw = ("```json\nnot json\n```\n" + json.dumps(obj)).encode()
    assert kd.parse_answer(raw) == obj


@pytest.mark.parametrize("raw, why", [
    (b"No JSON at all.", "no JSON object"),
    (b"\xff\xfe not text", "not UTF-8"),
    (b"{" + b" " * kd.MAX_ANSWER + b"}", "longer than"),
    (answer({"negative": {}, "positive": {}}), "rationale"),
    (answer({"negative": [], "positive": {}, "rationale": "r"}), "negative"),
    (answer({"negative": {}, "positive": {}, "rationale": 3}), "rationale"),
])
def test_an_answer_that_is_not_a_pair_is_refused_as_unparseable(raw, why):
    with pytest.raises(kd.Refused) as e:
        kd.parse_answer(raw)
    assert e.value.gate == "answer"
    assert e.value.reason.startswith("unparseable")
    assert why in e.value.reason


# --- Calling the model -----------------------------------------------------------------------


class FakeModel:
    """Stands in for subprocess.run: records each call and answers from a list."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, *, input, stdout, stderr, cwd, timeout, check):
        assert check is False
        self.calls.append({"argv": argv, "input": input, "cwd": cwd, "timeout": timeout,
                           "listing": os.listdir(cwd)})
        out = self.answers.pop(0)
        if isinstance(out, BaseException):
            raise out
        code, text, err = out if isinstance(out, tuple) else (0, out, b"")
        stdout.write(text)
        stderr.write(err)
        return subprocess.CompletedProcess(argv, code)


def fake_model(monkeypatch, *answers):
    fake = FakeModel(*answers)
    monkeypatch.setattr(kd.subprocess, "run", fake)
    return fake


def test_claude_is_asked_with_no_tools_in_an_empty_folder(monkeypatch):
    fake = fake_model(monkeypatch, b"answer")
    assert kd.call_model("claude", "the prompt", 30) == b"answer"
    call = fake.calls[0]
    argv = call["argv"]
    assert argv[:2] == ["claude", "-p"]
    assert argv[argv.index("--tools") + 1] == ""
    assert call["input"] == b"the prompt" and call["timeout"] == 30
    assert call["listing"] == []
    assert not pathlib.Path(call["cwd"]).resolve().is_relative_to(ROOT)


def test_codex_reads_its_prompt_from_stdin_outside_a_repository(monkeypatch):
    fake = fake_model(monkeypatch, b"answer")
    kd.call_model("codex", "the prompt", 30)
    argv = fake.calls[0]["argv"]
    assert argv[:2] == ["codex", "exec"]
    assert "--skip-git-repo-check" in argv and argv[-1] == "-"


def test_the_answer_read_is_bounded(monkeypatch):
    fake_model(monkeypatch, b"x" * (kd.MAX_ANSWER + 100))
    assert len(kd.call_model("claude", "p", 30)) == kd.MAX_ANSWER + 1


@pytest.mark.parametrize("failure, code, said", [
    (FileNotFoundError("claude"), "E_MODEL", "could not be started"),
    (subprocess.TimeoutExpired("claude", 30), "E_MODEL_TIMEOUT", "30 seconds"),
    ((1, b"", b"x" * 2000 + b"quota exhausted"), "E_MODEL", "quota exhausted"),
])
def test_a_model_that_cannot_answer_is_a_retryable_coded_error(monkeypatch, failure, code, said):
    fake_model(monkeypatch, failure)
    with pytest.raises(GeneratorError) as e:
        kd.call_model("claude", "p", 30)
    assert e.value.code == getattr(kd, code) and e.value.code.endswith(".r")
    assert said in str(e.value)
    assert len(str(e.value)) < 1000


# --- The gates -------------------------------------------------------------------------------


def test_a_pair_that_passes_every_gate_is_admitted_with_its_catch_level(drafting):
    level, drafts = drafting.admit("field-order", FIELD_ORDER)
    assert level == "MUST"
    neg, pos = drafts["negative"], drafts["positive"]
    assert (neg["id"], pos["id"]) == ("DRAFT-field-order-1", "DRAFT-field-order-2")
    assert neg["profile"] == pos["profile"] == "keri-v1.0.1"
    assert neg["events"] == FIELD_ORDER["negative"]["events"]


def test_a_draft_cannot_set_its_own_status_or_dispute(drafting):
    marked = {**FIELD_ORDER["negative"], "status": "draft", "id": "KERI-9999",
              "dispute": {"clauses": [], "summary": "s", "raised_at": "x"}}
    _, drafts = drafting.admit("field-order", {**FIELD_ORDER, "negative": marked})
    assert "status" not in drafts["negative"] and "dispute" not in drafts["negative"]
    assert drafts["negative"]["id"] == "DRAFT-field-order-1"


def test_a_companion_gets_a_provisional_id(drafting):
    neg = {**FIELD_ORDER["negative"], "companion": {"id": "KERI-1", "key": "K", "title": "t",
                                                    "description": "d"}}
    with pytest.raises(kd.Refused) as e:
        drafting.admit("field-order", {**FIELD_ORDER, "negative": neg})
    # The case needs no declinable feature, so the builder refuses the companion it names.
    assert e.value.gate == "G1" and "names a companion" in e.value.reason


def refusal(drafting, mutant, obj):
    with pytest.raises(kd.Refused) as e:
        drafting.admit(mutant, obj)
    return e.value


def test_g1_refuses_an_expectation_the_reference_model_does_not_give(drafting):
    wrong = scenario([ICP], [msg("icp", ["a0"], ["1/fields", "1/fields"])])
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "negative": wrong})
    assert (r.gate, r.gap) == ("G1", False)
    assert "negative" in r.reason and "decision procedure gives" in r.reason


def test_g1_reports_a_scenario_the_model_does_not_model_as_a_gap(drafting):
    padded = ev("ixn1", "ixn", tamper={"fields": {"set": {"s": "01"}}})
    gap = scenario([ICP, padded], [msg("icp", ["a0"]), msg("ixn1", ["a0"])])
    r = refusal(drafting, "sn", {**FIELD_ORDER, "positive": gap})
    assert (r.gate, r.gap) == ("G1", True)
    assert "positive" in r.reason and "not modelled" in r.reason


@pytest.mark.parametrize("bad, why", [
    ([], "not a JSON object"),
    ({"title": "t", "description": "d", "messages": [msg("icp", ["a0"])]}, "events"),
    ({**scenario([ICP], [msg("icp", ["a0"])]), "events": [ICP] * (kd.MAX_ITEMS + 1)}, "events"),
    ({**scenario([ICP], [msg("icp", ["a0"])]), "messages": []}, "messages"),
    ({"description": "d", "events": [ICP], "messages": [msg("icp", ["a0"])]}, "KeyError"),
    (scenario([ICP], [msg("nothing", ["a0"])]), "No event is named"),
])
def test_g1_refuses_a_scenario_that_does_not_build(drafting, bad, why):
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "negative": bad})
    assert (r.gate, r.gap) == ("G1", False)
    assert why in r.reason


def test_g2_refuses_a_positive_whose_last_message_is_not_accepted(drafting):
    unsigned = scenario([ICP, ev("ixn1", "ixn")],
                        [msg("icp", ["a0"]), msg("ixn1", [], ["2/unsigned", "2/unsigned"])])
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "positive": unsigned})
    assert r.gate == "G2" and "2/unsigned" in r.reason


def test_g2_refuses_a_positive_that_is_the_negative(drafting):
    # The unsigned copy is refused and the signed one accepted, so the last message is seen.
    same = scenario([ICP, ev("ixn1", "ixn")],
                    [msg("icp", ["a0"]), msg("ixn1", [], ["2/unsigned", "2/unsigned"]),
                     msg("ixn1", ["a0"])])
    r = refusal(drafting, "unsigned", pair(same, same))
    assert r.gate == "G2" and "same messages" in r.reason


def test_g3_refuses_a_negative_the_mutant_does_not_change(drafting):
    unsigned = scenario([ICP, ev("ixn1", "ixn")],
                        [msg("icp", ["a0"]), msg("ixn1", [], ["2/unsigned", "2/unsigned"])])
    signed = scenario([ICP, ev("ixn1", "ixn")], [msg("icp", ["a0"]), msg("ixn1", ["a0"])])
    # Skipping the unsigned check changes nothing here: the unverified check drops it instead.
    r = refusal(drafting, "unsigned", pair(unsigned, signed))
    assert r.gate == "G3" and "no assertion" in r.reason


def test_g3_refuses_a_catch_only_by_assertions_citing_other_clauses(drafting):
    rot = ev("rot1", "rot", keys=["a1"], next=["a2"], tamper={"fields": {"swap": ["kt", "k"]}})
    swapped = scenario([ICP, rot], [msg("icp", ["a0"]), msg("rot1", ["a1"],
                                                             ["1/fields", "1/fields"])])
    good = scenario([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"])],
                    [msg("icp", ["a0"]), msg("rot1", ["a1"])])
    # A rotation's field order is its own sentence, rot-fields, which the mutant is not keyed by.
    r = refusal(drafting, "field-order", pair(swapped, good))
    assert r.gate == "G3" and "rot-fields" in r.reason


def test_g3_records_a_catch_only_by_should(drafting):
    late = scenario([ev("icp", "icp", keys=["a0"], next=["a1"], s=1)],
                    [msg("icp", ["a0"], ["1/inception-sn", "1/inception-sn"])])
    good = scenario([ICP], [msg("icp", ["a0"])])
    level, _ = drafting.admit("inception-sn", pair(late, good))
    assert level == "other"


def test_g3_refuses_when_the_mutant_cannot_read_the_negative(drafting, monkeypatch):
    calls = []

    def outcome(t, case):
        calls.append(case["id"])
        if len(calls) > 1:
            raise IndexError("list index out of range")
        return original(t, case)

    original = keri_mutation._outcome
    monkeypatch.setattr(kd.kmu, "_outcome", outcome)
    r = refusal(drafting, "field-order", FIELD_ORDER)
    assert r.gate == "G3" and "IndexError" in r.reason


# --- One target, end to end ------------------------------------------------------------------


def test_a_drafted_target_is_admitted_or_refused_with_the_answer_kept(drafting, monkeypatch):
    fake_model(monkeypatch, answer(FIELD_ORDER), b"I cannot help with that.")
    admitted = drafting.draft("field-order", "claude", 30)
    assert admitted.admitted and admitted.level == "MUST" and admitted.raw == answer(FIELD_ORDER)
    assert admitted.drafts["rationale"] == FIELD_ORDER["rationale"]
    refused = drafting.draft("field-order", "claude", 30)
    assert not refused.admitted and refused.gate == "answer" and not refused.error
    assert refused.raw == b"I cannot help with that."


def test_a_model_error_is_recorded_against_its_target(drafting, monkeypatch):
    fake_model(monkeypatch, FileNotFoundError("claude"))
    v = drafting.draft("field-order", "claude", 30)
    assert v.error and v.gate == "model" and kd.E_MODEL in v.reason and v.raw is None


# --- Targets ---------------------------------------------------------------------------------


def test_the_default_targets_are_the_uncaught_mutants_that_are_not_shadowed(monkeypatch):
    rows = {"caught": {"must": ["KERI-1"], "other": [], "shadowed": None},
            "should": {"must": [], "other": ["KERI-2"], "shadowed": None},
            "shadowed": {"must": [], "other": [], "shadowed": ("x", "y")},
            "gap-b": {"must": [], "other": [], "shadowed": None},
            "gap-a": {"must": [], "other": [], "shadowed": None}}
    monkeypatch.setattr(kd.kmu, "run", lambda t, root: {"mutants": rows, "unmutated": []})
    assert kd.targets(T, ROOT, None) == ["gap-b", "gap-a"]


def test_named_targets_are_checked_and_kept_in_order():
    assert kd.targets(T, ROOT, ["sn", "d-i", "sn"]) == ["sn", "d-i"]
    with pytest.raises(GeneratorError) as e:
        kd.targets(T, ROOT, ["sn", "no-such"])
    assert e.value.code == kd.E_MUTANT and "no-such" in str(e.value)


# --- The script ------------------------------------------------------------------------------


def test_the_script_writes_a_report_and_the_admitted_pairs(monkeypatch, tmp_path, capsys):
    fake_model(monkeypatch, answer(FIELD_ORDER), b"no idea")
    out = tmp_path / "run"
    status = kd.main(["--mutant", "field-order", "--mutant", "said", "--out", str(out)])
    assert status == 0
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "claude" in report and "1 of 2" in report
    assert "`field-order` | admitted" in report and "`said` | refused" in report
    assert "unparseable" in report
    adopted = json.loads((out / "field-order.json").read_text(encoding="utf-8"))
    assert adopted["negative"]["id"] == "DRAFT-field-order-1" and adopted["catch"] == "MUST"
    assert (out / "said.answer.txt").read_bytes() == b"no idea"
    assert not (out / "said.json").exists()
    assert "1 of 2" in capsys.readouterr().out


def test_the_report_lists_model_gaps_and_errors(monkeypatch, tmp_path):
    padded = ev("ixn1", "ixn", tamper={"fields": {"set": {"s": "01"}}})
    gap = scenario([ICP, padded], [msg("icp", ["a0"]), msg("ixn1", ["a0"])])
    fake_model(monkeypatch, answer({**FIELD_ORDER, "negative": gap}),
               subprocess.TimeoutExpired("codex", 5))
    out = tmp_path / "run"
    status = kd.main(["--mutant", "sn", "--mutant", "d-i", "--model", "codex",
                      "--timeout", "5", "--out", str(out)])
    assert status == 2
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "## Model gaps" in report and "`sn`" in report.split("## Model gaps")[1]
    assert kd.E_MODEL_TIMEOUT in report and "codex" in report


def test_the_default_output_folder_is_dated_under_ignored(monkeypatch, tmp_path):
    fake_model(monkeypatch, b"no idea")
    monkeypatch.setattr(kd, "DRAFTS", str(tmp_path / "drafts"))
    monkeypatch.setattr(kd, "_today", lambda: "2026-12-18")
    assert kd.main(["--mutant", "sn"]) == 0
    assert (tmp_path / "drafts" / "2026-12-18" / "report.md").exists()


@pytest.mark.parametrize("inside", ["cases/keri", "scenarios"])
def test_the_script_never_writes_into_cases_or_scenarios(inside, capsys):
    assert kd.main(["--mutant", "sn", "--out", str(ROOT / inside / "drafts")]) == 3
    assert kd.E_OUT_PLACE in capsys.readouterr().err
    assert not (ROOT / inside / "drafts").exists()


def test_an_unknown_mutant_is_refused(capsys):
    assert kd.main(["--mutant", "no-such"]) == 3
    assert kd.E_MUTANT in capsys.readouterr().err


def test_an_unavailable_specification_is_retryable(monkeypatch, capsys):
    def unavailable(pin=None):
        raise spec_source.SpecUnavailable("e.env.kcs-spec.r", "the text could not be fetched")

    monkeypatch.setattr(kd.spec_source, "load_spec", unavailable)
    assert kd.main(["--mutant", "sn"]) == 2
    assert "could not be fetched" in capsys.readouterr().err


def test_cases_that_cannot_be_read_are_refused(monkeypatch, capsys):
    def broken(root):
        raise ValueError("not JSON")

    monkeypatch.setattr(kd.kmu, "_cases", broken)
    assert kd.main(["--mutant", "sn"]) == 3
    assert "not JSON" in capsys.readouterr().err


def test_a_report_that_cannot_be_written_is_a_coded_error(monkeypatch, tmp_path, capsys):
    fake_model(monkeypatch, b"no idea")
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert kd.main(["--mutant", "sn", "--out", str(blocker / "run")]) == 4
    assert kd.E_OUT in capsys.readouterr().err


def test_the_prompt_gives_each_key_its_json_type_as_the_scenarios_use_it(drafting):
    used = kd._keys_used(kd.ROOT)
    assert used["event"]["s"] == [used["event"]["s"][0]] and used["event"]["s"][0].startswith("integer")
    assert used["event"]["bt"][0].startswith('string, e.g. "')
    assert used["event"]["kt"][-1] == "list"  # a weighted threshold
    assert used["event"]["tamper"] == ["object"]
    prompt = drafting.prompt("said")
    assert "`s` (integer, e.g. " in prompt and "`bt` (string, e.g. " in prompt
