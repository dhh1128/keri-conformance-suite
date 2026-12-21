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
from collections.abc import Callable
from dataclasses import dataclass
from unittest import mock

from keri_conformance import assertions
from keri_conformance.session import OPERATIONS

from . import keri_model as km
from .errors import E_SCENARIO, GeneratorError, ScenarioError
from .regenerate import _load_json

# A committed case that is not shaped as one, or a case folder with nothing to run.
E_CASE = "e.input.format.kcs-keri-mutation-case.f"
E_CASES = "e.input.range.kcs-keri-mutation-cases.f"
# The matrix file cannot be read or written; fixing the filesystem and retrying can help.
E_FILE = "e.env.filesystem.kcs-keri-mutation.r"
# The matrix file is not UTF-8 text.
E_TEXT = "e.input.format.kcs-keri-mutation.f"
# A variant caught only below MUST with no reason in BELOW_MUST, or a reason for one that is not.
E_REASON = "e.input.range.kcs-keri-mutation-below-must.f"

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


@dataclass(frozen=True)
class Mutant:
    """A wrong validator: the clauses and inferences the check it breaks enforces, what it does
    wrong, and how to make it. ``check`` names the keri_model.enforced check it drops, if that is
    how it is made. ``shadowed`` is (the check that refuses the same message anyway, why) for a
    mutant that no case can catch, because nothing an adapter reports changes."""

    clauses: tuple[str, ...]
    what: str
    make: Callable
    check: str | None = None
    shadowed: tuple[str, str] | None = None


def _hook(check, keys, what, shadowed=None):
    return Mutant(keys, what, lambda: _skipping(check), check, shadowed)


# Mutants no case can catch, and the check that refuses the message instead (tick ~6xyu). Each is
# shown by a scenario in tests/test_keri_mutation.py that changes the model's reason and nothing
# an adapter reports.
SHADOWED = {
    "ilk": ("fields", ("A type that is not a key event's has no field set, so the field check "
                       "drops the message at the same step.")),
    "empty-keys": ("unverified", ("An empty key list leaves no key for any signature to verify "
                                  "against, so step 2 drops the event.")),
    "receipt-unverified": ("witness-threshold",
                           ("Receipts are graded only through their event, and the witness "
                            "signatures a receipt carries are verified again when they are "
                            "counted toward the event's witness threshold.")),
}

# Why each variant that only a SHOULD or INTEROP assertion catches is graded below MUST
# (this.i: A variant caught only below MUST names why its check is graded there). Each is a choice
# the specification's text forces, not a missing case, and render refuses a variant caught only
# below MUST that is not here, or one here that a MUST assertion now catches.
_ISSUES = "`generators/SPEC-ISSUES.md`"
BELOW_MUST = {
    "inception-sn": (f"The sequence-number rule binds the producer of an inception, and no "
                     f"sentence tells a validator to refuse one that breaks it ({_ISSUES}, K-I5)."),
    "backer-duplicate": (f"The rule against a repeated backer binds the backer list's value, and "
                         f"no sentence tells a validator to refuse a list that repeats one "
                         f"({_ISSUES}, K-I5)."),
    "escrow-thresholds": "The clause itself is a SHOULD: a validator SHOULD escrow a shortfall.",
    "conflict": (f"Rule A2 and the first-seen sentence carry no keyword, and the one MUST nearby, "
                 f"at most one valid KEL, limits how many KELs there are, not which event belongs "
                 f"on the trunk ({_ISSUES}, K-G2)."),
    "recovery": (f"The superseding rules A0 to B3 carry no keyword, so accepting a rotation they "
                 f"permit is inferred as liveness ({_ISSUES}, K-G3)."),
}

# Refusals that have no mutant, and why.
EXEMPT = {
    "unparseable": "A stream that does not parse leaves nothing for a validator to read on with.",
    "fields": ("A body without its type's fields cannot be read on; only the order of the fields "
               "has a mutant, `field-order`."),
    "out-of-order": ("An event whose prior the validator does not hold has no state to be "
                     "judged against, so there is nothing to skip to."),
    "recovery-declined": ("Declining a supersession is a choice a SHOULD leaves to the "
                          "validator, and the matrix grades the recovering one."),
    "receipt": ("Whether a receipt for an event the validator does not hold is kept is a keep "
                "policy, and every keep policy is run."),
}

# One mutant per check, in the order of the decision procedure.
MUTANTS = {
    "ilk": _hook("ilk", ("message-types", "producer-type"),
                 "reads a message whose type is not a key event's on to its field check",
                 SHADOWED["ilk"]),
    "field-order": _hook("field-order", ("fields-order",),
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
                        "reads on past an empty key list", SHADOWED["empty-keys"]),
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
    "prior-digest": Mutant(("act-as-verifier",),
                           ("accepts an event whose prior digest is not the trunk's, verifying it "
                            "against the trunk's keys"), _ignoring_prior, "prior-digest"),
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
    "escrow-thresholds": Mutant(("escrow-thresholds",),
                                ("drops a signature or witness threshold shortfall instead of "
                                 "keeping it"),
                                lambda: mock.patch.object(km, "THRESHOLD_REASONS", ())),
    "witness-threshold": _hook("witness-threshold", ("wit-threshold",),
                               "accepts an event below its witness threshold"),
    "delegation": _hook("delegation", ("delegation-seal",),
                        "accepts a delegated event whose delegating seal it has not seen"),
    "receipt-unverified": _hook("receipt-unverified", (),
                                "keeps a receipt none of whose signatures verifies against the "
                                "event it names", SHADOWED["receipt-unverified"]),
    "conflict": Mutant(("one-kel", "first-seen"),
                       "lets a later conflicting interaction replace the first-seen one",
                       lambda: mock.patch.object(km.Model, "_conflict", _replacing)),
    "recovery": Mutant(("recovery",), "refuses a rotation that rule A0 lets supersede",
                       lambda: _refusing("a0")),
    "recovery-delegated": Mutant(("recovery-delegated",),
                                 "refuses a delegated rotation that rule B lets supersede",
                                 lambda: _refusing("b1", "b2", "b3")),
    "wit-list-order": Mutant(("wit-list-order",),
                             ("appends a rotation's added witnesses before removing its "
                              "removed ones"),
                             lambda: mock.patch.object(km.Model, "_wits_at", _added_first)),
    "controlling-keys": Mutant(("controlling-keys",),
                               ("verifies an interaction against the inception's keys, not "
                                "those in force when it was issued"),
                               lambda: mock.patch.object(km.Model, "_keys", _inception_keys)),
    "accepts-nothing": Mutant(("accept-precondition", "liveness"), "accepts nothing",
                              _accepting_nothing),
}


def _cases(root: pathlib.Path) -> list[dict]:
    """The committed active KERI cases the model decides, read with the generator's size bound.
    Every case file is checked for an id, a known operation and a status first, so a case is
    never left out by a typo; disputed and draft cases cover nothing, as in the clause coverage
    report and the runner's verdict."""
    folder = root / CASE_DIR
    if not folder.is_dir():
        raise GeneratorError(f"There is no folder {CASE_DIR} to read the KERI cases from.",
                             E_CASES)
    cases = []
    for path in sorted(folder.glob("*.json")):
        case = _load_json(path)
        if not isinstance(case, dict) or not isinstance(case.get("id"), str):
            raise GeneratorError(f"{path.name} has no id, so it is not a case.", E_CASE)
        if "operation" not in case:
            raise GeneratorError(f"{case['id']} has no operation.", E_CASE)
        if case["operation"] not in OPERATIONS:
            raise GeneratorError(f"{case['id']} names an unknown operation "
                                 f"{case['operation']!r}.", E_CASE)
        if "status" not in case:
            raise GeneratorError(f"{case['id']} has no status.", E_CASE)
        cases.append(case)
    run = [c for c in cases if c["operation"] == OPERATION and c["status"] == "active"]
    if not run:
        raise GeneratorError(f"{CASE_DIR} holds no active keri.process case to run.", E_CASES)
    return run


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


def _outcome(t, case: dict) -> dict[str, tuple[str, ...] | None]:
    """For each keep policy, how the case's assertions grade the model now in force, or None
    when the model refuses the case as not modelled under that policy."""
    streams = [bytes.fromhex(m["stream"]) for m in case["input"]["messages"]]
    out = {}
    for policy in km.POLICIES:
        try:
            result = _result(km.run(t, streams, policy))
        except ScenarioError:
            out[policy] = None
            continue
        out[policy] = tuple(assertions.evaluate(a, result).outcome for a in case["assertions"])
    return out


def _catch(case: dict, reference: dict, mutated: dict) -> str | None:
    """``MUST`` when a MUST assertion the reference model passes fails under the mutant, under
    some keep policy the mutant can be modelled for; ``other`` when only a SHOULD or INTEROP one
    does; otherwise None."""
    levels = {a["level"] for policy, got in mutated.items() if got is not None
              for a, r, m in zip(case["assertions"], reference[policy], got, strict=True)
              if r == "pass" and m == "fail"}
    if "MUST" in levels:
        return "MUST"
    return "other" if levels else None


def run(t, root: pathlib.Path, only: set[str] | None = None) -> dict:
    """For each mutant (or each in ``only``), the active cases citing its clauses, those that
    catch it with a MUST assertion, those that catch it only with SHOULD or INTEROP ones, and
    the keep policies under which it cannot be modelled for a case; and the registry keys no
    mutant is keyed by."""
    registry = _load_json(root / REGISTRY)
    index = _index(registry)
    cases = _cases(root)
    reference = {}
    for case in cases:
        reference[case["id"]] = _outcome(t, case)
        ours = reference[case["id"]]
        if None in ours.values() or any(o != "pass" for o in ours["all"]):
            raise ScenarioError(f"{case['id']}: the reference model fails one of its assertions "
                                f"when it keeps everything, or cannot read the case under some "
                                f"keep policy, so the case is not what the model gives; run "
                                f"scripts/regenerate.")
    cited = {case["id"]: _citations(case, index) for case in cases}
    rows = {}
    for name, mutant in MUTANTS.items():
        if only is not None and name not in only:
            continue
        caught = {"MUST": [], "other": []}
        unmodelled = {}
        with mutant.make():
            for case in cases:
                try:
                    mutated = _outcome(t, case)
                except Exception as e:  # noqa: BLE001 - any failure is the mutant's, and named
                    raise ScenarioError(f"The mutant {name} cannot read {case['id']}: "
                                        f"{type(e).__name__}: {e}") from None
                missing = [policy for policy, got in mutated.items() if got is None]
                if missing:
                    unmodelled[case["id"]] = missing
                level = _catch(case, reference[case["id"]], mutated)
                if level:
                    caught[level].append(case["id"])
        rows[name] = {"clauses": list(mutant.clauses), "mutant": mutant.what,
                      "cases": sorted(c for c, keys in cited.items()
                                      if keys & set(mutant.clauses)),
                      "must": caught["MUST"], "other": caught["other"],
                      "unmodelled": unmodelled, "shadowed": mutant.shadowed}
    mutated_keys = {k for mutant in MUTANTS.values() for k in mutant.clauses}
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
    "would fail it. The variant plays the validator for every active `keri.process` case under "
    "each of the three keep policies, and the runner grades it with the case's own assertions; "
    "disputed and draft cases count for nothing, as in the conformance verdict. A case catches "
    "the variant when an assertion that the reference model passes fails under the variant. "
    "Only a MUST assertion moves the conformance verdict, so a variant caught only by SHOULD or "
    "INTEROP assertions still earns a conformant verdict; each is listed below with the reason "
    "its check is graded there, which is a gap in the specification's keywords rather than a "
    "missing case. A check that no case catches is a "
    "check the suite does not test, unless it is shadowed: another check refuses the same "
    "message, so nothing an adapter reports changes and no case could catch it. A case for "
    "which the variant leads into something the model refuses as not modelled, under some keep "
    "policy, is listed with those policies, because the model cannot say what the wrong "
    "validator does there. The exchange-message cases are graded by a different model and are "
    "not part of this table.")


def _keys(clauses) -> str:
    return ", ".join(f"`{k}`" for k in clauses)


def render(matrix: dict) -> str:
    lines = [HEADER, "", "# KERI mutation acceptance", "", INTRO, "",
             ("| Clause(s) | Wrong variant | Cases citing it | Caught by a MUST "
              "| Caught only by SHOULD or INTEROP |"),
             "| --- | --- | --- | --- | --- |"]
    should, gaps, shadowed = [], [], []
    for name, row in matrix["mutants"].items():
        keys = _keys(row["clauses"]) or "none in the registry"
        cases = ", ".join(row["cases"]) or "none"
        entry = f"- `{name}` ({_keys(row['clauses']) or 'no clause'})"
        if row["shadowed"] and not (row["must"] or row["other"]):
            must, other = f"shadowed by `{row['shadowed'][0]}`", ""
            shadowed.append(f"{entry}, shadowed by `{row['shadowed'][0]}`: {row['shadowed'][1]}")
        else:
            must = ", ".join(row["must"]) or "none"
            other = ", ".join(row["other"]) or "none"
        if row["unmodelled"]:
            other += "; not modelled under the variant: " + ", ".join(
                f"{cid} ({', '.join(policies)})" for cid, policies in row["unmodelled"].items())
        lines.append(f"| {keys} | `{name}`: {row['mutant']} | {cases} | {must} | {other} |")
        below = row["other"] and not row["must"]
        why = BELOW_MUST.get(name)
        if below and why is None:
            raise GeneratorError(f"The variant {name} is caught only by SHOULD or INTEROP "
                                 f"assertions, and BELOW_MUST says nothing about why. Say why its "
                                 f"check is graded below MUST, or add a case a MUST assertion "
                                 f"catches it with.", E_REASON)
        if why is not None and not below:
            now = "caught by a MUST assertion" if row["must"] else "caught by no case"
            raise GeneratorError(f"The variant {name} is {now}, so BELOW_MUST's reason for it is "
                                 f"stale. Remove it.", E_REASON)
        if below:
            reason = why[0].lower() + why[1:]
            should.append(f"{entry}: {row['mutant']}. Graded below MUST because {reason}")
        elif not (row["must"] or row["other"] or row["shadowed"]):
            gaps.append(f"{entry}: {row['mutant']}")
    lines += ["", "## Mutants caught only by SHOULD or INTEROP assertions", ""]
    lines += should or ["No mutant is caught only by SHOULD or INTEROP assertions."]
    lines += ["", "## Mutants no case catches", ""]
    lines += gaps or ["Every mutant that is not shadowed is caught by at least one case."]
    lines += ["", "## Shadowed mutants", ""]
    lines += shadowed or ["No mutant is shadowed."]
    lines += ["", "## Refusals with no mutant", "",
              "The model refuses a message for these reasons too, and no variant skips them.", ""]
    lines += [f"- `{name}`: {why}" for name, why in EXEMPT.items()]
    lines += ["", "## Clauses and inferences with no mutant", "",
              ("No mutant is keyed by these. The field-list clauses of each event type are "
               "enforced by the field check, whose field-set half has no mutant (above), and the "
               "exchange-message clauses are checked by the exchange model."), ""]
    lines += ([f"- `{k}`" for k in matrix["unmutated"]]
              or ["Every clause and inference in the registry has a mutant."])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    """Write docs/coverage/keri-mutation.md, or with --check say whether it is current. Exits 0
    when written or current, 1 when not current, and 3 with the coded error when the cases
    cannot be read or the matrix file cannot be read or written, as scripts/regenerate does."""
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
    try:
        if args.check:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != text:
                print(f"{DOC} is not what the KERI cases give; run "
                      "`uv run python scripts/keri-mutation`.", file=sys.stderr)
                return 1
            return 0
        path.write_text(text, encoding="utf-8")
    except UnicodeDecodeError as e:
        print(f"{E_TEXT}: {DOC} is not UTF-8 text ({e.reason} at byte {e.start}), so it cannot "
              f"be compared; regenerate it with `uv run python scripts/keri-mutation`.",
              file=sys.stderr)
        return 3
    except OSError as e:
        print(f"{E_FILE}: {DOC} could not be {'read' if args.check else 'written'} "
              f"({e.strerror or type(e).__name__}); fix the file or its folder and try again.",
              file=sys.stderr)
        return 3
    return 0
