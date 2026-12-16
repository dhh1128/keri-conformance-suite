"""KERI mutation acceptance (this.i 3ereqr27): each check of the reference model has a mutant that
skips it, each mutant changes what the model does on a minimal scenario that exercises its check,
and the committed matrix docs/coverage/keri-mutation.md is what the KERI cases give."""

import contextlib
import copy
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import (
    keri_build,
    keri_events,
    keri_model,
    keri_mutation,
    regenerate,
    spec_source,
    tables,
)
from generators.spec_tables.errors import E_SCENARIO, ScenarioError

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

# For each mutant, a minimal scenario that exercises its check: events, deliveries and the keep
# policy under which the mutant must read it differently from the reference model.
MINIMAL = {
    "ilk": ([ICP, ev("ixn1", "ixn", tamper={"fields": {"set": {"t": "ixx"}}})],
            [SIGNED, msg("ixn1", ["a0"])], "all"),
    "field-order": ([{**ICP, "tamper": {"fields": {"swap": ["kt", "k"]}}}], [SIGNED], "all"),
    "said": ([ICP, ev("ixn1", "ixn", tamper={"d": "other"})], [SIGNED, msg("ixn1", ["a0"])],
             "all"),
    "d-i": ([{**ICP, "tamper": {"i": "other-prefix"}}], [SIGNED], "all"),
    "inception-sn": ([{**ICP, "s": 1}], [SIGNED], "all"),
    "sn": ([ICP, ev("rot1", "rot", keys=["a1"], next=["a2"], s=0)],
           [SIGNED, msg("rot1", ["a1"])], "all"),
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
    "unsigned": ([ICP], [msg("icp", [])], "all"),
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
                     [SIGNED, msg("rot1", [{"key": "x", "code": "A"}])], "all"),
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


def observe(events, deliveries, policy):
    eb = keri_events.EventBuilder(T, events)
    m = keri_model.run(T, [eb.message(d).stream for d in deliveries], policy)
    return ([[a.state, a.tag, b.state, b.tag] for a, b in zip(m.initial, m.outcome, strict=True)],
            {pre: m.key_state(pre) for pre in m.kels})


def test_every_mutant_has_a_minimal_scenario():
    assert set(MINIMAL) == set(keri_mutation.MUTANTS)


@pytest.mark.parametrize("name", sorted(MINIMAL))
def test_each_mutant_changes_what_the_model_does_on_its_own_scenario(name):
    events, deliveries, policy = MINIMAL[name]
    reference = observe(events, deliveries, policy)
    _, _, make = keri_mutation.MUTANTS[name]
    with make():
        mutated = observe(events, deliveries, policy)
    assert mutated != reference
    # The mutant is undone when it ends.
    assert observe(events, deliveries, policy) == reference


def test_every_mutant_is_keyed_by_names_the_registry_defines():
    known = set(REGISTRY["clauses"]) | set(REGISTRY["inferences"])
    for name, (keys, what, _) in keri_mutation.MUTANTS.items():
        assert set(keys) <= known, name
        assert what and what[0].islower() and not what.endswith("."), name


def test_a_mutant_named_by_a_refusal_reason_is_keyed_by_the_clause_the_builder_grades_it_by():
    for name, (keys, _, _) in keri_mutation.MUTANTS.items():
        if name in keri_build.VALUE_CLAUSES:
            clause, inferred = keri_build.VALUE_CLAUSES[name]
            assert {clause, inferred} - {None} <= set(keys), name
        elif name in keri_build.NOT_SEEN_CLAUSES:
            assert keri_build.NOT_SEEN_CLAUSES[name] in keys, name


@pytest.fixture(scope="module")
def matrix():
    return keri_mutation.run(T, ROOT)


def test_the_matrix_has_a_row_per_mutant_with_cases_drawn_from_the_committed_ones(matrix):
    ids = {c["id"] for c in keri_mutation._cases(ROOT)}
    assert set(matrix["mutants"]) == set(keri_mutation.MUTANTS)
    for name, row in matrix["mutants"].items():
        assert set(row["cases"]) <= ids and set(row["caught_by"]) <= ids, name
        assert row["clauses"] == list(keri_mutation.MUTANTS[name][0])


def test_the_mutants_that_reject_on_a_drop_sentence_are_caught(matrix):
    for name in ("said", "unverified", "establishment-only", "do-not-delegate",
                 "supersede-refused", "trait-inception-only", "delegation", "accepts-nothing"):
        assert matrix["mutants"][name]["caught_by"], name


def test_the_committed_matrix_is_what_the_cases_give(matrix):
    committed = (ROOT / keri_mutation.DOC).read_text(encoding="utf-8")
    assert committed == keri_mutation.render(matrix)


def test_the_matrix_lists_every_registry_clause_and_inference(matrix):
    text = keri_mutation.render(matrix)
    mutated = {k for row in matrix["mutants"].values() for k in row["clauses"]}
    for key in (*REGISTRY["clauses"], *REGISTRY["inferences"]):
        assert f"`{key}`" in text, key
        assert (key in mutated) != (key in matrix["unmutated"]), key


def test_the_rendered_matrix_says_what_is_uncaught():
    row = {"clauses": ["said"], "mutant": "does x", "cases": [], "caught_by": [],
           "unmodelled": []}
    text = keri_mutation.render({"mutants": {"m": row}, "unmutated": []})
    assert "| `said` | `m`: does x | none | none |" in text
    assert "- `m` (`said`): does x" in text
    assert "Every clause and inference in the registry has a mutant." in text
    caught = {**row, "cases": ["KERI-0001"], "caught_by": ["KERI-0001"],
              "unmodelled": ["KERI-0002"]}
    text = keri_mutation.render({"mutants": {"m": caught}, "unmutated": ["one-kel"]})
    assert "| KERI-0001; not modelled under the variant: KERI-0002 |" in text
    assert "Every mutant is caught by at least one case." in text
    assert "- `one-kel`" in text


def test_a_variant_that_changes_nothing_is_caught_by_nothing(monkeypatch):
    monkeypatch.setitem(keri_mutation.MUTANTS, "said",
                        (("act-as-verifier",), "is the reference model", contextlib.nullcontext))
    row = keri_mutation.run(T, ROOT, only={"said"})["mutants"]["said"]
    assert row["cases"] and row["caught_by"] == []


def test_a_case_the_variant_leads_outside_the_model_is_listed_as_not_modelled(monkeypatch):
    @contextlib.contextmanager
    def unmodelled():
        with pytest.MonkeyPatch.context() as mp:
            def evaluate(self, index):
                raise ScenarioError("not modelled")
            mp.setattr(keri_model.Model, "evaluate", evaluate)
            yield

    monkeypatch.setitem(keri_mutation.MUTANTS, "said",
                        (("act-as-verifier",), "strays", unmodelled))
    row = keri_mutation.run(T, ROOT, only={"said"})["mutants"]["said"]
    assert row["caught_by"] == []
    assert row["unmodelled"] == sorted(c["id"] for c in keri_mutation._cases(ROOT))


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

    monkeypatch.setitem(keri_mutation.MUTANTS, "said", (("act-as-verifier",), "breaks", broken))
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


def test_only_keri_process_cases_are_run_and_their_files_are_bounded(tmp_path):
    cases = tmp_path / "cases" / "keri"
    cases.mkdir(parents=True)
    (cases / "KERI-0001.json").write_text(json.dumps({"id": "KERI-0001",
                                                      "operation": "exn.verify"}))
    (cases / "KERI-0002.json").write_text(json.dumps({"id": "KERI-0002",
                                                      "operation": "keri.process"}))
    assert [c["id"] for c in keri_mutation._cases(tmp_path)] == ["KERI-0002"]
    (cases / "KERI-0003.json").write_bytes(b" " * (regenerate.MAX_SCENARIO_BYTES + 1))
    with pytest.raises(ScenarioError, match="larger than"):
        keri_mutation._cases(tmp_path)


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


@pytest.mark.parametrize("error", [ScenarioError("broken"), ValueError("not JSON"),
                                   KeyError("id"), TypeError("unhashable"),
                                   PermissionError("denied")])
def test_the_script_reports_a_coded_error(monkeypatch, capsys, error):
    def broken(t, root):
        raise error

    monkeypatch.setattr(keri_mutation, "run", broken)
    assert keri_mutation.main(["--check"]) == 3
    assert E_SCENARIO in capsys.readouterr().err
