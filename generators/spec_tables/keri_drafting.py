"""Draft KERI scenario pairs with a cloud model, and admit or refuse each through gates in code
(this.i 4c482nrj and its child 9enl9tw7).

    scripts/draft-keri-cases [--mutant NAME ...] [--model claude|codex] [--out DIR]
                             [--timeout SECONDS]

The targets are the mutants of keri_mutation that no active case catches and that are not
shadowed, or the ones named with ``--mutant``. For each, the model is asked once for a negative
scenario that the target's check refuses and a positive variant that the reference model accepts.
It is shown the mutant, the quotes of the clauses and inferences it is keyed by, a few committed
scenarios as examples of the format, the suite's decision procedure from docs/design.md, and the
expect tags the reference model can give. It is not meant to see keri_model.py, so that the
expectations it writes come from the text and not from the model that checks them. Claude runs
with no tools, in an empty folder; Codex runs in an empty folder too, but its read-only sandbox
can still read files, so for Codex that isolation is by instruction only, and the report says so.
Either runs with an environment scrubbed down to what its command needs (ENVIRONMENT and its own
configuration variable), so no credential of the session's reaches an answer, and its output is
bounded while it runs: past MAX_ANSWER + 1 bytes it is stopped, and only a tail of its standard
error is kept.

Three gates, none of which involves the drafting model, decide what is admitted:

- G1, double entry: each scenario builds with ``build_keri_case``, as the generator builds a
  keri-v1.0.1 case, under a provisional id DRAFT-<mutant>-N. A scenario whose ``expect`` is not
  what the reference model gives is refused, and one the model refuses as not modelled is
  reported as a model gap, to become a tick.
- G2, positive pair: the positive has the negative's events by name and its delivery sequence,
  differs from it in exactly one event or exactly one delivery, which may be any of them (a check
  against held state is answered by changing the event that holds it), and its target messages
  are seen at their final reading.
- G3, mutation acceptance: the negative has target messages, those whose reference reading is the
  tag the target check gives (``target_tags``), and under the target mutant an assertion that
  cites one of the mutant's clauses or inferences and is on a target message, or on the key state
  of a target message's identifier, fails where the reference model passes it, graded by
  keri_mutation's own per-policy outcome and catch functions. The report says whether a MUST
  assertion catches it or only a SHOULD or INTEROP one.

A negative whose events and messages are a committed scenario's is refused as copied, before any
gate. A positive may be one: the accepted baseline a negative varies is often a committed case.

Nothing is written under cases/ or scenarios/. The report, each answer as the model gave it, and
each admitted pair ready for a maintainer to adopt by hand go to ``--out``, by default
``.ignored/drafts/<YYYY-MM-DD>/``.

Exit status: 0 the run completed, whatever was refused; 2 the specification text was unavailable,
or a model call failed for some target in a way retrying can help (recorded in the report); 3 an
input was refused (an unknown mutant, cases or a registry that cannot be read, an output folder
under cases/ or scenarios/), or a model could not be started at all; 4 the report could not be
written. Errors print a coded message on
standard error.
"""

import argparse
import ast
import datetime
import errno
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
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
MAX_DEPTH = 32  # JSON nesting in an answer; a committed scenario nests about 8 deep
STDERR_TAIL = 4096  # bytes of a model's standard error kept, from its end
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
# The environment a model's command keeps: these, any LC_* variable, and its own configuration
# variable. Everything else of the session's, a token included, is dropped.
ENVIRONMENT = ("PATH", "HOME", "LANG", "TMPDIR")
MODEL_ENVIRONMENT = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
ISOLATION = ("Isolation by instruction: the codex sandbox can read files, so only the prompt "
             "keeps the drafting model from reading the suite's reference model.")
# The readings a mutant that replaces a method, rather than dropping one keri_model.enforced
# check, is about: the tags a message reaches where the replaced method decides it. A dropped
# check's tag is read from keri_model's source (check_tags).
REPLACED = {
    "escrow-thresholds": ("4/signing-threshold", "4/witness-threshold"),
    "conflict": ("5/conflict",),
    "recovery": ("5/supersedes",),
    "recovery-delegated": ("5/supersedes-b1", "5/supersedes-b2", "5/supersedes-b3"),
    "wit-list-order": ("6/accepted",),
    "controlling-keys": ("6/accepted", "2/unverified"),
    "accepts-nothing": ("6/accepted",),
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
# The model's command could not be started for now, or it exited with a failure.
E_MODEL = "e.env.kcs-draft.model.r"
# The model's command is not installed, or cannot be run, so repeating the call cannot help.
E_MODEL_MISSING = "e.env.kcs-draft.model-missing.f"
# The model did not answer within the time allowed.
E_MODEL_TIMEOUT = "e.env.timeout.kcs-draft-model.r"
# A --mutant that names no mutant of keri_mutation.
E_MUTANT = "e.input.range.kcs-draft-mutant.f"
# An --out folder under cases/ or scenarios/, which only the generator and maintainers write.
E_OUT_PLACE = "e.input.range.kcs-draft-out.f"
# The report or a draft could not be written, for a reason that may pass (a full disk).
E_OUT = "e.env.filesystem.kcs-draft-out.r"
# A regular file, a folder or a permission blocks the path a report or draft is written to.
E_OUT_BLOCKED = "e.env.filesystem.kcs-draft-out-blocked.f"
# A report, answer or draft would be written through an existing symlink, which is never done.
E_OUT_LINK = "e.env.filesystem.kcs-draft-out-link.f"
# docs/design.md no longer holds the decision procedure where this module looks for it.
E_DESIGN = "e.self.unknown.kcs-draft-design.f"


class Refused(Exception):
    """A draft that a gate refuses: the gate (``answer``, ``copied``, ``G1``, ``G2`` or ``G3``),
    why, and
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
    code: str | None = None  # the error's code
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


def check_tags() -> dict[str, str]:
    """For each keri_model.enforced check named by a literal, the tag of the reading it gives: the
    reason the ``if`` that makes the check returns, at the step of the function it is in, or the
    Outcome it returns."""
    tags = {}
    tree = ast.parse(pathlib.Path(km.__file__).read_text(encoding="utf-8"))
    for func in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in (n for n in ast.walk(func) if isinstance(n, ast.If)):
            checks = [c.args[0].value for c in ast.walk(node.test)
                      if isinstance(c, ast.Call) and getattr(c.func, "id", None) == "enforced"
                      and isinstance(c.args[0], ast.Constant)]
            returned = [s.value for s in node.body if isinstance(s, ast.Return)]
            if not (checks and returned):
                continue
            value = returned[-1]
            if isinstance(value, ast.Call):  # Outcome(state, step, reason)
                tag = f"{value.args[1].value}/{value.args[2].value}"
            else:
                tag = f"{REASON_STEPS[func.name]}/{value.value}"
            tags.update(dict.fromkeys(checks, tag))
    return tags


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


def held_back(root: pathlib.Path) -> dict[str, list[str]]:
    """Each mutant whose registry keys a disputed KERI case cites, with those cases' ids: a target
    the drafting step leaves alone (this.i: The drafting step does not draft a check whose clauses
    a disputed case cites). A disputed case is one whose reading an implementation contradicts,
    and the gates would admit a draft that takes the suite's side of it, which would settle the
    dispute without anyone deciding to. A draft case holds nothing back; its expected values are
    advisory because an implementation is still moving, not because its reading is contested."""
    index = kmu._index(_load_json(root / kmu.REGISTRY))
    held: dict[str, list[str]] = {}
    for path in sorted((root / kmu.CASE_DIR).glob("*.json")):
        case = _load_json(path)
        if case.get("operation") != kmu.OPERATION or case.get("status") != "disputed":
            continue
        cited = kmu._citations(case, index)
        for name, mutant in kmu.MUTANTS.items():
            if cited & set(mutant.clauses):
                held.setdefault(name, []).append(case["id"])
    return held


def _environment(model: str) -> dict[str, str]:
    """The session's environment, scrubbed to what the model's command needs to run."""
    own = MODEL_ENVIRONMENT[model]
    return {k: v for k, v in os.environ.items()
            if k in ENVIRONMENT or k.startswith("LC_") or k == own}


def _stop(proc) -> None:
    """Kill the model's command and everything it started, if any of it is still running."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # it had already exited, which is what killing it was for


def call_model(model: str, prompt: str, timeout: int) -> bytes:
    """The model's answer to ``prompt``, at most MAX_ANSWER + 1 bytes of it: a model that writes
    more is stopped as it does, and its answer refused as too long when it is parsed. The model
    runs in an empty temporary folder, with a scrubbed environment, in a session of its own so
    that it and whatever it starts can be stopped together."""
    argv = MODELS[model]
    with tempfile.TemporaryDirectory(prefix="kcs-draft-") as folder:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, cwd=folder, env=_environment(model),
                                    start_new_session=True)
        except (FileNotFoundError, PermissionError) as e:
            raise GeneratorError(f"{model} could not be started ({e.strerror or e}); install it "
                                 f"and put it on PATH, then run again.", E_MODEL_MISSING) from None
        except OSError as e:
            raise GeneratorError(f"{model} could not be started ({e.strerror or e}); try again.",
                                 E_MODEL) from None
        out, tail, overflow = bytearray(), bytearray(), threading.Event()

        def feed():
            try:
                proc.stdin.write(prompt.encode("utf-8"))
                proc.stdin.close()
            except OSError:  # it stopped reading; its exit status says why
                pass

        def read_out():
            while chunk := proc.stdout.read1(65536):
                out.extend(chunk)
                if len(out) > MAX_ANSWER:
                    overflow.set()
                    _stop(proc)
                    return

        def read_err():
            while chunk := proc.stderr.read1(65536):
                tail.extend(chunk)
                del tail[:-STDERR_TAIL]

        threads = [threading.Thread(target=f, daemon=True) for f in (feed, read_out, read_err)]
        for thread in threads:
            thread.start()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise GeneratorError(f"{model} did not answer within {timeout} seconds; try again, "
                                 f"or allow longer with --timeout.", E_MODEL_TIMEOUT) from None
        finally:
            _stop(proc)
            proc.wait()
            for thread in threads:
                thread.join()
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()
    if overflow.is_set():
        return bytes(out[:MAX_ANSWER + 1])
    if proc.returncode != 0:
        text = tail.decode("utf-8", "replace")[-400:].strip()
        raise GeneratorError(f"{model} exited with status {proc.returncode}: {text}", E_MODEL)
    return bytes(out)


def _first_object(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start >= 0:
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            obj = None
        except RecursionError:
            raise Refused("answer", "unparseable: the answer nests JSON deeper than the decoder "
                                    "can read.") from None
        if isinstance(obj, dict):
            return obj
        start = text.find("{", start + 1)
    return None


def _depth(obj) -> int:
    """How deeply a decoded JSON value nests, counted without recursion."""
    deepest, stack = 0, [(obj, 1)]
    while stack:
        node, depth = stack.pop()
        deepest = max(deepest, depth)
        children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        stack.extend((child, depth + 1) for child in children)
    return deepest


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
    if _depth(obj) > MAX_DEPTH:
        raise Refused("answer", f"unparseable: the answer nests JSON more than {MAX_DEPTH} "
                                f"deep, deeper than any scenario.")
    for key, kind in (("negative", dict), ("positive", dict), ("rationale", str)):
        if not isinstance(obj.get(key), kind):
            raise Refused("answer", f"unparseable: the answer's {key!r} is missing or not a "
                                    f"JSON {'object' if kind is dict else 'string'}.")
    return obj


def _fingerprint(scenario: dict) -> str:
    return json.dumps([scenario["events"], scenario["messages"]], sort_keys=True)


def _sans_expect(delivery: dict) -> dict:
    return {k: v for k, v in delivery.items() if k != "expect"}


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
        # Every committed keri.process scenario's events and messages, so a copy is recognized.
        self.committed = {_fingerprint(entry): entry["id"] for scenario in _scenario_files(root)
                          for entry in scenario["cases"]}
        self.vocabulary = vocabulary(root)
        self.check_tags = check_tags()
        self.keys_used = _keys_used(root)
        self.procedure = procedure(root)

    def target_tags(self, mutant: str) -> set[str]:
        """The readings the target check gives a message it decides: the tag its ``if`` returns
        in keri_model, for a dropped check named by a literal; the tag named for the check, for
        one named by a variable; the declared tags, for a replaced method."""
        m = kmu.MUTANTS[mutant]
        if mutant in REPLACED:
            return set(REPLACED[mutant])
        if m.check in self.check_tags:
            return {self.check_tags[m.check]}
        return {tag for tag in self.vocabulary if tag.split("/", 1)[1] == m.check}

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
        copied = self.committed.get(_fingerprint(scenario)) if role == "negative" else None
        if copied:
            raise Refused("copied", f"The negative has the events and messages of committed "
                                    f"scenario {copied}, so it adds no coverage.")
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

    @staticmethod
    def _on_target(assertion: dict, targets: list[int], pres: set[str]) -> bool:
        """Whether an assertion is about a target message, or about the key state of a target
        message's identifier."""
        return (assertion.get("message") in targets
                or (assertion["check"] == "key_state" and assertion["aid"] in pres))

    def _catch(self, mutant: str, built: list[dict], targets: list[int]) -> str:
        """G3: MUST or other, by the assertions of the built negative that cite the mutant's
        keys, are on a target message or its identifier's key state, and fail under the mutant
        where the reference model passes them."""
        m = kmu.MUTANTS[mutant]
        keys = set(m.clauses)
        streams = [bytes.fromhex(x["stream"]) for x in built[0]["input"]["messages"]]
        ideal = km.run(self.t, streams, "all")
        pres = {ideal.parsed[i].pre for i in targets}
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
            keep = [i for i, (a, c) in enumerate(zip(case["assertions"], cites, strict=True))
                    if c & keys and self._on_target(a, targets, pres)]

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
                                f"{', '.join(sorted(elsewhere))} or that are not about a target "
                                f"message (message {', '.join(map(str, targets))}) or its "
                                f"identifier's key state, so none shows "
                                f"{', '.join(sorted(keys)) or 'the check'}.")
        raise Refused("G3", f"The mutant {mutant} changes no assertion of the negative.")

    def _pair(self, negative: dict, positive: dict, pos_built: list[dict],
              targets: list[int]) -> None:
        """G2: the positive is the negative with exactly one event or one delivery changed, any of
        them, and each target message is seen in it. The change need not be a target message's:
        a check against held state is answered by changing the event that holds it."""
        names = [e["name"] for e in negative["events"]]
        sent = [d["event"] for d in negative["messages"]]
        if (names != [e["name"] for e in positive["events"]]
                or sent != [d["event"] for d in positive["messages"]]):
            raise Refused("G2", "The positive does not have the negative's events and deliveries, "
                                "by name and in order, so it is no variant of it.")
        events = [n for n, a, b in zip(names, negative["events"], positive["events"], strict=True)
                  if a != b]
        deliveries = [i for i, (a, b) in enumerate(zip(negative["messages"], positive["messages"],
                                                       strict=True))
                      if _sans_expect(a) != _sans_expect(b)]
        if not (events or deliveries):
            raise Refused("G2", "The positive has the same events and deliveries as the negative.")
        changes = [f"event {n}" for n in events] + [f"delivery {i}" for i in deliveries]
        if len(changes) > 1:
            raise Refused("G2", f"The positive differs from the negative in more than exactly one "
                                f"event or delivery: {', '.join(changes)}.")
        streams = [bytes.fromhex(x["stream"]) for x in pos_built[0]["input"]["messages"]]
        readings = km.run(self.t, streams, "all").outcome
        for i in targets:
            if readings[i].state != "seen":
                raise Refused("G2", f"The positive's target message {i} is not seen: the "
                                    f"reference model gives {readings[i].tag} at its final "
                                    f"reading.")

    def admit(self, mutant: str, answer: dict) -> tuple[str, dict]:
        """How the mutant is caught, and the provisional drafts, if the pair passes every gate;
        otherwise Refused. The target messages are found once both scenarios build, because G2
        compares the pair on them."""
        negative, neg_built = self._build(mutant, answer["negative"], 1, "negative")
        positive, pos_built = self._build(mutant, answer["positive"], 2, "positive")
        tags = self.target_tags(mutant)
        targets = [i for i, d in enumerate(negative["messages"]) if set(d["expect"]) & tags]
        if not targets:
            raise Refused("G3", f"No message of the negative reaches {', '.join(sorted(tags))}, "
                                f"the reading the {mutant} check gives, so the pair does not "
                                f"exercise that check.")
        self._pair(negative, positive, pos_built, targets)
        level = self._catch(mutant, neg_built, targets)
        return level, {"negative": negative, "positive": positive}

    def draft(self, mutant: str, model: str, timeout: int) -> Verdict:
        """Ask the model for one target's pair and put it through the gates."""
        verdict = Verdict(mutant, model)
        try:
            verdict.raw = call_model(model, self.prompt(mutant), timeout)
        except GeneratorError as e:
            verdict.gate, verdict.reason, verdict.error, verdict.code = "model", str(e), True, e.code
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


def render(verdicts: list[Verdict], model: str, day: str,
           held: dict[str, list[str]] | None = None) -> str:
    admitted = [v for v in verdicts if v.admitted]
    held = held or {}
    lines = [f"# KERI drafts, {day}", "",
             (f"Drafted by `{model}` with scripts/draft-keri-cases. {len(admitted)} of "
              f"{len(verdicts)} targets admitted, and {len(held)} held back. An admitted pair passed every gate and is in "
              f"`<mutant>.json`, ready for a maintainer to adopt by hand; each answer as the "
              f"model gave it is in `<mutant>.answer.txt`."), "",
             *([ISOLATION, ""] if model == "codex" else []),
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
    lines += ["", "## Held back", "",
              ("A disputed case cites the clauses of each check below, so no draft was asked for: "
               "an active case would take the suite's side of the dispute without anyone "
               "deciding to. Settle the dispute first."), ""]
    lines += ([f"- `{name}`: disputed {', '.join(ids)}" for name, ids in held.items()]
              or ["No target was held back."])
    return "\n".join(lines) + "\n"


def _write(path: pathlib.Path, data: bytes) -> None:
    """Write a file, never through a symlink already at ``path`` (ELOOP), readable only by its
    owner: a model's answer is unreviewed text."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def write(out: pathlib.Path, verdicts: list[Verdict], model: str, day: str,
          held: dict[str, list[str]] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    _write(out / "report.md", render(verdicts, model, day, held).encode("utf-8"))
    for v in verdicts:
        if v.raw is not None:
            _write(out / f"{v.mutant}.answer.txt", v.raw)
        if v.admitted:
            doc = {"mutant": v.mutant, "model": model, "catch": v.level, **v.drafts}
            _write(out / f"{v.mutant}.json", (json.dumps(doc, indent=2) + "\n").encode("utf-8"))


# A path the drafts cannot be written to until someone changes it: retrying cannot help.
BLOCKED = (FileExistsError, NotADirectoryError, IsADirectoryError, PermissionError)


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
        disputed = held_back(root)
        held = {n: disputed[n] for n in names if n in disputed}
        names = [n for n in names if n not in held]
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
        write(out, verdicts, args.model, day, held)
    except OSError as e:
        if e.errno == errno.ELOOP:
            code, fix = E_OUT_LINK, ("a file there is a symlink, which drafts are never "
                                     "written through; remove it")
        elif isinstance(e, BLOCKED):
            code, fix = E_OUT_BLOCKED, f"{e.strerror}; free the path or choose another --out"
        else:
            code, fix = E_OUT, f"{e.strerror or type(e).__name__}; try again"
        print(f"{code}: the drafts could not be written to {out} ({fix}).", file=sys.stderr)
        return 4
    for name, ids in held.items():
        print(f"{name}: held back, disputed {', '.join(ids)}", file=sys.stderr)
    print(f"{sum(v.admitted for v in verdicts)} of {len(verdicts)} targets admitted, "
          f"{len(held)} held back; report at {out / 'report.md'}")
    errors = [v.code for v in verdicts if v.error]
    if any(code.endswith(".f") for code in errors):
        return 3
    return 2 if errors else 0
