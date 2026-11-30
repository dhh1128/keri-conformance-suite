"""Monotonicity of sedi-1's verdict (test-plan item 16; this.i 4hk8qk32): an invalid verdict is
final, so taking evidence out of a bundle never turns a verdict that was not invalid into
invalid. For every sedi-1 verifier scenario, each far ACDC, registry event and schema is omitted
in turn, and so is each AID's whole KEL, and the verdict is checked against the full bundle's."""

import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from generators.spec_tables import acdc_build as ab
from generators.spec_tables import acdc_cases as ac
from generators.spec_tables import sedi_model as sm
from generators.spec_tables import spec_source, tables
from generators.spec_tables.errors import GeneratorError, ScenarioError

try:
    CESR_TEXT = spec_source.load_spec()
except spec_source.SpecUnavailable as e:
    if os.environ.get("KCS_REQUIRE_SPEC") == "1":
        raise
    pytest.skip(f"a pinned specification text is unavailable: {e}", allow_module_level=True)

T = tables.load(CESR_TEXT)
SCENARIOS = sorted(p for p in (ROOT / "scenarios" / "sedi").glob("*.json")
                   if p.name not in ("profile.json", "released.json"))


def verifier_cases():
    for path in SCENARIOS:
        scenario = json.loads(path.read_text(encoding="utf-8"))
        for case in scenario["cases"]:
            if "issue" not in case and "disclosure" not in case:
                yield pytest.param(scenario.get("fixtures", {}), case, id=case["id"])


def removals(frag: dict):
    """Each fragment with one item of evidence taken out."""
    omitted = set(frag.get("omit", []))
    names = [a["name"] for a in frag.get("acdcs", []) if a["name"] != frag["presented"]]
    names += [r["name"] for r in frag.get("registries", [])]
    names += [s["name"] for s in frag.get("schemas", [])]
    for name in names:
        if name not in omitted:
            yield f"omit {name}", {**frag, "omit": sorted(omitted | {name})}
    events = {e["name"]: e.get("aid") for e in frag.get("events", [])}
    for aid in sorted({a for a in events.values() if a}):
        kels = [k for k in frag.get("kels", []) if events.get(k["event"]) != aid]
        if len(kels) != len(frag.get("kels", [])):
            yield f"withhold {aid}'s KEL", {**frag, "kels": kels}


def verdict(frag: dict):
    try:
        return sm.evaluate(T, ab.build_bundle(T, frag).request).verdict
    except (ScenarioError, GeneratorError):
        # What the builder or the exchange model does not model, such as a bundle omitting the
        # presented node or a grant whose sender's KEL is withheld: no verdict to compare.
        return None


@pytest.mark.parametrize("fixtures,case", list(verifier_cases()))
def test_taking_evidence_out_never_makes_a_verdict_invalid(fixtures, case):
    frag = ac.compose(fixtures, case)
    full = verdict(frag)
    if full == sm.INVALID:
        return
    for what, smaller in removals(frag):
        assert verdict(smaller) != sm.INVALID, f"{case['key']}: {what} turns {full} into invalid"
