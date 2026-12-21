"""KERI mutation acceptance (this.i 3ereqr27): each check of the reference model has a mutant that
skips it, each mutant changes what the model does on a minimal scenario that exercises its check,
and the committed matrix docs/coverage/keri-mutation.md is what the KERI cases give."""

import ast
import contextlib
import copy
import dataclasses
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import (
    digests,
    encoding,
    keri_build,
    keri_events,
    keri_model,
    keri_mutation,
    regenerate,
    spec_source,
    tables,
)
from generators.spec_tables.errors import E_SCENARIO, GeneratorError, ScenarioError

try:
    CESR_TEXT = spec_source.load_spec()
except spec_source.SpecUnavailable as e:
    if os.environ.get("KCS_REQUIRE_SPEC") == "1":
        raise
    pytest.skip(f"a pinned specification text is unavailable: {e}", allow_module_level=True)

T = tables.load(CESR_TEXT)
REGISTRY = json.loads((ROOT / "scenarios" / "keri" / "clauses.json").read_text())


def ev(name, t, aid="A", **kw):
    return {"name": name, "aid": aid, "t": t, **kw}


def msg(event, sigs, **kw):
    return {"event": event, "sigs": sigs, **kw}


ICP = ev("icp", "icp", keys=["a0"], next=["a1"])
SIGNED = msg("icp", ["a0"])
DELEGATOR = ev("Dicp", "icp", aid="D", keys=["d0"], next=["d1"])
DIP = ev("Edip", "dip", aid="E", delegator="D", keys=["e0"], next=["e1"])
# The delegated supersession of KERI-0177: Edrt1b supersedes Edrt1 under rule B1.
B1 = ([DELEGATOR, ev("Dixn1", "ixn", aid="D", a=[{"event": "Edip"}]),
       ev("Dixn2", "ixn", aid="D", a=[{"event": "Edrt1"}]),
       ev("Dixn3", "ixn", aid="D", a=[{"event": "Edrt1b"}]), DIP,
       ev("Edrt1", "drt", aid="E", keys=["e1"], next=["e2"]),
       ev("Edrt1b", "drt", aid="E", prior="Edip", keys=["e1"], next=["e2b"])],
      [msg("Dicp", ["d0"]), msg("Dixn1", ["d0"]), msg("Edip", ["e0"], source_seal="Dixn1"),
       msg("Dixn2", ["d0"]), msg("Dixn3", ["d0"]), msg("Edrt1", ["e1"], source_seal="Dixn2"),
       msg("Edrt1b", ["e1"], source_seal="Dixn3")])



def _di_differs():
    """An inception whose SAID is the digest of its body with both d and i dummied, as a
    self-addressing inception's is, but whose i is another digest: only the d-i check refuses it,
    and the event builder cannot make it."""
    eb = keri_events.EventBuilder(T, [ICP])
    icp = eb.event("icp")
    fields = dict(icp.body)
    fields["d"] = fields["i"] = keri_events.DUMMY
    said = encoding.primitive(T, digests.DEFAULT,
                              digests.raw(digests.DEFAULT, keri_events.sized(fields)))
    fields["d"], fields["i"] = said, keri_events.label_digest(T, "other-prefix")
    raw = keri_events.sized(fields)
    forged = dataclasses.replace(icp, raw=raw, body=fields, said=said, pre=fields["i"])
    return keri_events.V2.prefix + raw + eb.attachments(forged, {"sigs": ["a0"]}).encode()


# For each mutant, a minimal scenario that exercises its check: events and deliveries (or a
# function giving the streams), and the keep policy under which the mutant must change what an
# adapter would report, unless the mutant is declared shadowed.
MINIMAL = {
    "ilk": ([ICP, ev("ixn1", "ixn", tamper={"fields": {"set": {"t": "ixx"}}})],
            [SIGNED, msg("ixn1", ["a0"])], "all"),
    "field-order": ([{**ICP, "tamper": {"fields": {"swap": ["kt", "k"]}}}], [SIGNED], "all"),
    "said": ([ICP, ev("ixn1", "ixn", tamper={"d": "other"})], [SIGNED, msg("ixn1", ["a0"])],
             "all"),
    "d-i": (lambda: [_di_differs()], None, "all"),
    "inception-sn": ([{**ICP, "s": 1}], [SIGNED], "all"),
    "sn": ([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"], s=0)],
           [msg("rot1", ["a1"]), SIGNED], "all"),
    "sn-max": ([ICP, ev("ixn1", "ixn", s=keri_model.MAX_SN + 2)],
               [SIGNED, msg("ixn1", ["a0"])], "all"),
    "trait-inception-only": ([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"], c=["EO"])],
                             [SIGNED, msg("rot1", ["a1"])], "all"),
    "empty-keys": ([{**ICP, "keys": []}], [msg("icp", [{"key": "a0", "index": 0}])], "all"),
    "backer-duplicate": ([{**ICP, "wits": ["w1", "w1"], "bt": "2"}],
                         [msg("icp", ["a0"], wigs=[{"key": "w1", "index": 0},
                                                   {"key": "w1", "index": 1}])], "all"),
    "witness-transferable": ([{**ICP, "wits": ["w1"], "bt": "1",
                               "tamper": {"transferable_wits": ["w1"]}}],
                             [msg("icp", ["a0"], wigs=["w1"])], "all"),
    "backer-threshold": ([{**ICP, "wits": ["w1"], "bt": "2"}],
                         [msg("icp", ["a0"], wigs=["w1"])], "all"),
    "unsigned": ([ICP, ev("ixn1", "ixn")], [msg("ixn1", []), SIGNED], "all"),
    "unverified": ([ICP], [msg("icp", [{"key": "a0", "forged": True}])], "all"),
    "nontransferable": ([{**ICP, "prefix": "nontransferable", "next": []}, ev("ixn1", "ixn")],
                        [SIGNED, msg("ixn1", ["a0"])], "all"),
    "abandoned": ([ICP, ev("rot1", "rot", keys=["a1"], next=[], nt="0"), ev("ixn2", "ixn")],
                  [SIGNED, msg("rot1", ["a1"]), msg("ixn2", ["a1"])], "all"),
    "establishment-only": ([{**ICP, "c": ["EO"]}, ev("ixn1", "ixn")],
                           [SIGNED, msg("ixn1", ["a0"])], "all"),
    "do-not-delegate": ([{**DELEGATOR, "c": ["DND"]},
                         ev("Dixn1", "ixn", aid="D", a=[{"event": "Edip"}]), DIP],
                        [msg("Dicp", ["d0"]), msg("Dixn1", ["d0"]),
                         msg("Edip", ["e0"], source_seal="Dixn1")], "all"),
    "supersede-refused": ([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"]),
                           ev("rot1b", "rot", prior="icp", keys=["a1"], next=["a3"])],
                          [SIGNED, msg("rot1", ["a1"]), msg("rot1b", ["a1"])], "all"),
    "prior-digest": ([ICP, ev("ixn1", "ixn", tamper={"p": "other"})],
                     [SIGNED, msg("ixn1", ["a0"])], "all"),
    "pre-rotation": ([ICP, ev("rot1", "rot", keys=["x"], next=["x2"])],
                     [SIGNED, msg("rot1", [{"key": "x", "code": "A"}])], "thresholds"),
    "prior-next-threshold": ([{**ICP, "next": ["a1", "b1"], "nt": "2"},
                              ev("rot1", "rot", keys=["a1", "b1"], next=["a2"], kt="1")],
                             [SIGNED, msg("rot1", ["a1"])], "all"),
    "rotation-threshold": ([{**ICP, "next": ["a1", "b1"], "nt": "1"},
                            ev("rot1", "rot", keys=["a1", "b1"], next=["a2"], kt="2")],
                           [SIGNED, msg("rot1", ["a1"])], "all"),
    "signing-threshold": ([{**ICP, "keys": ["a0", "b0"], "kt": "2"}], [SIGNED], "all"),
    "escrow-thresholds": ([{**ICP, "keys": ["a0", "b0"], "kt": "2"}], [SIGNED], "thresholds"),
    "witness-threshold": ([{**ICP, "wits": ["w1"], "bt": "1"}], [SIGNED], "all"),
    "delegation": ([DELEGATOR, DIP], [msg("Dicp", ["d0"]), msg("Edip", ["e0"])], "all"),
    "receipt-unverified": ([{**ICP, "wits": ["w1"], "bt": "1"}, ev("ixn1", "ixn")],
                           [msg("icp", ["a0"], wigs=["w1"]), msg("ixn1", ["a0"]),
                            {"receipt": "icp", "wigs": [{"key": "w1", "over": "ixn1"}]}],
                           "all"),
    "conflict": ([ICP, ev("ixn1", "ixn"), ev("ixn1b", "ixn", prior="icp", a=[{"event": "icp"}])],
                 [SIGNED, msg("ixn1", ["a0"]), msg("ixn1b", ["a0"])], "all"),
    "recovery": ([ICP, ev("ixn1", "ixn"), ev("rot1", "rot", prior="icp", keys=["a1"],
                                              next=["a2"])],
                 [SIGNED, msg("ixn1", ["a0"]), msg("rot1", ["a1"])], "all"),
    "recovery-delegated": (*B1, "all"),
    "wit-list-order": ([{**ICP, "wits": ["w1", "w2"]},
                        ev("rot1", "rot", keys=["a1"], next=["a2"], br=["w1"], ba=["w1"])],
                       [SIGNED, msg("rot1", ["a1"])], "all"),
    "controlling-keys": ([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"]), ev("ixn2", "ixn")],
                         [SIGNED, msg("rot1", ["a1"]), msg("ixn2", ["a1"])], "all"),
    "accepts-nothing": ([ICP], [SIGNED], "all"),
}


def _streams(events, deliveries):
    if callable(events):
        return events()
    eb = keri_events.EventBuilder(T, events)
    return [eb.message(d).stream for d in deliveries]


def observe(name, policy=None):
    """What the model does with a mutant's scenario: the graded reading an adapter would report
    for every key event (receipts are graded only through their event) and every key state, and
    the model's internal step and reason for each message."""
    events, deliveries, default = MINIMAL[name]
    m = keri_model.run(T, _streams(events, deliveries), policy or default)
    result = keri_mutation._result(m)
    graded = ([r for r, p in zip(result["dispositions"], m.parsed, strict=True) if p.ilk != "rct"],
              result["key_states"])
    return graded, [[a.tag, b.tag] for a, b in zip(m.initial, m.outcome, strict=True)]


def test_every_mutant_has_a_minimal_scenario():
    assert set(MINIMAL) == set(keri_mutation.MUTANTS)


@pytest.mark.parametrize("name", sorted(MINIMAL))
def test_each_mutant_changes_the_graded_reading_or_is_declared_shadowed(name):
    mutant = keri_mutation.MUTANTS[name]
    graded, tags = observe(name)
    with mutant.make():
        mutated_graded, mutated_tags = observe(name)
    if mutant.shadowed is None:
        assert mutated_graded != graded
    else:
        # A shadowed mutant changes what the model does, and another check then refuses the
        # message, so nothing an adapter reports changes.
        assert mutated_graded == graded and mutated_tags != tags
    # The mutant is undone when it ends.
    assert observe(name) == (graded, tags)


def test_a_shadowed_mutant_names_a_check_and_says_why():
    checks = set(keri_mutation.MUTANTS) | set(keri_mutation.EXEMPT)
    shadowed = {n for n, m in keri_mutation.MUTANTS.items() if m.shadowed}
    assert shadowed == {"ilk", "empty-keys", "receipt-unverified"}
    for name in shadowed:
        check, why = keri_mutation.MUTANTS[name].shadowed
        assert check in checks and check != name and why.endswith("."), name


def test_every_mutant_is_keyed_by_names_the_registry_defines():
    known = set(REGISTRY["clauses"]) | set(REGISTRY["inferences"])
    for name, mutant in keri_mutation.MUTANTS.items():
        assert set(mutant.clauses) <= known, name
        assert mutant.what and mutant.what[0].islower() and not mutant.what.endswith("."), name


def test_a_mutant_named_by_a_refusal_reason_is_keyed_by_the_clause_the_builder_grades_it_by():
    for name, mutant in keri_mutation.MUTANTS.items():
        if name in keri_build.VALUE_CLAUSES:
            clause, inferred = keri_build.VALUE_CLAUSES[name]
            assert {clause, inferred} - {None} <= set(mutant.clauses), name
        elif name in keri_build.NOT_SEEN_CLAUSES:
            assert keri_build.NOT_SEEN_CLAUSES[name] in mutant.clauses, name


def test_the_field_order_mutant_is_credited_only_with_the_clause_about_order():
    assert keri_mutation.MUTANTS["field-order"].clauses == ("fields-order",)


# --- Every check of the model has a mutant (CR-4) --------------------------------------------

MODEL_SOURCE = ast.parse((ROOT / "generators" / "spec_tables" / "keri_model.py").read_text())
# Outcomes that refuse nothing.
NOT_REFUSALS = {"accepted", "already-seen", "delivered", "supersedes", "supersedes-*"}
REASON_FUNCTIONS = ("intrinsic", "_establishment_values", "_forbidden", "_not_yet")


def _calls(name):
    return lambda node: (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                         and node.func.id == name)


def _strings(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value.split(":")[0]
    elif isinstance(node, ast.JoinedStr):
        first = node.values[0].value  # f"supersedes-{rule}", f"unparseable: {e}"
        yield first + "*" if first.endswith("-") else first.split(":")[0]
    elif isinstance(node, ast.IfExp):
        yield from _strings(node.body)
        yield from _strings(node.orelse)


def _model_reasons() -> set[str]:
    """Every refusal reason keri_model can give, read from its source: what the step-1, step-3
    and step-4 functions return, the reason of every Outcome it builds, and the error of every
    Parsed it builds."""
    reasons = set()
    for node in ast.walk(MODEL_SOURCE):
        if isinstance(node, ast.FunctionDef) and node.name in REASON_FUNCTIONS:
            for inner in ast.walk(node):
                if isinstance(inner, (ast.Return, ast.Assign)) and inner.value is not None:
                    reasons.update(_strings(inner.value))
        if _calls("Outcome")(node) and len(node.args) == 3:
            reasons.update(_strings(node.args[2]))
        if _calls("Parsed")(node):
            for keyword in node.keywords:
                if keyword.arg == "error":
                    reasons.update(_strings(keyword.value))
    return reasons


def _enforced_names() -> tuple[set[str], int]:
    """The literal names keri_model passes to enforced(), and how many calls pass a computed
    one."""
    literal, computed = set(), 0
    for node in ast.walk(MODEL_SOURCE):
        if _calls("enforced")(node):
            arg = node.args[0]
            if isinstance(arg, ast.Constant):
                literal.add(arg.value)
            else:
                computed += 1
    return literal, computed


@pytest.fixture(scope="module")
def recorded():
    """Every name the model passes to enforced() while it reads every active case and every
    mutant's scenario, under every keep policy."""
    names = set()

    def recorder(name):
        names.add(name)
        return True

    streams = [[bytes.fromhex(m["stream"]) for m in c["input"]["messages"]]
               for c in keri_mutation._cases(ROOT)]
    streams += [_streams(e, d) for e, d, _ in MINIMAL.values()]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(keri_model, "enforced", recorder)
        for one in streams:
            for policy in keri_model.POLICIES:
                keri_model.run(T, one, policy)
    return names


def test_every_check_the_model_names_has_a_mutant(recorded):
    hooks = {n for n, m in keri_mutation.MUTANTS.items() if m.check}
    literal, computed = _enforced_names()
    assert computed == 1  # _forbidden's nontransferable-or-abandoned, which the recorder sees
    assert literal | recorded <= hooks
    assert hooks <= literal | recorded


def test_every_refusal_reason_the_model_gives_has_a_mutant_or_an_exemption():
    reasons = _model_reasons() - NOT_REFUSALS
    assert {"out-of-order", "fields", "unparseable", "conflict"} <= reasons
    uncovered = reasons - set(keri_mutation.MUTANTS) - set(keri_mutation.EXEMPT)
    assert uncovered == set()
    for name, why in keri_mutation.EXEMPT.items():
        assert name in reasons and name not in keri_mutation.MUTANTS and why.endswith("."), name


# --- The matrix --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def matrix():
    return keri_mutation.run(T, ROOT)


def test_the_matrix_has_a_row_per_mutant_drawn_from_the_active_cases(matrix):
    active = {c["id"] for c in keri_mutation._cases(ROOT)}
    assert active and all(c["status"] == "active" for c in keri_mutation._cases(ROOT))
    assert set(matrix["mutants"]) == set(keri_mutation.MUTANTS)
    for name, row in matrix["mutants"].items():
        assert set(row["cases"]) | set(row["must"]) | set(row["other"]) <= active, name
        assert not set(row["must"]) & set(row["other"]), name
        assert row["clauses"] == list(keri_mutation.MUTANTS[name].clauses)


def test_safety_checks_are_caught_by_a_must_assertion(matrix):
    for name in ("said", "unverified", "establishment-only", "delegation", "signing-threshold",
                 "witness-threshold", "prior-next-threshold"):
        assert matrix["mutants"][name]["must"], name
    assert matrix["mutants"]["accepts-nothing"]["other"]  # the liveness assertions


def test_the_committed_matrix_is_what_the_cases_give(matrix):
    committed = (ROOT / keri_mutation.DOC).read_text(encoding="utf-8")
    assert committed == keri_mutation.render(matrix)


def test_the_matrix_lists_every_registry_clause_and_inference(matrix):
    text = keri_mutation.render(matrix)
    mutated = {k for row in matrix["mutants"].values() for k in row["clauses"]}
    for key in (*REGISTRY["clauses"], *REGISTRY["inferences"]):
        assert f"`{key}`" in text, key
        assert (key in mutated) != (key in matrix["unmutated"]), key


def _row(**kw):
    return {"clauses": ["said"], "mutant": "does x", "cases": [], "must": [], "other": [],
            "unmodelled": {}, "shadowed": None, **kw}


def test_the_rendered_matrix_says_how_each_mutant_is_caught(monkeypatch):
    text = keri_mutation.render({"mutants": {"m": _row()}, "unmutated": []})
    assert "| `said` | `m`: does x | none | none | none |" in text
    assert "- `m` (`said`): does x" in text
    assert "Every clause and inference in the registry has a mutant." in text
    assert "No mutant is caught only by SHOULD or INTEROP assertions." in text
    assert "No mutant is shadowed." in text
    shadowed = _row(shadowed=("unverified", "Another check refuses it."))
    should = _row(cases=["KERI-0001"], other=["KERI-0001"], unmodelled={"KERI-0002": ["none"]})
    must = _row(cases=["KERI-0003"], must=["KERI-0003"])
    monkeypatch.setattr(keri_mutation, "BELOW_MUST", {"o": "The text says should."})
    text = keri_mutation.render({"mutants": {"s": shadowed, "o": should, "m": must},
                                 "unmutated": ["one-kel"]})
    assert "| `s`: does x | none | shadowed by `unverified` |  |" in text
    assert ("| none | KERI-0001; not modelled under the variant: KERI-0002 (none) |" in text)
    assert "| KERI-0003 | none |" in text
    assert "- `s` (`said`), shadowed by `unverified`: Another check refuses it." in text
    assert "- `o` (`said`): does x. Graded below MUST because the text says should." in text
    assert "Every mutant that is not shadowed is caught by at least one case." in text
    assert "- `one-kel`" in text
    for name, why in keri_mutation.EXEMPT.items():
        assert f"- `{name}`: {why}" in text


def test_every_variant_caught_only_below_must_says_why_and_no_other_does(matrix):
    below = {name for name, row in matrix["mutants"].items() if row["other"] and not row["must"]}
    assert below and below == set(keri_mutation.BELOW_MUST)
    for name, why in keri_mutation.BELOW_MUST.items():
        assert why.endswith(".") and why[0].isupper(), name


@pytest.mark.parametrize("reasons, problem", [
    ({}, "is caught only by SHOULD or INTEROP assertions, and BELOW_MUST says nothing"),
    ({"o": "It is.", "m": "It was."}, "is caught by a MUST assertion, so BELOW_MUST"),
    ({"o": "It is.", "n": "It was."}, "is caught by no case, so BELOW_MUST"),
])
def test_a_missing_or_stale_reason_is_refused(monkeypatch, reasons, problem):
    monkeypatch.setattr(keri_mutation, "BELOW_MUST", reasons)
    rows = {"o": _row(cases=["KERI-0001"], other=["KERI-0001"]),
            "m": _row(cases=["KERI-0003"], must=["KERI-0003"]), "n": _row()}
    with pytest.raises(GeneratorError) as e:
        keri_mutation.render({"mutants": rows, "unmutated": []})
    assert e.value.code == keri_mutation.E_REASON and problem in str(e.value)


def test_a_variant_that_changes_nothing_is_caught_by_nothing(monkeypatch):
    monkeypatch.setitem(keri_mutation.MUTANTS, "said", keri_mutation.Mutant(
        ("act-as-verifier",), "is the reference model", contextlib.nullcontext))
    row = keri_mutation.run(T, ROOT, only={"said"})["mutants"]["said"]
    assert row["cases"] and row["must"] == [] and row["other"] == []


def test_a_policy_the_variant_leads_outside_the_model_is_not_modelled_and_the_rest_count(
        monkeypatch):
    @contextlib.contextmanager
    def strays():
        evaluate = keri_model.Model.evaluate

        def wrong(self, index):
            if self.policy == "none":
                raise ScenarioError("not modelled")
            out = evaluate(self, index)
            return keri_model.Outcome("dropped", out.step, "x") if out.state == "seen" else out

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(keri_model.Model, "evaluate", wrong)
            yield

    monkeypatch.setitem(keri_mutation.MUTANTS, "said",
                        keri_mutation.Mutant(("act-as-verifier",), "strays", strays))
    row = keri_mutation.run(T, ROOT, only={"said"})["mutants"]["said"]
    ids = sorted(c["id"] for c in keri_mutation._cases(ROOT))
    assert row["unmodelled"] == {cid: ["none"] for cid in ids}
    assert row["other"]  # the liveness assertions still catch it under the other policies


def test_a_case_the_reference_model_does_not_pass_is_refused(monkeypatch):
    real = keri_mutation._cases

    def wrong(root):
        cases = copy.deepcopy(real(root))
        a = next(a for a in cases[0]["assertions"] if a["check"] == "disposition")
        a["expected"] = "pending" if a["expected"] != "pending" else "seen"
        return cases

    monkeypatch.setattr(keri_mutation, "_cases", wrong)
    with pytest.raises(ScenarioError, match="kcs-scenario.*reference model fails"):
        keri_mutation.run(T, ROOT, only={"said"})


def test_a_mutant_that_cannot_read_a_case_is_refused(monkeypatch):
    @contextlib.contextmanager
    def broken():
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(keri_model.Model, "evaluate", lambda self, index: 1 / 0)
            yield

    monkeypatch.setitem(keri_mutation.MUTANTS, "said",
                        keri_mutation.Mutant(("act-as-verifier",), "breaks", broken))
    with pytest.raises(ScenarioError, match="mutant said cannot read KERI-"):
        keri_mutation.run(T, ROOT, only={"said"})


def test_a_citation_the_registry_does_not_hold_is_refused():
    case = {"id": "KERI-9999", "assertions": [
        {"clause": {"section": "Nowhere", "quote": "Not a sentence."}}]}
    with pytest.raises(ScenarioError, match="KERI-9999 cites a sentence"):
        keri_mutation._citations(case, keri_mutation._index(REGISTRY))


def test_citations_are_read_from_clauses_inferences_and_interop_bases():
    index = keri_mutation._index(REGISTRY)
    said, liveness = REGISTRY["clauses"]["act-as-verifier"], REGISTRY["inferences"]["liveness"]
    case = {"id": "KERI-9999", "assertions": [
        {"clause": said},
        {"clause": REGISTRY["clauses"]["accept-precondition"], "inferred_from": liveness},
        {"basis": {"text": "t", **REGISTRY["clauses"]["one-kel"]}},
        {"basis": keri_build.ESCROW_BASIS},
    ]}
    assert keri_mutation._citations(case, index) == {"act-as-verifier", "accept-precondition",
                                                    "liveness", "one-kel"}


# --- Reading the cases -------------------------------------------------------------------------


def _write_cases(tmp_path, *cases):
    folder = tmp_path / "cases" / "keri"
    folder.mkdir(parents=True)
    for n, case in enumerate(cases, start=1):
        (folder / f"KERI-{n:04d}.json").write_text(json.dumps(case))
    return folder


def _shaped(cid, operation="keri.process", status="active"):
    return {"id": cid, "operation": operation, "status": status}


def test_only_active_keri_process_cases_are_run(tmp_path):
    _write_cases(tmp_path, _shaped("KERI-0001", "exn.verify"), _shaped("KERI-0002"),
                 _shaped("KERI-0003", status="disputed"), _shaped("KERI-0004", status="draft"))
    assert [c["id"] for c in keri_mutation._cases(tmp_path)] == ["KERI-0002"]


def test_a_missing_case_folder_is_refused(tmp_path):
    with pytest.raises(GeneratorError, match="kcs-keri-mutation-cases.*no folder"):
        keri_mutation._cases(tmp_path)


def test_a_case_set_with_no_active_keri_process_case_is_refused(tmp_path):
    _write_cases(tmp_path, _shaped("KERI-0001", "exn.verify"),
                 _shaped("KERI-0002", status="disputed"))
    with pytest.raises(GeneratorError, match="kcs-keri-mutation-cases.*no active keri.process"):
        keri_mutation._cases(tmp_path)


@pytest.mark.parametrize("case,match", [
    ({"operation": "keri.process", "status": "active"}, "no id"),
    ({"id": 7, "operation": "keri.process", "status": "active"}, "no id"),
    ({"id": "KERI-0001", "status": "active"}, "no operation"),
    ({"id": "KERI-0001", "operation": "keri.proces", "status": "active"}, "unknown operation"),
    ({"id": "KERI-0001", "operation": "keri.process"}, "no status"),
    (["not", "a", "case"], "no id"),
])
def test_a_case_without_its_shape_is_refused(tmp_path, case, match):
    _write_cases(tmp_path, case)
    with pytest.raises(GeneratorError, match=f"kcs-keri-mutation-case.*{match}"):
        keri_mutation._cases(tmp_path)


def test_a_case_file_larger_than_the_generator_reads_is_refused(tmp_path):
    folder = _write_cases(tmp_path, _shaped("KERI-0001"))
    (folder / "KERI-0002.json").write_bytes(b" " * (regenerate.MAX_SCENARIO_BYTES + 1))
    with pytest.raises(ScenarioError, match="larger than"):
        keri_mutation._cases(tmp_path)


# --- The script --------------------------------------------------------------------------------


def test_the_script_writes_the_matrix_and_checks_it(matrix, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(keri_mutation, "run", lambda t, root: matrix)
    assert keri_mutation.main(["--check"]) == 0
    monkeypatch.setattr(keri_mutation, "DOC", str(tmp_path / "matrix.md"))
    assert keri_mutation.main(["--check"]) == 1
    assert "is not what the KERI cases give" in capsys.readouterr().err
    (tmp_path / "matrix.md").write_text("stale\n", encoding="utf-8")
    assert keri_mutation.main(["--check"]) == 1
    assert keri_mutation.main([]) == 0
    text = (tmp_path / "matrix.md").read_text(encoding="utf-8")
    assert text.startswith("<!-- Generated by scripts/keri-mutation")
    assert keri_mutation.main(["--check"]) == 0


@pytest.mark.parametrize("make,args,code", [
    (lambda p: p.mkdir(), ["--check"], "e.env.filesystem.kcs-keri-mutation.r"),
    (lambda p: p.write_bytes(b"\xff\xfe"), ["--check"], "e.input.format.kcs-keri-mutation.f"),
    (lambda p: p.mkdir(), [], "e.env.filesystem.kcs-keri-mutation.r"),
])
def test_a_matrix_file_that_cannot_be_read_or_written_is_a_coded_error(
        matrix, tmp_path, monkeypatch, capsys, make, args, code):
    monkeypatch.setattr(keri_mutation, "run", lambda t, root: matrix)
    path = tmp_path / "matrix.md"
    make(path)
    monkeypatch.setattr(keri_mutation, "DOC", str(path))
    assert keri_mutation.main(args) == 3
    err = capsys.readouterr().err
    assert err.startswith(f"{code}: ") and err.rstrip().endswith(".")


@pytest.mark.parametrize("error", [ScenarioError("broken"), ValueError("not JSON"),
                                   KeyError("id"), TypeError("unhashable"),
                                   PermissionError("denied")])
def test_the_script_reports_a_coded_error(monkeypatch, capsys, error):
    def broken(t, root):
        raise error

    monkeypatch.setattr(keri_mutation, "run", broken)
    assert keri_mutation.main(["--check"]) == 3
    assert E_SCENARIO in capsys.readouterr().err
