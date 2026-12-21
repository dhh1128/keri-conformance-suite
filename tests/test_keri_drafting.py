"""The drafting step (this.i 4c482nrj, 9enl9tw7): a cloud model drafts a scenario pair per target
mutant, and three gates in code decide whether the pair is admitted. No test calls a model: the
model's command is replaced either by a small Python process that misbehaves on purpose (to test
the subprocess bounds) or by a fake call_model that answers from a list. The gates run on real
scenarios through the real builder, model and mutants. Only the tests that need the pinned
specification text skip when it is unavailable; the parser, subprocess and output tests always
run."""

import errno
import json
import os
import pathlib
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import keri_drafting as kd
from generators.spec_tables import keri_mutation, spec_source, tables
from generators.spec_tables.errors import GeneratorError

ACCEPTED = ["6/accepted", "6/accepted"]


@pytest.fixture(scope="module")
def t():
    try:
        return tables.load(spec_source.load_spec())
    except spec_source.SpecUnavailable as e:
        if os.environ.get("KCS_REQUIRE_SPEC") == "1":
            raise
        return pytest.skip(f"a pinned specification text is unavailable: {e}")


@pytest.fixture(scope="module")
def drafting(t):
    return kd.Drafting(t, ROOT)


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
UNSIGNED = scenario([ICP, ev("ixn1", "ixn")],
                    [msg("icp", ["a0"]), msg("ixn1", [], ["2/unsigned", "2/unsigned"])])
SIGNED = scenario([ICP, ev("ixn1", "ixn")], [msg("icp", ["a0"]), msg("ixn1", ["a0"])])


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


def test_an_answer_nested_past_the_decoder_is_refused_not_a_crash():
    deep = b'{"negative": ' + b"[" * 60000 + b"]" * 60000 + b"}"
    with pytest.raises(kd.Refused) as e:
        kd.parse_answer(deep)
    assert e.value.gate == "answer" and "nest" in e.value.reason


def test_an_answer_nested_deeper_than_a_scenario_needs_is_refused():
    nested = 0
    for _ in range(kd.MAX_DEPTH + 1):
        nested = [nested]
    with pytest.raises(kd.Refused) as e:
        kd.parse_answer(answer(pair({"title": nested}, {})))
    assert e.value.gate == "answer" and str(kd.MAX_DEPTH) in e.value.reason
    assert kd.parse_answer(answer(pair({"title": [[1]]}, {}))) == pair({"title": [[1]]}, {})


# --- Calling the model -----------------------------------------------------------------------


def as_model(monkeypatch, script, name="claude"):
    """Make ``name`` run a small Python program in place of the model's command."""
    monkeypatch.setitem(kd.MODELS, name, [sys.executable, "-c", script])


def test_the_model_commands_take_no_tools_and_read_the_prompt_from_stdin():
    claude, codex = kd.MODELS["claude"], kd.MODELS["codex"]
    assert claude[:2] == ["claude", "-p"] and claude[claude.index("--tools") + 1] == ""
    assert "--safe-mode" in claude
    assert codex[:2] == ["codex", "exec"] and "--skip-git-repo-check" in codex
    assert codex[codex.index("-s") + 1] == "read-only" and codex[-1] == "-"


def test_the_model_runs_in_an_empty_folder_with_a_scrubbed_environment(monkeypatch):
    monkeypatch.setenv("KCS_TEST_SECRET", "do-not-leak")
    monkeypatch.setenv("GH_TOKEN", "do-not-leak")
    monkeypatch.setenv("LC_TIME", "C")
    monkeypatch.setenv("CODEX_HOME", "/somewhere")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/elsewhere")
    script = ("import json, os, sys; print(json.dumps({'listing': os.listdir('.'), "
              "'cwd': os.getcwd(), 'env': dict(os.environ), 'stdin': sys.stdin.read()}))")
    as_model(monkeypatch, script, "codex")
    seen = json.loads(kd.call_model("codex", "the prompt", 30))
    assert seen["listing"] == [] and seen["stdin"] == "the prompt"
    assert not pathlib.Path(seen["cwd"]).resolve().is_relative_to(ROOT)
    env = seen["env"]
    assert "do-not-leak" not in env.values()
    assert env["LC_TIME"] == "C" and env["CODEX_HOME"] == "/somewhere"
    assert "CLAUDE_CONFIG_DIR" not in env  # another model's configuration
    assert all(k in kd.ENVIRONMENT or k.startswith("LC_") or k == "CODEX_HOME" for k in env)


def test_claude_keeps_its_own_configuration_variable(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/elsewhere")
    as_model(monkeypatch, "import os; print(os.environ.get('CLAUDE_CONFIG_DIR'))")
    assert kd.call_model("claude", "p", 30).strip() == b"/elsewhere"


def test_an_answer_too_long_stops_the_model_as_it_runs(monkeypatch):
    as_model(monkeypatch, "import sys\nwhile True:\n    sys.stdout.buffer.write(b'x' * 65536)")
    start = time.monotonic()
    raw = kd.call_model("claude", "p", 60)
    assert len(raw) == kd.MAX_ANSWER + 1 and time.monotonic() - start < 30
    with pytest.raises(kd.Refused) as e:
        kd.parse_answer(raw)
    assert "longer than" in e.value.reason


def test_a_model_that_stops_reading_its_prompt_is_judged_by_its_exit(monkeypatch):
    as_model(monkeypatch, "pass")
    assert kd.call_model("claude", "p" * (4 * 1024 * 1024), 30) == b""


def test_a_model_that_does_not_answer_in_time_is_a_retryable_error(monkeypatch):
    as_model(monkeypatch, "import time; time.sleep(60)")
    start = time.monotonic()
    with pytest.raises(GeneratorError) as e:
        kd.call_model("claude", "p", 1)
    assert e.value.code == kd.E_MODEL_TIMEOUT and e.value.code.endswith(".r")
    assert "1 seconds" in str(e.value) and time.monotonic() - start < 30


def test_a_failing_model_reports_a_bounded_tail_of_its_errors(monkeypatch):
    as_model(monkeypatch, "import sys; sys.stderr.write('x' * 100000 + 'quota exhausted'); "
                          "sys.exit(1)")
    with pytest.raises(GeneratorError) as e:
        kd.call_model("claude", "p", 30)
    assert e.value.code == kd.E_MODEL and e.value.code.endswith(".r")
    assert "quota exhausted" in str(e.value) and len(str(e.value)) < 1000


def test_a_model_that_is_not_installed_is_a_permanent_error(monkeypatch):
    monkeypatch.setitem(kd.MODELS, "claude", ["/nonexistent/kcs-draft-model"])
    with pytest.raises(GeneratorError) as e:
        kd.call_model("claude", "p", 30)
    assert e.value.code == kd.E_MODEL_MISSING and e.value.code.endswith(".f")
    assert "could not be started" in str(e.value)


def test_a_model_that_cannot_start_for_now_is_retryable(monkeypatch):
    def busy(*args, **kwargs):
        raise OSError(errno.EAGAIN, "Resource temporarily unavailable")

    monkeypatch.setattr(kd.subprocess, "Popen", busy)
    with pytest.raises(GeneratorError) as e:
        kd.call_model("claude", "p", 30)
    assert e.value.code == kd.E_MODEL and "temporarily" in str(e.value)


# --- The gates -------------------------------------------------------------------------------


def refusal(drafting, mutant, obj):
    with pytest.raises(kd.Refused) as e:
        drafting.admit(mutant, obj)
    return e.value


def test_every_mutant_has_the_readings_its_check_gives(drafting):
    for name in keri_mutation.MUTANTS:
        assert drafting.target_tags(name), name
    # Exactly the mutants that replace a method, not drop a check, have declared readings.
    assert set(kd.REPLACED) == {n for n, m in keri_mutation.MUTANTS.items() if m.check is None}
    assert drafting.target_tags("field-order") == {"1/fields"}  # the check's own reason
    assert drafting.target_tags("prior-next-threshold") == {"4/signing-threshold"}
    assert drafting.target_tags("nontransferable") == {"3/nontransferable"}  # by its name
    assert drafting.target_tags("receipt-unverified") == {"2/receipt-unverified"}
    assert drafting.target_tags("conflict") == {"5/conflict"}  # a replaced method, declared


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
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "negative": neg})
    # The case needs no declinable feature, so the builder refuses the companion it names.
    assert r.gate == "G1" and "names a companion" in r.reason


def test_a_negative_identical_to_a_committed_scenario_is_refused_as_copied(drafting):
    committed = json.loads((ROOT / "scenarios" / "keri" / "tamper.json").read_text())
    entry = next(c for c in committed["cases"] if c["id"] == "KERI-0111")
    copy = scenario(entry["events"], entry["messages"], title="Not a copy, honestly")
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "negative": copy})
    assert r.gate == "copied" and "KERI-0111" in r.reason


def test_a_positive_may_be_a_committed_scenario(drafting):
    # The field-order pair's positive is the delegated inception of KERI-0163: an accepted
    # baseline, which the negative varies.
    assert kd._fingerprint(FIELD_ORDER["positive"]) in drafting.committed
    assert drafting.admit("field-order", FIELD_ORDER)[0] == "MUST"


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
    ({"description": "d", "events": [{**ICP, "next": ["a9"]}], "messages": [msg("icp", ["a0"])]},
     "KeyError"),
    (scenario([ICP], [msg("nothing", ["a0"])]), "No event is named"),
])
def test_g1_refuses_a_scenario_that_does_not_build(drafting, bad, why):
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "negative": bad})
    assert (r.gate, r.gap) == ("G1", False)
    assert why in r.reason


def test_a_negative_with_no_message_read_as_the_target_check_is_refused(drafting):
    # The field-order pair never reaches 1/said, so it cannot test the said check.
    r = refusal(drafting, "said", FIELD_ORDER)
    assert r.gate == "G3" and "1/said" in r.reason


def test_g2_refuses_an_unrelated_accepted_scenario_as_the_positive(drafting):
    unrelated = scenario([ICP], [msg("icp", ["a0"])])
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "positive": unrelated})
    assert r.gate == "G2" and "events and deliveries" in r.reason


def test_g2_refuses_a_positive_with_two_changes(drafting):
    # The dip is fixed, and the delegator's inception is re-sent with its signature spelled
    # another way: a second change, to a delivery, however harmless.
    resent = [msg("Dicp", [{"key": "d0"}]), *FIELD_ORDER["positive"]["messages"][1:]]
    r = refusal(drafting, "field-order",
                {**FIELD_ORDER, "positive": {**FIELD_ORDER["positive"], "messages": resent}})
    assert r.gate == "G2" and "exactly one" in r.reason
    assert "event Edip" in r.reason and "delivery 0" in r.reason


def test_g2_admits_one_change_to_an_event_other_than_the_target(drafting):
    """A check against held state is answered by changing the event that holds the state: here
    the inception becomes transferable, and the interaction it refused is accepted. The
    inception has a basic prefix, unlike KERI-0183's, so the negative is no copy of a committed
    scenario."""
    ended = scenario([ev("icp", "icp", keys=["a0"], next=[], nt="0", prefix="nontransferable"),
                      ev("ixn1", "ixn")],
                     [msg("icp", ["a0"]), msg("ixn1", ["a0"], ["3/nontransferable"] * 2)])
    level, _ = drafting.admit("nontransferable", pair(ended, SIGNED))
    assert level == "MUST"


def test_g2_refuses_a_positive_whose_target_message_is_not_seen(drafting):
    # One change, to the target's delivery, which leaves the dip refused.
    unsigned = [*DELIVERED, msg("Edip", [], ["1/fields", "1/fields"], source_seal="Dixn1")]
    positive = {**FIELD_ORDER["negative"], "messages": unsigned}
    r = refusal(drafting, "field-order", {**FIELD_ORDER, "positive": positive})
    assert r.gate == "G2" and "not seen" in r.reason and "1/fields" in r.reason


def test_g2_refuses_a_positive_that_is_the_negative(drafting):
    r = refusal(drafting, "field-order", pair(FIELD_ORDER["negative"], FIELD_ORDER["negative"]))
    assert r.gate == "G2" and "same" in r.reason


def test_g3_refuses_a_negative_the_mutant_does_not_change(drafting):
    # Skipping the unsigned check changes nothing here: the unverified check drops it instead.
    r = refusal(drafting, "unsigned", pair(UNSIGNED, SIGNED))
    assert r.gate == "G3" and "no assertion" in r.reason


def test_g3_refuses_a_catch_only_by_assertions_citing_other_clauses(drafting):
    rot = ev("rot1", "rot", keys=["a1"], next=["a2"], tamper={"fields": {"swap": ["nt", "n"]}})
    swapped = scenario([ICP, rot], [msg("icp", ["a0"]), msg("rot1", ["a1"],
                                                             ["1/fields", "1/fields"])])
    good = scenario([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"])],
                    [msg("icp", ["a0"]), msg("rot1", ["a1"])])
    # A rotation's field order is its own sentence, rot-fields, which the mutant is not keyed by.
    r = refusal(drafting, "field-order", pair(swapped, good))
    assert r.gate == "G3" and "rot-fields" in r.reason


def test_g3_does_not_count_a_citing_assertion_off_the_target_message(drafting):
    """The dip's refusal cites fields-order and changes under the mutant; with only the
    delegator's messages as targets it is an unrelated assertion and cannot admit the pair."""
    _, built = drafting._build("field-order", FIELD_ORDER["negative"], 1, "negative")
    with pytest.raises(kd.Refused) as e:
        drafting._catch("field-order", built, [0, 1])
    assert e.value.gate == "G3" and "fields-order" in e.value.reason
    assert drafting._catch("field-order", built, [2]) == "MUST"


def test_g3_counts_the_key_state_a_target_message_leaves(drafting):
    """Only the state of a target message's identifier counts: the delegate's key state does,
    the delegator's does not."""
    _, built = drafting._build("field-order", FIELD_ORDER["positive"], 2, "positive")
    states = [a for a in built[0]["assertions"] if a["check"] == "key_state"]
    assert len(states) == 2 and states[0]["aid"] != states[1]["aid"]
    delegate = {states[1]["aid"]}
    assert drafting._on_target(states[1], [2], delegate) is True
    assert drafting._on_target(states[0], [2], delegate) is False
    on_message = [a for a in built[0]["assertions"] if a.get("message") is not None]
    assert {drafting._on_target(a, [2], delegate) for a in on_message} == {True, False}


def test_g3_records_a_catch_only_by_should(drafting):
    late = scenario([ev("icp", "icp", keys=["a0"], next=["a1"], s=2)],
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


def fake_model(monkeypatch, *answers):
    """Stands in for call_model: answers from a list, raising any exception in it."""
    calls = []

    def call(model, prompt, timeout):
        calls.append((model, prompt, timeout))
        out = answers[len(calls) - 1]
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(kd, "call_model", call)
    return calls


def test_a_drafted_target_is_admitted_or_refused_with_the_answer_kept(drafting, monkeypatch):
    calls = fake_model(monkeypatch, answer(FIELD_ORDER), b"I cannot help with that.")
    admitted = drafting.draft("field-order", "claude", 30)
    assert admitted.admitted and admitted.level == "MUST" and admitted.raw == answer(FIELD_ORDER)
    assert admitted.drafts["rationale"] == FIELD_ORDER["rationale"]
    assert calls[0][0] == "claude" and "field-order" in calls[0][1]
    refused = drafting.draft("field-order", "claude", 30)
    assert not refused.admitted and refused.gate == "answer" and not refused.error
    assert refused.raw == b"I cannot help with that."


def test_a_model_error_is_recorded_against_its_target(drafting, monkeypatch):
    fake_model(monkeypatch, GeneratorError("claude could not be started", kd.E_MODEL_MISSING))
    v = drafting.draft("field-order", "claude", 30)
    assert v.error and v.gate == "model" and v.code == kd.E_MODEL_MISSING and v.raw is None


# --- Targets ---------------------------------------------------------------------------------


def test_the_default_targets_are_the_uncaught_mutants_that_are_not_shadowed(t, monkeypatch):
    rows = {"caught": {"must": ["KERI-1"], "other": [], "shadowed": None},
            "should": {"must": [], "other": ["KERI-2"], "shadowed": None},
            "shadowed": {"must": [], "other": [], "shadowed": ("x", "y")},
            "gap-b": {"must": [], "other": [], "shadowed": None},
            "gap-a": {"must": [], "other": [], "shadowed": None}}
    monkeypatch.setattr(kd.kmu, "run", lambda t, root: {"mutants": rows, "unmutated": []})
    assert kd.targets(t, ROOT, None) == ["gap-b", "gap-a"]


def test_a_mutant_whose_keys_a_disputed_case_cites_is_held_back_with_those_cases():
    held = kd.held_back(ROOT)
    assert held["trait-inception-only"] == ["KERI-0123", "KERI-0124", "KERI-0125", "KERI-0126"]
    assert held["witness-transferable"] == ["KERI-0108"]
    # Its citing cases are active; and no draft case holds a target back.
    assert "nontransferable" not in held
    assert all(cid.startswith("KERI-") for ids in held.values() for cid in ids)


def test_a_held_back_target_is_reported_and_the_model_never_asked(t, monkeypatch, tmp_path):
    asked = fake_model(monkeypatch, answer(FIELD_ORDER))
    out = tmp_path / "run"
    status = kd.main(["--mutant", "trait-inception-only", "--mutant", "field-order",
                      "--out", str(out)])
    assert status == 0
    assert len(asked) == 1  # only for field-order
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "1 of 1 targets admitted" in report and "1 held back" in report
    held = report.split("## Held back")[1]
    assert "`trait-inception-only`" in held and "KERI-0123, KERI-0124" in held
    assert "disputed" in held
    assert not (out / "trait-inception-only.answer.txt").exists()


def test_a_report_with_nothing_held_back_says_so():
    v = kd.Verdict("sn", "claude", gate="answer", reason="unparseable: no")
    assert "No target was held back." in kd.render([v], "claude", "2026-12-21")


def test_named_targets_are_checked_and_kept_in_order(t):
    assert kd.targets(t, ROOT, ["sn", "d-i", "sn"]) == ["sn", "d-i"]
    with pytest.raises(GeneratorError) as e:
        kd.targets(t, ROOT, ["sn", "no-such"])
    assert e.value.code == kd.E_MUTANT and "no-such" in str(e.value)


# --- Writing the drafts ----------------------------------------------------------------------


def test_the_report_warns_that_codex_is_isolated_only_by_instruction():
    v = kd.Verdict("sn", "codex", gate="answer", reason="unparseable: no")
    assert "isolation by instruction: the codex sandbox can read files" in kd.render(
        [v], "codex", "2026-12-18").lower()
    assert "isolation by instruction" not in kd.render([v], "claude", "2026-12-18").lower()


def test_output_is_readable_only_by_its_owner(tmp_path):
    kd._write(tmp_path / "answer.txt", b"unreviewed")
    assert (tmp_path / "answer.txt").stat().st_mode & 0o777 == 0o600


def test_no_output_is_written_through_a_symlink(tmp_path):
    target = tmp_path / "precious.json"
    target.write_text("keep me", encoding="utf-8")
    out = tmp_path / "run"
    out.mkdir()
    (out / "report.md").symlink_to(target)
    with pytest.raises(OSError) as e:
        kd.write(out, [kd.Verdict("sn", "claude", raw=b"x")], "claude", "2026-12-18")
    assert e.value.errno == errno.ELOOP
    assert target.read_text(encoding="utf-8") == "keep me"


# --- The script ------------------------------------------------------------------------------


def test_the_script_writes_a_report_and_the_admitted_pairs(t, monkeypatch, tmp_path, capsys):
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


def test_the_report_lists_model_gaps_and_errors(t, monkeypatch, tmp_path):
    padded = ev("ixn1", "ixn", tamper={"fields": {"set": {"s": "01"}}})
    gap = scenario([ICP, padded], [msg("icp", ["a0"]), msg("ixn1", ["a0"])])
    fake_model(monkeypatch, answer({**FIELD_ORDER, "negative": gap}),
               GeneratorError("codex did not answer", kd.E_MODEL_TIMEOUT))
    out = tmp_path / "run"
    status = kd.main(["--mutant", "sn", "--mutant", "d-i", "--model", "codex",
                      "--timeout", "5", "--out", str(out)])
    assert status == 2
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "## Model gaps" in report and "`sn`" in report.split("## Model gaps")[1]
    assert kd.E_MODEL_TIMEOUT in report and "codex" in report


def test_a_model_that_cannot_be_started_fails_the_run_permanently(t, monkeypatch, tmp_path):
    fake_model(monkeypatch, GeneratorError("claude could not be started", kd.E_MODEL_MISSING))
    assert kd.main(["--mutant", "sn", "--out", str(tmp_path / "run")]) == 3
    assert kd.E_MODEL_MISSING in (tmp_path / "run" / "report.md").read_text(encoding="utf-8")


def test_the_default_output_folder_is_dated_under_ignored(t, monkeypatch, tmp_path):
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


def test_an_unknown_mutant_is_refused(t, capsys):
    assert kd.main(["--mutant", "no-such"]) == 3
    assert kd.E_MUTANT in capsys.readouterr().err


def test_an_unavailable_specification_is_retryable(monkeypatch, capsys):
    def unavailable(pin=None):
        raise spec_source.SpecUnavailable("e.env.kcs-spec.r", "the text could not be fetched")

    monkeypatch.setattr(kd.spec_source, "load_spec", unavailable)
    assert kd.main(["--mutant", "sn"]) == 2
    assert "could not be fetched" in capsys.readouterr().err


def test_cases_that_cannot_be_read_are_refused(t, monkeypatch, capsys):
    def broken(root):
        raise ValueError("not JSON")

    monkeypatch.setattr(kd.kmu, "_cases", broken)
    assert kd.main(["--mutant", "sn"]) == 3
    assert "not JSON" in capsys.readouterr().err


@pytest.mark.parametrize("make, code", [
    (lambda tmp: tmp / "file" / "run", "E_OUT_BLOCKED"),  # a regular file in the way
    (lambda tmp: tmp / "linked", "E_OUT_LINK"),  # report.md is a symlink
])
def test_a_report_that_cannot_be_written_is_a_permanent_coded_error(t, monkeypatch, tmp_path,
                                                                     capsys, make, code):
    fake_model(monkeypatch, b"no idea")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    (tmp_path / "linked").mkdir()
    (tmp_path / "linked" / "report.md").symlink_to(tmp_path / "file")
    assert kd.main(["--mutant", "sn", "--out", str(make(tmp_path))]) == 4
    err = capsys.readouterr().err
    assert getattr(kd, code) in err and getattr(kd, code).endswith(".f")
    assert (tmp_path / "file").read_text(encoding="utf-8") == "x"


def test_a_report_that_cannot_be_written_for_now_is_retryable(t, monkeypatch, tmp_path, capsys):
    fake_model(monkeypatch, b"no idea")

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(kd, "write", full)
    assert kd.main(["--mutant", "sn", "--out", str(tmp_path / "run")]) == 4
    assert kd.E_OUT in capsys.readouterr().err


def test_the_prompt_gives_each_key_its_json_type_as_the_scenarios_use_it(drafting):
    used = kd._keys_used(kd.ROOT)
    assert used["event"]["s"] == [used["event"]["s"][0]] and used["event"]["s"][0].startswith("integer")
    assert used["event"]["bt"][0].startswith('string, e.g. "')
    assert used["event"]["kt"][-1] == "list"  # a weighted threshold
    assert used["event"]["tamper"] == ["object"]
    prompt = drafting.prompt("said")
    assert "`s` (integer, e.g. " in prompt and "`bt` (string, e.g. " in prompt
