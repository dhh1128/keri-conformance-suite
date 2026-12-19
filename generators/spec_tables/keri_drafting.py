"""Draft KERI scenario pairs with a cloud model, and admit or refuse each through gates in code
(this.i 4c482nrj and its child 9enl9tw7).

    scripts/draft-keri-cases [--mutant NAME ...] [--model claude|codex] [--out DIR]
                             [--timeout SECONDS]

The targets are the mutants of keri_mutation that no active case catches and that are not
shadowed, or the ones named with ``--mutant``. For each, the model is asked once for a negative
scenario that the target's check refuses and a positive variant that the reference model accepts.
It is shown the mutant, the quotes of the clauses and inferences it is keyed by, a few committed
scenarios as examples of the format, the suite's decision procedure from docs/design.md, and the
expect tags the reference model can give. It never sees keri_model.py: it runs with no tools, in
an empty folder, so the expectations it writes come from the text and not from the model that
checks them.

Three gates, none of which involves the drafting model, decide what is admitted:

- G1, double entry: each scenario builds with ``build_keri_case``, as the generator builds a
  keri-v1.0.1 case, under a provisional id DRAFT-<mutant>-N. A scenario whose ``expect`` is not
  what the reference model gives is refused, and one the model refuses as not modelled is
  reported as a model gap, to become a tick.
- G2, positive pair: the positive's last message is seen at its final reading, and the positive
  delivers different messages from the negative.
- G3, mutation acceptance: under the target mutant, an assertion of the built negative that cites
  one of the mutant's clauses or inferences fails where the reference model passes it, graded by
  keri_mutation's own per-policy outcome and catch functions. The report says whether a MUST
  assertion catches it or only a SHOULD or INTEROP one.

Nothing is written under cases/ or scenarios/. The report, each answer as the model gave it, and
each admitted pair ready for a maintainer to adopt by hand go to ``--out``, by default
``.ignored/drafts/<YYYY-MM-DD>/``.

Exit status: 0 the run completed, whatever was refused; 2 the specification text was unavailable,
or a model call failed for some target (recorded in the report; retrying can help); 3 an input
was refused (an unknown mutant, cases or a registry that cannot be read, an output folder under
cases/ or scenarios/); 4 the report could not be written. Errors print a coded message on
standard error.
"""

import argparse
import ast
import datetime
import json
import pathlib
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

from . import keri_events, regenerate, spec_source, tables
from . import keri_model as km
from . import keri_mutation as kmu
from .errors import E_SCENARIO, GeneratorError, ScenarioError
from .keri_build import build_keri_case
from .regenerate import _load_json

ROOT = pathlib.Path(__file__).resolve().parents[2]
DRAFTS = ".ignored/drafts"
PROFILE = "keri-v1.0.1"
SCENARIOS = "scenarios/keri"
DESIGN = "docs/design.md"
EXAMPLES = 3  # committed scenarios shown to the model as examples of the format
MAX_ANSWER = 256 * 1024  # bytes of a model's answer read; a longer answer is refused
MAX_ITEMS = 16  # events, and messages, in one drafted scenario; the committed ones have at most 7
TIMEOUT = 900  # seconds a model call may take by default
# The decision procedure as docs/design.md states it: from the first marker to the end of the
# line that starts with the second.
PROCEDURE = ("**Two readings.**", "\n6. ")
# The steps whose reasons the reference model returns as bare strings, not as an Outcome.
REASON_STEPS = {"intrinsic": 1, "_establishment_values": 1, "_forbidden": 3, "_not_yet": 4}

# Each model is run with the prompt on standard input, in an empty temporary folder. Claude has
# no tools and none of the user's customizations; Codex's sandbox is read-only.
MODELS = {
    "claude": ["claude", "-p", "--safe-mode", "--tools", "", "--output-format", "text"],
    "codex": ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
              "-C", ".", "-"],
}

# What the drafting model is asked. Paragraphs are single lines, so the model reads no wrapping.
PROMPT = """\
You are drafting test scenarios for a public conformance suite for KERI, version 1.0.1 of the specification. Answer from the text below. Do not read files or run tools; everything you need is here.

## Target

A wrong validator that {what} (the check named `{mutant}`). The check rests on these sentences of the KERI specification:

{sources}

## How the suite reads a validator's behavior

{procedure}

## The scenario format

A scenario names events and deliveries; a builder makes the bytes. The builder's own description:

{builder}

Keys the committed scenarios use:

{keys}

Each delivered message carries `expect`: its initial and final readings, each as `<step>/<reason>`, the step of the decision procedure that decided it and the reason. The reference validator can give these tags:

{tags}

Examples, from the suite's committed scenarios:

{examples}

## What to return

Return ONE JSON object and nothing else: {{"negative": <scenario>, "positive": <scenario>, "rationale": "<one paragraph citing the clause>"}}.

- The negative is a scenario that a validator making the `{mutant}` check refuses, and that the wrong validator above reads differently, in a way that a message's readings or an identifier's final key state show.
- The positive is a minimal variant of the negative that a correct validator accepts: its last message is seen at its final reading.
- Each scenario has `title`, `description`, `events` and `messages`, as in the examples. The suite assigns ids, keys, profile and status.
- Write each `expect` as the decision procedure gives it, from the specification text, using only the tags and keys listed above.
"""

# Error codes, per Bakobo's error-code standard: the obstacle, then whether retrying could help.
# The model's command could not be run, or it exited with a failure.
E_MODEL = "e.env.kcs-draft.model.r"
# The model did not answer within the time allowed.
E_MODEL_TIMEOUT = "e.env.timeout.kcs-draft-model.r"
# A --mutant that names no mutant of keri_mutation.
E_MUTANT = "e.input.range.kcs-draft-mutant.f"
# An --out folder under cases/ or scenarios/, which only the generator and maintainers write.
E_OUT_PLACE = "e.input.range.kcs-draft-out.f"
# The report or a draft could not be written.
E_OUT = "e.env.filesystem.kcs-draft-out.r"
# docs/design.md no longer holds the decision procedure where this module looks for it.
E_DESIGN = "e.self.unknown.kcs-draft-design.f"


class Refused(Exception):
    """A draft that a gate refuses: the gate (``answer``, ``G1``, ``G2`` or ``G3``), why, and
    whether the reason is a scenario the reference model does not model."""

    def __init__(self, gate: str, reason: str, gap: bool = False):
        super().__init__(f"{gate}: {reason}")
        self.gate, self.reason, self.gap = gate, reason, gap


@dataclass
class Verdict:
    """What became of one target: admitted, with how it is caught and the drafts to adopt;
    refused, with the gate and why; or an error, when the model could not be asked."""

    mutant: str
    model: str
    admitted: bool = False
    level: str | None = None  # MUST, or other for SHOULD or INTEROP only
    gate: str | None = None
    reason: str = ""
    gap: bool = False
    error: bool = False
    raw: bytes | None = None
    drafts: dict = field(default_factory=dict)


def _today() -> str:
    return datetime.date.today().isoformat()


def _scenario_files(root: pathlib.Path) -> list[dict]:
    """The KERI scenario files of keri.process cases, read with the generator's size bound."""
    files = []
    for path in sorted((root / SCENARIOS).glob("*.json")):
        if path.name in (regenerate.CLAUSES_FILE, regenerate.TRIAGE_FILE):
            continue
        scenario = _load_json(path)
        if "operation" not in scenario:
            files.append(scenario)
    return files


def vocabulary(root: pathlib.Path) -> list[str]:
    """The expect tags the reference model can give: those keri_model's source states, as an
    Outcome or as a reason a step returns, and those the committed scenarios use (a parse
    failure, a supersession by a named rule), ordered by step."""
    tags = set()
    tree = ast.parse(pathlib.Path(km.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Outcome"
                and all(isinstance(a, ast.Constant) for a in node.args[1:3])
                and node.args[1].value >= 1):
            tags.add(f"{node.args[1].value}/{node.args[2].value}")
        if isinstance(node, ast.keyword) and node.arg == "error":
            # A stream that does not parse: Parsed(error="<reason>: <detail>"), read at step 1.
            head = node.value.values[0] if isinstance(node.value, ast.JoinedStr) else node.value
            tags.add(f"1/{head.value.split(':')[0]}")
        if isinstance(node, ast.FunctionDef) and node.name in REASON_STEPS:
            step = REASON_STEPS[node.name]
            for sub in ast.walk(node):
                values = ([sub.value] if isinstance(sub, ast.Return)
                          else [sub.body, sub.orelse] if isinstance(sub, ast.IfExp) else [])
                tags.update(f"{step}/{v.value}" for v in values
                            if isinstance(v, ast.Constant) and isinstance(v.value, str))
    for scenario in _scenario_files(root):
        for case in scenario["cases"]:
            tags.update(tag for m in case["messages"] for tag in m.get("expect", []))
    return sorted(tags, key=lambda tag: (int(tag.split("/")[0]), tag))


_JSON_TYPES = {bool: "boolean", int: "integer", str: "string", list: "list", dict: "object",
               type(None): "null"}


def _keys_used(root: pathlib.Path) -> dict[str, dict[str, list[str]]]:
    """The keys the committed scenarios use in an event, a message, a tamper and a field
    tamper, each with the JSON types its values have there and, for a scalar, the first value
    seen: the vocabulary of the scenario format, as it is used. A drafter that guesses a key's
    type writes a scenario the builder cannot read; the first live runs lost a third of their
    drafts to `"s": "1"` where the format wants an integer."""
    used: dict[str, dict[str, dict[str, object]]] = {"event": {}, "message": {}, "tamper": {},
                                                     "tamper.fields": {}}

    def add(where, mapping):
        for key, value in mapping.items():
            used[where].setdefault(key, {}).setdefault(_JSON_TYPES[type(value)], value)

    for scenario in _scenario_files(root):
        for case in scenario["cases"]:
            for e in case["events"]:
                add("event", e)
                add("tamper", e.get("tamper", {}))
                add("tamper.fields", e.get("tamper", {}).get("fields", {}))
            for m in case["messages"]:
                add("message", m)
    return {where: {key: [f"{name}, e.g. {json.dumps(first)}" if isinstance(first, (int, str))
                          else name for name, first in kinds.items()]
                    for key, kinds in sorted(keys.items())}
            for where, keys in used.items()}


def procedure(root: pathlib.Path) -> str:
    """How the suite reads a validator's behavior: the readings, quiescence and the decision
    procedure, as docs/design.md states them."""
    text = (root / DESIGN).read_text(encoding="utf-8")
    start = text.find(PROCEDURE[0])
    last = text.find(PROCEDURE[1], start) if start >= 0 else -1
    if last < 0:
        raise GeneratorError(f"{DESIGN} no longer states the decision procedure between "
                             f"{PROCEDURE[0]!r} and a line starting {PROCEDURE[1].strip()!r}, "
                             f"so the drafting prompt cannot include it; update "
                             f"keri_drafting.PROCEDURE.", E_DESIGN)
    end = text.find("\n", last + 1)
    return text[start:end if end >= 0 else len(text)].strip()


def targets(t, root: pathlib.Path, named: list[str] | None) -> list[str]:
    """The mutants to draft for: those named, in order and once each, or every mutant that no
    active case catches and that is not shadowed."""
    if named:
        unknown = [n for n in named if n not in kmu.MUTANTS]
        if unknown:
            raise GeneratorError(f"No mutant is named {', '.join(unknown)}; the mutants are "
                                 f"{', '.join(kmu.MUTANTS)}.", E_MUTANT)
        return list(dict.fromkeys(named))
    rows = kmu.run(t, root)["mutants"]
    return [n for n, r in rows.items() if not (r["must"] or r["other"] or r["shadowed"])]


def call_model(model: str, prompt: str, timeout: int) -> bytes:
    """The model's answer to ``prompt``, at most MAX_ANSWER + 1 bytes of it. The model runs in an
    empty temporary folder, so there is nothing of the suite's for it to read."""
    argv = MODELS[model]
    with (tempfile.TemporaryDirectory(prefix="kcs-draft-") as folder,
          tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err):
        try:
            proc = subprocess.run(argv, input=prompt.encode("utf-8"), stdout=out, stderr=err,
                                  cwd=folder, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise GeneratorError(f"{model} did not answer within {timeout} seconds; try again, "
                                 f"or allow longer with --timeout.", E_MODEL_TIMEOUT) from None
        except OSError as e:
            raise GeneratorError(f"{model} could not be started ({e.strerror or e}); install it "
                                 f"or sign in, and try again.", E_MODEL) from None
        if proc.returncode != 0:
            err.seek(0)
            tail = err.read().decode("utf-8", "replace")[-400:].strip()
            raise GeneratorError(f"{model} exited with status {proc.returncode}: {tail}",
                                 E_MODEL)
        out.seek(0)
        return out.read(MAX_ANSWER + 1)


def _first_object(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start >= 0:
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            return obj
        start = text.find("{", start + 1)
    return None


def parse_answer(raw: bytes) -> dict:
    """The pair an answer holds: the object in its first fenced ```json block, or else the first
    JSON object in it. An answer that holds no pair is refused as unparseable."""
    if len(raw) > MAX_ANSWER:
        raise Refused("answer", f"unparseable: the answer is longer than {MAX_ANSWER} bytes.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("answer", "unparseable: the answer is not UTF-8 text.") from None
    obj = None
    fence = text.find("```json")
    if fence >= 0:
        body = text[fence + len("```json"):]
        obj = _first_object(body.split("```", 1)[0])
    obj = obj if obj is not None else _first_object(text)
    if obj is None:
        raise Refused("answer", "unparseable: the answer holds no JSON object.")
    for key, kind in (("negative", dict), ("positive", dict), ("rationale", str)):
        if not isinstance(obj.get(key), kind):
            raise Refused("answer", f"unparseable: the answer's {key!r} is missing or not a "
                                    f"JSON {'object' if kind is dict else 'string'}.")
    return obj


class Drafting:
    """What drafting and admitting a pair need: the registry, the active cases and their
    scenarios, and the resolved clauses the builder grades with."""

    def __init__(self, t, root: pathlib.Path):
        self.t, self.root = t, root
        self.registry = _load_json(root / kmu.REGISTRY)
        self.index = kmu._index(self.registry)
        self.cases = kmu._cases(root)
        self.clauses, self.inferences, self.conflicts = regenerate.keri_registry(root)
        self.entries = {}  # case id -> the keri-v1.0.1 scenario entry it was built from
        for scenario in _scenario_files(root):
            if scenario["profile"] != PROFILE:
                continue
            for entry in scenario["cases"]:
                self.entries[entry["id"]] = entry
                if "companion" in entry:
                    self.entries[entry["companion"]["id"]] = entry
        self.vocabulary = vocabulary(root)
        self.keys_used = _keys_used(root)
        self.procedure = procedure(root)

    # -- the prompt -------------------------------------------------------------------------------

    def examples(self, mutant: str) -> list[dict]:
        """EXAMPLES scenarios: first those whose cases cite one of the mutant's keys, then those
        that expect the reason its check gives, then the smallest."""
        m = kmu.MUTANTS[mutant]
        ranked: dict[str, tuple] = {}
        for case in self.cases:
            entry = self.entries.get(case["id"])
            if entry is None:
                continue
            cites = bool(kmu._citations(case, self.index) & set(m.clauses))
            reasons = {tag.split("/", 1)[1] for msg in entry["messages"]
                       for tag in msg.get("expect", [])}
            score = (not cites, m.check not in reasons, len(json.dumps(entry)), entry["id"])
            ranked[entry["id"]] = min(ranked.get(entry["id"], score), score)
        chosen = sorted(ranked, key=ranked.get)[:EXAMPLES]
        by_id = {e["id"]: e for e in self.entries.values()}
        return [by_id[i] for i in chosen]

    def prompt(self, mutant: str) -> str:
        m = kmu.MUTANTS[mutant]
        sources = []
        for key in m.clauses:
            kind = "clauses" if key in self.registry["clauses"] else "inferences"
            rec = self.registry[kind][key]
            sources.append(f"- `{key}` (section \"{rec['section']}\"): \"{rec['quote']}\"")
            if "inference" in rec:
                sources.append(f"  The suite's inference from it: {rec['inference']}")
        if not sources:
            sources = ["No clause or inference of the suite's registry is keyed to this check."]
        examples = "\n\n".join(json.dumps(e, indent=1) for e in self.examples(mutant))
        keys = "\n".join(f"- {where}: " + "; ".join(f"`{k}` ({' or '.join(kinds)})"
                                                    for k, kinds in names.items())
                         for where, names in self.keys_used.items())
        return PROMPT.format(what=m.what, mutant=mutant, sources="\n".join(sources),
                             procedure=self.procedure, builder=keri_events.__doc__.strip(),
                             keys=keys, tags=", ".join(self.vocabulary), examples=examples)

    # -- the gates --------------------------------------------------------------------------------

    def _build(self, mutant: str, scenario, n: int, role: str) -> tuple[dict, list[dict]]:
        """G1: the scenario built as the generator builds a keri-v1.0.1 case."""
        if not isinstance(scenario, dict):
            raise Refused("G1", f"The {role} is not a JSON object.")
        for name in ("events", "messages"):
            items = scenario.get(name)
            if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
                raise Refused("G1", f"The {role}'s {name} is not a list of 1 to {MAX_ITEMS}.")
        cid = f"DRAFT-{mutant}-{n}"
        draft = {k: v for k, v in scenario.items() if k not in ("status", "dispute")}
        draft.update(id=cid, key=cid, profile=PROFILE)
        if isinstance(draft.get("companion"), dict):
            draft["companion"] = {**draft["companion"], "id": f"{cid}c", "key": f"{cid}c"}
        try:
            built = build_keri_case(self.t, f"draft:{mutant}", draft, self.clauses,
                                    self.inferences, self.conflicts, True)
        except Exception as e:  # noqa: BLE001 - drafted input; any failure refuses it, named
            message = getattr(e, "message", str(e))
            gap = isinstance(e, ScenarioError) and "not modelled" in message
            what = "is beyond the reference model" if gap else "does not build"
            raise Refused("G1", f"The {role} {what}: {type(e).__name__}: {message}",
                          gap) from None
        return draft, built

    def _catch(self, mutant: str, built: list[dict]) -> str:
        """G3: MUST or other, by the assertions of the built negative that cite the mutant's
        keys and fail under it where the reference model passes them."""
        m = kmu.MUTANTS[mutant]
        keys = set(m.clauses)
        levels, elsewhere = set(), set()
        for case in built:
            try:
                reference = kmu._outcome(self.t, case)
                with m.make():
                    mutated = kmu._outcome(self.t, case)
            except Exception as e:  # noqa: BLE001 - the mutant's failure, named
                raise Refused("G3", f"The mutant {mutant} cannot read the negative: "
                                    f"{type(e).__name__}: {e}") from None
            cites = [kmu._citations({"id": case["id"], "assertions": [a]}, self.index)
                     for a in case["assertions"]]
            keep = [i for i, c in enumerate(cites) if c & keys]

            def only(outcome, keep=keep):
                return {p: None if got is None else tuple(got[i] for i in keep)
                        for p, got in outcome.items()}

            sub = {**case, "assertions": [case["assertions"][i] for i in keep]}
            levels.add(kmu._catch(sub, only(reference), only(mutated)))
            for i, c in enumerate(cites):
                one = {**case, "assertions": [case["assertions"][i]]}
                if kmu._catch(one, only(reference, [i]), only(mutated, [i])):
                    elsewhere |= c
        if "MUST" in levels:
            return "MUST"
        if "other" in levels:
            return "other"
        if elsewhere:
            raise Refused("G3", f"The mutant {mutant} changes only assertions that cite "
                                f"{', '.join(sorted(elsewhere))}, not "
                                f"{', '.join(sorted(keys)) or 'any clause'}.")
        raise Refused("G3", f"The mutant {mutant} changes no assertion of the negative.")

    def admit(self, mutant: str, answer: dict) -> tuple[str, dict]:
        """How the mutant is caught, and the provisional drafts, if the pair passes every gate;
        otherwise Refused."""
        negative, neg_built = self._build(mutant, answer["negative"], 1, "negative")
        positive, pos_built = self._build(mutant, answer["positive"], 2, "positive")
        streams = [bytes.fromhex(m["stream"]) for m in pos_built[0]["input"]["messages"]]
        last = km.run(self.t, streams, "all").outcome[-1]
        if last.state != "seen":
            raise Refused("G2", f"The positive's last message is not seen: the reference model "
                                f"gives {last.tag} at its final reading.")
        if pos_built[0]["input"]["messages"] == neg_built[0]["input"]["messages"]:
            raise Refused("G2", "The positive delivers the same messages as the negative.")
        level = self._catch(mutant, neg_built)
        return level, {"negative": negative, "positive": positive}

    def draft(self, mutant: str, model: str, timeout: int) -> Verdict:
        """Ask the model for one target's pair and put it through the gates."""
        verdict = Verdict(mutant, model)
        try:
            verdict.raw = call_model(model, self.prompt(mutant), timeout)
        except GeneratorError as e:
            verdict.gate, verdict.reason, verdict.error = "model", str(e), True
            return verdict
        try:
            answer = parse_answer(verdict.raw)
            verdict.level, verdict.drafts = self.admit(mutant, answer)
        except Refused as r:
            verdict.gate, verdict.reason, verdict.gap = r.gate, r.reason, r.gap
            return verdict
        verdict.admitted = True
        verdict.drafts["rationale"] = answer["rationale"]
        return verdict


# -- the report ---------------------------------------------------------------------------------

def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render(verdicts: list[Verdict], model: str, day: str) -> str:
    admitted = [v for v in verdicts if v.admitted]
    lines = [f"# KERI drafts, {day}", "",
             (f"Drafted by `{model}` with scripts/draft-keri-cases. {len(admitted)} of "
              f"{len(verdicts)} targets admitted. An admitted pair passed every gate and is in "
              f"`<mutant>.json`, ready for a maintainer to adopt by hand; each answer as the "
              f"model gave it is in `<mutant>.answer.txt`."), "",
             "| Mutant | Result | Gate | Why |", "| --- | --- | --- | --- |"]
    for v in verdicts:
        if v.admitted:
            why = ("caught by a MUST assertion" if v.level == "MUST"
                   else "caught only by a SHOULD or INTEROP assertion")
            lines.append(f"| `{v.mutant}` | admitted | all | {why} |")
        else:
            result = "error" if v.error else "refused"
            lines.append(f"| `{v.mutant}` | {result} | {v.gate} | {_cell(v.reason)} |")
    gaps = [v for v in verdicts if v.gap]
    lines += ["", "## Model gaps", ""]
    lines += ([f"- `{v.mutant}`: {v.reason}" for v in gaps]
              or ["No draft was beyond the reference model."])
    return "\n".join(lines) + "\n"


def write(out: pathlib.Path, verdicts: list[Verdict], model: str, day: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(render(verdicts, model, day), encoding="utf-8")
    for v in verdicts:
        if v.raw is not None:
            (out / f"{v.mutant}.answer.txt").write_bytes(v.raw)
        if v.admitted:
            doc = {"mutant": v.mutant, "model": model, "catch": v.level, **v.drafts}
            (out / f"{v.mutant}.json").write_text(json.dumps(doc, indent=2) + "\n",
                                                  encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mutant", action="append", help="a target mutant (repeatable)")
    parser.add_argument("--model", choices=sorted(MODELS), default="claude")
    parser.add_argument("--out", type=pathlib.Path, help="the folder to write the drafts to")
    parser.add_argument("--timeout", type=int, default=TIMEOUT, help="seconds per model call")
    args = parser.parse_args(argv)
    root = ROOT
    day = _today()
    out = (args.out or root / DRAFTS / day).resolve()
    for guarded in ("cases", "scenarios"):
        if out.is_relative_to((root / guarded).resolve()):
            print(f"{E_OUT_PLACE}: {out} is under {guarded}/, which only the generator and the "
                  f"maintainers write; choose another --out.", file=sys.stderr)
            return 3
    try:
        t = tables.load(spec_source.load_spec())
        names = targets(t, root, args.mutant)
        drafting = Drafting(t, root)
    except spec_source.SpecUnavailable as e:
        print(str(e), file=sys.stderr)
        return 2
    except GeneratorError as e:
        print(str(e), file=sys.stderr)
        return 3
    except (ValueError, KeyError, TypeError, LookupError, AttributeError, OSError) as e:
        print(f"{E_SCENARIO}: the KERI cases cannot be read: {type(e).__name__}: {e}",
              file=sys.stderr)
        return 3
    verdicts = []
    for name in names:
        v = drafting.draft(name, args.model, args.timeout)
        verdicts.append(v)
        print(f"{name}: {'admitted (' + v.level + ')' if v.admitted else v.gate}",
              file=sys.stderr)
    try:
        write(out, verdicts, args.model, day)
    except OSError as e:
        print(f"{E_OUT}: the drafts could not be written to {out} "
              f"({e.strerror or type(e).__name__}); fix the folder and try again.",
              file=sys.stderr)
        return 4
    print(f"{sum(v.admitted for v in verdicts)} of {len(verdicts)} targets admitted; "
          f"report at {out / 'report.md'}")
    return 2 if any(v.error for v in verdicts) else 0
