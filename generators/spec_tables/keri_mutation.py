"""Mutation acceptance for the KERI layer (this.i 3ereqr27): for each check the reference model
makes, a deliberately wrong variant of the model is run over every KERI case, and the cases it
would fail are recorded. A check whose mutant no case catches is a check the suite does not test;
branch coverage only shows that the check ran.

Each mutant is keyed by the clauses and inferences of scenarios/keri/clauses.json that its check
enforces, so that a case citing a clause can be asked to catch the mutant that skips that clause's
check (this.i 4c482nrj). Most mutants are the model with one check dropped, made by patching
``keri_model.enforced``; the rest replace one method of the model with a wrong one.

The mutant plays the validator for each committed ``keri.process`` case under each keep policy,
and the runner grades its readings with the case's own assertions, as it would grade an adapter. A
case catches a mutant when one of its assertions that the reference model passes, under some keep
policy, fails under the mutant. The exchange-message cases are graded by another model
(exn_build) and are not run here.
"""

import contextlib
import pathlib
from unittest import mock

from keri_conformance import assertions

from . import keri_model as km
from .errors import E_SCENARIO, GeneratorError, ScenarioError
from .regenerate import _load_json

DOC = "docs/coverage/keri-mutation.md"
CASE_DIR = "cases/keri"
REGISTRY = "scenarios/keri/clauses.json"
OPERATION = "keri.process"
# How an adapter reports each of the model's states (docs/adapter-protocol.md).
READINGS = {"seen": "seen", "kept": "pending", "dropped": "rejected"}


def _skipping(check):
    """A validator that never makes the check named ``check``."""
    return mock.patch.object(km, "enforced", lambda name: name != check)


_CONFLICT = km.Model._conflict


def _replacing(self, p, kel):
    """Step 5 that lets a conflicting interaction take the trunk instead of refusing it."""
    if p.ilk in km.ROTATIONS:
        return _CONFLICT(self, p, kel)
    self._accept(p, kel)
    return km.Outcome("seen", 5, "replaces")


_SUPERSEDE_RULE = km.Model._supersede_rule


def _refusing(*rules):
    """A validator that never applies the superseding ``rules``."""
    def wrong(self, p, kel):
        rule = _SUPERSEDE_RULE(self, p, kel)
        return None if rule in rules else rule

    return mock.patch.object(km.Model, "_supersede_rule", wrong)


_WITS_AT = km.Model._wits_at


def _added_first(self, p, kel):
    """A rotation's witnesses with its added ones appended before its removed ones are taken
    out, so a witness both removed and added is lost."""
    if p.ilk not in km.ROTATIONS:
        return _WITS_AT(self, p, kel)
    prior = kel.trunk[p.sn - 1].wits
    merged = prior + [w for w in p.body["ba"] if w not in prior]
    return [w for w in merged if w not in p.body["br"]]


_KEYS = km.Model._keys


def _inception_keys(self, p, kel):
    """An interaction verified against its identifier's inception keys, not the keys in force
    when it was issued."""
    keys = _KEYS(self, p, kel)
    if keys is None or p.ilk in km.ESTABLISHMENT:
        return keys
    return kel.trunk[0].body["k"]


@contextlib.contextmanager
def _ignoring_prior():
    """A validator that never compares an event's prior digest with the trunk, and so verifies an
    interaction whose prior it does not hold against the trunk's keys at its location."""
    def keys(self, p, kel):
        held = _KEYS(self, p, kel)
        if held is not None or p.ilk in km.ESTABLISHMENT or not kel or not kel.trunk:
            return held
        return kel.est_before(min(p.sn, len(kel.trunk))).body["k"]

    with _skipping("prior-digest"), mock.patch.object(km.Model, "_keys", keys):
        yield


_EVALUATE = km.Model.evaluate


@contextlib.contextmanager
def _accepting_nothing():
    def wrong(self, index):
        out = _EVALUATE(self, index)
        return km.Outcome("dropped", out.step, "refused") if out.state == "seen" else out

    with (mock.patch.object(km.Model, "_accept", lambda self, p, kel: None),
          mock.patch.object(km.Model, "evaluate", wrong)):
        yield


def _hook(check, keys, what):
    return keys, what, lambda: _skipping(check)


# One mutant per check, in the order of the decision procedure: the clauses and inferences the
# check enforces, what the wrong validator does, and how to make it.
MUTANTS = {
    "ilk": _hook("ilk", ("message-types", "producer-type"),
                 "reads a message whose type is not a key event's on to its field check"),
    "field-order": _hook("field-order", ("fields-order", "icp-fields", "ixn-fields",
                                         "rot-fields", "drt-fields"),
                         "accepts a body with its type's fields in another order"),
    "said": _hook("said", ("act-as-verifier",),
                  "accepts an event whose SAID is not the digest of its body"),
    "d-i": _hook("d-i", ("inception-d-i",), "accepts an inception whose d and i differ"),
    "inception-sn": _hook("inception-sn", ("sn-inception", "producer-sn-inception"),
                          "accepts an inception whose sequence number is not zero"),
    "sn": _hook("sn", ("sn-increment", "producer-sn-increment"),
                "reads on past an event after inception whose sequence number is zero"),
    "sn-max": _hook("sn-max", ("sn-max", "producer-sn-max"),
                    "reads on past a sequence number above the maximum"),
    "trait-inception-only": _hook("trait-inception-only", ("traits-drop",),
                                  "accepts a rotation that carries an inception-only trait"),
    "empty-keys": _hook("empty-keys", ("keys-nonempty", "producer-keys"),
                        "reads on past an empty key list"),
    "backer-duplicate": _hook("backer-duplicate", ("backer-unique", "producer-backer-unique"),
                              "accepts a backer list that repeats an AID"),
    "witness-transferable": _hook("witness-transferable",
                                  ("witness-nontransferable", "producer-witness"),
                                  "accepts a transferable witness"),
    "backer-threshold": _hook("backer-threshold", ("backer-threshold",),
                              "reads on past an inception whose backer threshold exceeds its "
                              "backer list"),
    "unsigned": _hook("unsigned", ("drop-unsigned",),
                      "reads on past an event with no signature attached"),
    "unverified": _hook("unverified", ("drop-unsigned",),
                        "reads on past an event none of whose signatures verifies"),
    "nontransferable": _hook("nontransferable", ("no-events-nontransferable",),
                             "accepts events after a non-transferable inception"),
    "abandoned": _hook("abandoned", ("no-events-abandoned",),
                       "accepts events after a rotation that abandons the identifier"),
    "establishment-only": _hook("establishment-only", ("eo-drop",),
                                "accepts an interaction under the EO trait"),
    "do-not-delegate": _hook("do-not-delegate", ("dnd-drop",),
                             "accepts a delegation from a delegator with the DND trait"),
    "supersede-refused": _hook("supersede-refused", ("supersede-discard",),
                               "lets a rotation supersede where neither rule A nor rule B "
                               "permits it"),
    "prior-digest": (("act-as-verifier",),
                     ("accepts an event whose prior digest is not the trunk's, verifying it "
                      "against the trunk's keys"), _ignoring_prior),
    "pre-rotation": _hook("pre-rotation", ("prerotation",),
                          "reads on past a rotation that breaks the pre-rotation commitment"),
    "prior-next-threshold": _hook("prior-next-threshold", ("sig-threshold-rot",),
                                  "accepts a rotation whose signatures do not satisfy the prior "
                                  "next threshold"),
    "rotation-threshold": _hook("rotation-threshold", ("sig-threshold-rot",),
                                "accepts a rotation whose signatures do not satisfy its own "
                                "signing threshold"),
    "signing-threshold": _hook("signing-threshold", ("sig-threshold-icp-ixn",),
                               "accepts an inception or interaction below its signing threshold"),
    "escrow-thresholds": (("escrow-thresholds",),
                          "drops a signature or witness threshold shortfall instead of keeping it",
                          lambda: mock.patch.object(km, "THRESHOLD_REASONS", ())),
    "witness-threshold": _hook("witness-threshold", ("wit-threshold",),
                               "accepts an event below its witness threshold"),
    "delegation": _hook("delegation", ("delegation-seal",),
                        "accepts a delegated event whose delegating seal it has not seen"),
    "receipt-unverified": _hook("receipt-unverified", (),
                                "keeps a receipt none of whose signatures verifies against the "
                                "event it names"),
    "conflict": (("one-kel", "first-seen"),
                 "lets a later conflicting interaction replace the first-seen one",
                 lambda: mock.patch.object(km.Model, "_conflict", _replacing)),
    "recovery": (("recovery",), "refuses a rotation that rule A0 lets supersede",
                 lambda: _refusing("a0")),
    "recovery-delegated": (("recovery-delegated",),
                           "refuses a delegated rotation that rule B lets supersede",
                           lambda: _refusing("b1", "b2", "b3")),
    "wit-list-order": (("wit-list-order",),
                       "appends a rotation's added witnesses before removing its removed ones",
                       lambda: mock.patch.object(km.Model, "_wits_at", _added_first)),
    "controlling-keys": (("controlling-keys",),
                         ("verifies an interaction against the inception's keys, not those in "
                          "force when it was issued"),
                         lambda: mock.patch.object(km.Model, "_keys", _inception_keys)),
    "accepts-nothing": (("accept-precondition", "liveness"), "accepts nothing",
                        _accepting_nothing),
}


def _cases(root: pathlib.Path) -> list[dict]:
    """The committed KERI cases the model decides, read with the generator's size bound."""
    cases = [_load_json(path) for path in sorted((root / CASE_DIR).glob("*.json"))]
    return [c for c in cases if c.get("operation") == OPERATION]


def _index(registry: dict) -> dict:
    """Each clause's and inference's (section, quote), and the key the registry gives it."""
    return {kind: {(v["section"], v["quote"]): k for k, v in registry[kind].items()}
            for kind in ("clauses", "inferences")}


def _citations(case: dict, index: dict) -> set[str]:
    """The registry keys a case's assertions cite: a clause, an inference, or the clause an
    INTEROP basis quotes. A basis that quotes no clause cites none."""
    cited = set()
    for a in case["assertions"]:
        sources = [("clauses", a.get("clause")), ("inferences", a.get("inferred_from")),
                   ("clauses", a.get("basis"))]
        for kind, source in sources:
            if not isinstance(source, dict):
                continue
            key = index[kind].get((source.get("section"), source.get("quote")))
            if key is None:
                raise ScenarioError(f"{case['id']} cites a sentence that "
                                    f"{REGISTRY} does not hold: {source.get('quote')!r}.")
            cited.add(key)
    return cited


def _result(model) -> dict:
    """The model's readings, in the shape an adapter reports them."""
    return {"dispositions": [{"initial": READINGS[a.state], "final": READINGS[b.state],
                              "trunk": model.on_trunk(i)}
                             for i, (a, b) in enumerate(zip(model.initial, model.outcome,
                                                            strict=True))],
            "key_states": {pre: model.key_state(pre) for pre in model.kels}}


def _outcome(t, case: dict) -> dict[str, tuple[str, ...]]:
    """For each keep policy, how the case's assertions grade the model now in force."""
    streams = [bytes.fromhex(m["stream"]) for m in case["input"]["messages"]]
    out = {}
    for policy in km.POLICIES:
        result = _result(km.run(t, streams, policy))
        out[policy] = tuple(assertions.evaluate(a, result).outcome for a in case["assertions"])
    return out


def _caught(reference: dict, mutated: dict) -> bool:
    return any(r == "pass" and m == "fail" for policy in reference
               for r, m in zip(reference[policy], mutated[policy], strict=True))


def run(t, root: pathlib.Path, only: set[str] | None = None) -> dict:
    """For each mutant (or each in ``only``), the cases citing its clauses and the cases that
    catch it; and the registry keys no mutant is keyed by."""
    registry = _load_json(root / REGISTRY)
    index = _index(registry)
    cases = _cases(root)
    reference = {}
    for case in cases:
        reference[case["id"]] = _outcome(t, case)
        if any(o != "pass" for o in reference[case["id"]]["all"]):
            raise ScenarioError(f"{case['id']}: the reference model fails one of its assertions "
                                f"when it keeps everything, so the case is not what the model "
                                f"gives; run scripts/regenerate.")
    cited = {case["id"]: _citations(case, index) for case in cases}
    rows = {}
    for name, (keys, what, make) in MUTANTS.items():
        if only is not None and name not in only:
            continue
        caught, unmodelled = [], []
        with make():
            for case in cases:
                try:
                    mutated = _outcome(t, case)
                except ScenarioError:
                    # The variant reaches what the model refuses as not modelled, so it cannot
                    # say how the wrong validator reads the case.
                    unmodelled.append(case["id"])
                    continue
                except Exception as e:  # noqa: BLE001 - any failure is the mutant's, and named
                    raise ScenarioError(f"The mutant {name} cannot read {case['id']}: "
                                        f"{type(e).__name__}: {e}") from None
                if _caught(reference[case["id"]], mutated):
                    caught.append(case["id"])
        rows[name] = {"clauses": list(keys), "mutant": what,
                      "cases": sorted(c for c, keys_cited in cited.items()
                                      if keys_cited & set(keys)),
                      "caught_by": sorted(caught), "unmodelled": sorted(unmodelled)}
    mutated_keys = {k for keys, _, _ in MUTANTS.values() for k in keys}
    unmutated = [k for kind in ("clauses", "inferences") for k in registry[kind]
                 if k not in mutated_keys]
    return {"mutants": rows, "unmutated": unmutated}


HEADER = ("<!-- Generated by scripts/keri-mutation from the KERI cases under cases/keri/ and the "
          "clause registry scenarios/keri/clauses.json. Do not edit this file; rerun "
          "scripts/keri-mutation. -->")
INTRO = (
    "For each check the KERI reference model (`generators/spec_tables/keri_model.py`) makes, "
    "this table names a deliberately wrong variant of the model, keyed by the clauses and "
    "inferences of `scenarios/keri/clauses.json` that the check enforces, and the cases that "
    "would fail it. The variant plays the validator for every `keri.process` case under each of "
    "the three keep policies, and the runner grades it with the case's own assertions. A case "
    "catches the variant when an assertion that the reference model passes fails under the "
    "variant. A check that no case catches is a check the suite does not test. A case the "
    "variant leads into something the model refuses as not modelled is listed as not modelled "
    "under it, because the model cannot say what the wrong validator does with it. The "
    "exchange-message cases are graded by a different model and are not part of this table.")


def render(matrix: dict) -> str:
    lines = [HEADER, "", "# KERI mutation acceptance", "", INTRO, "",
             "| Clause(s) | Wrong variant | Cases citing it | Caught by |",
             "| --- | --- | --- | --- |"]
    uncaught = []
    for name, row in matrix["mutants"].items():
        clauses = ", ".join(f"`{k}`" for k in row["clauses"]) or "none in the registry"
        cases = ", ".join(row["cases"]) or "none"
        caught = ", ".join(row["caught_by"]) or "none"
        if row["unmodelled"]:
            caught += f"; not modelled under the variant: {', '.join(row['unmodelled'])}"
        lines.append(f"| {clauses} | `{name}`: {row['mutant']} | {cases} | {caught} |")
        if not row["caught_by"]:
            keys = ", ".join(f"`{k}`" for k in row["clauses"]) or "no clause"
            uncaught.append(f"- `{name}` ({keys}): {row['mutant']}")
    lines += ["", "## Mutants no case catches", ""]
    lines += uncaught or ["Every mutant is caught by at least one case."]
    lines += ["", "## Clauses and inferences with no mutant", "",
              ("No check of the model enforces these, so no variant of it skips them. The "
               "exchange-message clauses are checked by the exchange model."), ""]
    lines += ([f"- `{k}`" for k in matrix["unmutated"]]
              or ["Every clause and inference in the registry has a mutant."])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    """Write docs/coverage/keri-mutation.md, or with --check say whether it is current. Exits 0
    when written or current, 1 when not current, and 3 with the coded error when the cases cannot
    be read, as scripts/regenerate does."""
    import argparse
    import sys

    from . import spec_source, tables

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    root = pathlib.Path(__file__).resolve().parents[2]
    try:
        text = render(run(tables.load(spec_source.load_spec()), root))
    except GeneratorError as e:
        print(str(e), file=sys.stderr)
        return 3
    except (ValueError, KeyError, TypeError, LookupError, AttributeError, OSError) as e:
        # A case or registry that is not JSON or not shaped as one.
        print(f"{E_SCENARIO}: the KERI cases cannot be read: {type(e).__name__}: {e}",
              file=sys.stderr)
        return 3
    path = root / DOC
    if args.check:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current != text:
            print(f"{DOC} is not what the KERI cases give; run "
                  "`uv run python scripts/keri-mutation`.", file=sys.stderr)
            return 1
        return 0
    path.write_text(text, encoding="utf-8")
    return 0
