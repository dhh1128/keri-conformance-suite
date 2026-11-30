"""sedi-1's mutation acceptance (test-plan item 15): each choice's wrong variant of the reference
model changes the outcome of at least one case resting on that choice, and the committed matrix
docs/sedi/sedi-mutation.md is what the scenarios generate."""

import contextlib
import os
import pathlib
from unittest import mock

import pytest

from generators.spec_tables import regenerate, sedi_mutation, spec_source, tables
from generators.spec_tables.errors import E_SCENARIO, ScenarioError

ROOT = pathlib.Path(__file__).resolve().parent.parent

try:
    CESR_TEXT = spec_source.load_spec()
except spec_source.SpecUnavailable as e:
    if os.environ.get("KCS_REQUIRE_SPEC") == "1":
        raise
    pytest.skip(f"a pinned specification text is unavailable: {e}", allow_module_level=True)

T = tables.load(CESR_TEXT)


@pytest.fixture(scope="module")
def matrix():
    return sedi_mutation.run(T, ROOT)


def test_every_choice_with_cases_has_a_mutant_its_cases_catch(matrix):
    for choice, row in matrix.items():
        if row["cases"]:
            assert row["mutant"], choice
            assert row["caught_by"], f"no case resting on {choice} catches its mutant"
            assert set(row["caught_by"]) <= set(row["cases"]), choice


def test_the_committed_matrix_is_what_the_scenarios_generate(matrix):
    committed = (ROOT / sedi_mutation.DOC).read_text(encoding="utf-8")
    assert committed == sedi_mutation.render(matrix)


def test_a_variant_that_changes_nothing_is_caught_by_nothing(monkeypatch):
    monkeypatch.setitem(sedi_mutation.MUTANTS, "revoked",
                        ("is the reference model", contextlib.nullcontext))
    row = sedi_mutation.run(T, ROOT, only={"revoked"})["revoked"]
    assert row["cases"] and row["caught_by"] == []


def test_the_aggregate_mutant_reads_a_plain_credential_as_the_model_does():
    from generators.spec_tables import sedi_model as sm
    plain = {"a": {"d": "E", "i": "EIssuee"}}
    assert sedi_mutation._issuee_at_first_block(plain, sm.issuee) == "EIssuee"
    assert sedi_mutation._issuee_at_first_block({"A": ["agid", {"i": "x"}]}, sm.issuee) is ...


def test_the_precedence_mutant_reverses_each_tables_middle_step():
    from generators.spec_tables import sedi_model as sm
    wrong = sedi_mutation._precedence_reversed
    both = [sm.INVALID, sm.INCOMPLETE]
    assert wrong(both) == sm.INCOMPLETE != sm.combine(both)
    assert wrong(both, "OR") == sm.INVALID != sm.combine(both, "OR")
    assert wrong([sm.INCOMPLETE, sm.VALID], "OR") == sm.VALID
    assert wrong([sm.INVALID]) == sm.INVALID and wrong([sm.VALID]) == sm.VALID


def test_the_dropping_mutant_lets_the_models_tables_combine_what_is_left():
    """Dropping a check must not read an OR as an AND: an absent alternative beside a failed one
    stays incomplete when an unrelated check is dropped, and dropping either alternative's
    absence or failure lets the other decide."""
    from sedi_world import cred, edge, world

    from generators.spec_tables import acdc_build as ab
    from generators.spec_tables import sedi_model as sm
    t = tables.load(spec_source.load_spec())
    creds = {"F": cred("Q", "I"), "G": cred("R", "I", states=("issued", "revoked")),
             "N": cred("I", "H", e={"d": "", "o": "OR", "f": edge("F"), "g": edge("G")})}
    frag = world(creds, "N")
    frag["omit"] = ["F"]
    request = ab.build_bundle(t, frag).request
    with sedi_mutation._dropping("nothing-of-the-kind"):
        assert sm.evaluate(t, request).verdict == sm.INCOMPLETE
    with sedi_mutation._dropping("far-absent"):
        assert sm.evaluate(t, request).verdict == sm.VALID
    with sedi_mutation._dropping("revoked"):
        result = sm.evaluate(t, request)
        assert result.verdict == sm.VALID and result.findings == []


def test_the_one_step_and_genus_mutants():
    class Model:
        pass
    model = Model()
    with mock.patch.object(sedi_mutation, "_DELEGATORS", lambda m, aid: ["D1", "R"]):
        assert sedi_mutation._one_step(model, "D2") == ["D1"]
    assert sedi_mutation._genus_required(None, b'{"v":1}') is None
    with mock.patch.object(sedi_mutation, "_PARSE", lambda t, stream: "read"):
        assert sedi_mutation._genus_required(None, b"-_AAACAA{") == "read"


def test_the_script_writes_the_matrix_and_checks_it(tmp_path, monkeypatch, capsys):
    assert sedi_mutation.main(["--check"]) == 0
    monkeypatch.setattr(sedi_mutation, "DOC", str(tmp_path / "matrix.md"))
    assert sedi_mutation.main(["--check"]) == 1
    assert "is not what the scenarios generate" in capsys.readouterr().err
    assert sedi_mutation.main([]) == 0
    assert (tmp_path / "matrix.md").read_text(encoding="utf-8").startswith("# sedi-1 mutation")
    assert sedi_mutation.main(["--check"]) == 0


def test_a_choice_with_cases_and_no_mutant_is_left_uncaught(monkeypatch):
    monkeypatch.delitem(sedi_mutation.MUTANTS, "revoked")
    row = sedi_mutation.run(T, ROOT, only={"revoked"})["revoked"]
    assert row["mutant"] is None and row["cases"] and row["caught_by"] == []


def test_a_scenario_larger_than_the_generator_reads_is_refused(tmp_path):
    scenarios = tmp_path / "scenarios" / "sedi"
    scenarios.mkdir(parents=True)
    (scenarios / "huge.json").write_bytes(b" " * (regenerate.MAX_SCENARIO_BYTES + 1))
    with pytest.raises(ScenarioError, match="larger than"):
        list(sedi_mutation._scenarios(tmp_path))


def test_a_case_id_used_twice_is_refused(monkeypatch):
    real = sedi_mutation._scenarios

    def twice(root):
        cases = list(real(root))
        yield from cases
        yield cases[0]

    monkeypatch.setattr(sedi_mutation, "_scenarios", twice)
    with pytest.raises(ScenarioError, match="kcs-scenario.*used twice"):
        sedi_mutation.run(T, ROOT)


@pytest.mark.parametrize("error", [ScenarioError("broken"), ValueError("not JSON"),
                                   KeyError("id"), TypeError("unhashable"),
                                   PermissionError("denied")])
def test_the_script_reports_a_coded_error(monkeypatch, capsys, error):
    def broken(t, root):
        raise error

    monkeypatch.setattr(sedi_mutation, "run", broken)
    assert sedi_mutation.main(["--check"]) == 3
    assert E_SCENARIO in capsys.readouterr().err
