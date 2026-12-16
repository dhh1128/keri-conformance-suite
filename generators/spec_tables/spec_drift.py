"""Find where a specification has moved past the text the suite pins (this.i 0ty3r0qr).

    scripts/spec-drift tags
        list each spec's release tags that sort after its pinned tag; exit 1 if there are any
    scripts/spec-drift diff --spec keri --ref v1.1 [--repo-dir DIR] [--out FILE]
        compare the keyword sentences of the pinned text with the text at REF, and check that
        every quote a case cites from the pinned text still resolves there

The compared text comes from the spec's GitHub repository, at the commit REF names when the
command runs (``git ls-remote``, then the raw file at that commit), or from a local clone given
with ``--repo-dir``. It is not hash-pinned, since the point is to see it move; the report records
the commit and SHA-256 it read (this.i 72fwsj2d). The report is written to standard output or to
FILE, and is not committed.

Classes (this.i 28skqjhx). Each keyword sentence of the pinned text (``clause_coverage``'s
enumeration) is paired with at most one sentence of the compared text, in this order:

- unchanged: the same text under the same heading;
- moved: the same text under another heading;
- changed: the closest remaining sentence, when the two sentences' words have a similarity of at
  least SAME_SECTION under the same heading or CROSS_SECTION under another;
- removed and added: what is left on each side.

Triage is keyed by a sentence's exact text, so an unchanged or moved sentence keeps its triage
and a changed one loses it. The report shows a changed sentence's old triage beside it as a hint
and carries nothing over. A moved sentence whose triage names its section is flagged, because
the section it names is no longer where the sentence is.

Exit status: 0 success (for ``tags``, no newer release); 1 ``tags`` found a newer release; 2 a
text is unavailable, or git failed in a way retrying could clear; 3 an input was refused (a ref
that names nothing or names two things, a case or triage file the coverage tool cannot read);
4 the report could not be written. Errors print a coded message on standard error.
"""

import argparse
import dataclasses
import difflib
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections import defaultdict, deque
from dataclasses import dataclass

from . import clause_coverage as cc
from . import spec_source
from .errors import GeneratorError

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMAND = "scripts/spec-drift"
GIT_TIMEOUT_SECONDS = 60

# The least similarity, over the two sentences' words, at which a remaining sentence counts as a
# rewording of a removed one: under the same heading, and under another heading. They route a
# sentence to a reader and decide nothing, so they are deliberately crude.
SAME_SECTION = 0.6
CROSS_SECTION = 0.85

# Error codes, per Bakobo's error-code standard: the obstacle, then whether retrying could help.
# A ref that names no branch, tag or commit.
E_REF = "e.input.range.kcs-drift-ref.f"
# A ref that names both a branch and a tag.
E_REF_AMBIGUOUS = "e.input.range.kcs-drift-ref-ambiguous.f"
# git could not be run, timed out, or failed to list or show what was asked.
E_GIT = "e.env.kcs-drift.git.r"
# The spec's text file does not exist at the commit a ref names.
E_NO_FILE = "e.input.range.kcs-drift-file.f"
# A compared text that is not UTF-8.
E_TEXT = "e.input.format.kcs-drift-text.f"
# The report file could not be written.
E_OUT = "e.env.filesystem.kcs-drift-out.f"
# A pin's tag is not a release version (spec_source.py would need correcting).
E_PIN_TAG = "e.input.format.kcs-drift-pin-tag.f"

OBLIGATIONS = ("MUST", "SHOULD")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)")


class DriftError(GeneratorError):
    pass


def pins() -> dict[str, spec_source.Pin]:
    """The pin of each spec, by label, as spec_source.py states them now. One per spec until a
    release gives a spec a second pin (~4ndg)."""
    return {"cesr": spec_source.cesr_pin(), "keri": spec_source.KERI, "acdc": spec_source.ACDC}


@dataclass(frozen=True)
class Text:
    """One text of a spec. ``pin.tag`` is the ref it was read at and ``pin.sha256`` its hash."""

    pin: spec_source.Pin
    text: str


# --- Classifying sentences ----------------------------------------------------------------------


def section_text(s: cc.Sentence) -> str | None:
    return s.section.text if s.section else None


_WORDS = re.compile(r"[\w'-]+")


def similarity(a: str, b: str) -> float:
    """How alike two sentences' words are, from 0 to 1, ignoring punctuation."""
    return difflib.SequenceMatcher(None, _WORDS.findall(a), _WORDS.findall(b),
                                   autojunk=False).ratio()


@dataclass
class Drift:
    unchanged: list[tuple[cc.Sentence, cc.Sentence]]
    moved: list[tuple[cc.Sentence, cc.Sentence]]
    changed: list[tuple[cc.Sentence, cc.Sentence, float]]
    added: list[cc.Sentence]
    removed: list[cc.Sentence]


def _pair_by(key, old: list, new: list) -> tuple[list, list, list]:
    """Pair each sentence of ``old`` with the first unpaired sentence of ``new`` that has the
    same ``key``; return the pairs and what is left on each side, in text order."""
    waiting: dict = defaultdict(deque)
    for n in new:
        waiting[key(n)].append(n)
    pairs, old_left, taken = [], [], set()
    for o in old:
        if waiting[key(o)]:
            n = waiting[key(o)].popleft()
            pairs.append((o, n))
            taken.add(id(n))
        else:
            old_left.append(o)
    return pairs, old_left, [n for n in new if id(n) not in taken]


def classify(old: list[cc.Sentence], new: list[cc.Sentence]) -> Drift:
    unchanged, old, new = _pair_by(lambda s: (s.text, section_text(s)), old, new)
    moved, old, new = _pair_by(lambda s: s.text, old, new)
    candidates = []
    for i, o in enumerate(old):
        for j, n in enumerate(new):
            ratio = similarity(o.text, n.text)
            least = SAME_SECTION if section_text(o) == section_text(n) else CROSS_SECTION
            if ratio >= least:
                candidates.append((-ratio, i, j))
    changed, used_old, used_new = [], set(), set()
    for neg, i, j in sorted(candidates):
        if i not in used_old and j not in used_new:
            used_old.add(i)
            used_new.add(j)
            changed.append((old[i], new[j], -neg))
    changed.sort(key=lambda c: c[0].line)
    return Drift(unchanged, moved, changed,
                 [n for j, n in enumerate(new) if j not in used_new],
                 [o for i, o in enumerate(old) if i not in used_old])


# --- Quotes the cases cite ----------------------------------------------------------------------


@dataclass(frozen=True)
class Unresolved:
    quote: str
    section: str | None  # the heading the case records for it, if it records one
    cited_as: str  # clause, inference or basis
    problem: str
    cases: tuple[str, ...]


def _cited(a: dict, label: str, commit: str):
    """The (cited_as, quote, section) of each quote ``a`` cites from the text (label, commit)."""
    clause = a.get("clause")
    if clause and (clause["spec"], clause["commit"]) == (label, commit):
        yield "clause", clause["quote"], clause.get("section")
        if "inferred_from" in a:
            inferred = a["inferred_from"]
            yield "inference", inferred["quote"], inferred.get("section")
    basis = cc._quoted_basis(a)
    if basis and (basis["spec"], basis["commit"]) == (label, commit):
        yield "basis", basis["quote"], basis["section"]


def _problem(text: str, quote: str, section: str | None) -> str | None:
    lines = [n for n, line in enumerate(text.splitlines(), start=1) if quote in line]
    if not lines:
        return "not found"
    if len(lines) > 1 or text.splitlines()[lines[0] - 1].count(quote) > 1:
        return f"found more than once (lines {', '.join(map(str, lines))})"
    if section is None:
        return None
    try:
        heading = spec_source.section_of_line(text, lines[0]).text
    except LookupError:
        return "now under no heading"
    return None if heading == section else f"now under the heading {heading!r}"


def unresolved_quotes(cases: list[dict], label: str, commit: str, text: str) -> list[Unresolved]:
    """Each quote the cases cite from the pinned text (label, commit) that does not appear exactly
    once in ``text``, or that appears there under a heading other than the one the case records."""
    found: dict[tuple, set[str]] = {}
    for case in cases:
        for a in case["assertions"]:
            for cited_as, quote, section in _cited(a, label, commit):
                problem = _problem(text, quote, section)
                if problem:
                    found.setdefault((quote, section, cited_as, problem), set()).add(case["id"])
    return [Unresolved(*key, tuple(sorted(ids))) for key, ids in found.items()]


# --- The report ---------------------------------------------------------------------------------


def judged(label: str, entries: dict, sentences: list[cc.Sentence]
           ) -> tuple[dict[cc.Sentence, dict], list[str]]:
    """The judgment that applies to each sentence of a text, by the rule the coverage tool applies
    (text, then section, then occurrence), and the problem with each judgment that rule would
    refuse for this text. The coverage tool stops at the first refusal; a drift report lists them
    all, since each is work a repin to this text would need."""
    by_text: dict[str, list[cc.Sentence]] = {}
    for s in sentences:
        by_text.setdefault(s.text, []).append(s)
    out: dict[cc.Sentence, dict] = {}
    stale: list[str] = []
    for text, value in entries.items():
        for entry in cc._judgments(value) if text in by_text else ():
            try:
                s = cc._resolve_one(label, text, entry, by_text[text])
            except cc.CoverageError as e:
                stale.append(e.message)
                continue
            if s in out:
                stale.append(f"Two triage entries for {text!r} judge the occurrence on line "
                             f"{s.line}.")
            out[s] = entry
    return out, stale


def _describe(j: dict) -> str:
    words = [f"scope {j['scope']}",
             "security-bearing" if j["security"] else "not security-bearing"]
    out = ", ".join(words)
    for field in ("reason", "note"):
        if j.get(field):
            out += f"; {j[field]}"
    return out


def _where(s: cc.Sentence) -> str:
    heading = section_text(s)
    return f"line {s.line}, under {heading!r}" if heading else f"line {s.line}, before any heading"


def _quote(text: str) -> str:
    return f"> {text}"


def render(base: Text, compared: Text, drift: Drift, entries: dict,
           unresolved: list[Unresolved]) -> str:
    name, label = base.pin.name, base.pin.label
    old_sentences = ([o for o, _ in drift.unchanged] + [o for o, _ in drift.moved]
                     + [o for o, _, _ in drift.changed] + drift.removed)
    new_sentences = ([n for _, n in drift.unchanged] + [n for _, n in drift.moved]
                     + [n for _, n, _ in drift.changed] + drift.added)
    old_judged, _ = judged(label, entries, old_sentences)
    new_judged, stale = judged(label, entries, new_sentences)
    out = [f"# Drift of the {name} specification from {base.pin.tag} to {compared.pin.tag}", "",
           (f"Generated by `{COMMAND}`, which compares the keyword sentences of the text the suite "
           f"pins with another text of the same specification (this.i 28skqjhx). The compared "
           f"text is not pinned, so this report describes the commit below and is not "
           f"committed."), "",
           "| Text | Ref | Commit | SHA-256 |", "|---|---|---|---|",
           f"| pinned | {base.pin.tag} | `{base.pin.commit}` | `{base.pin.sha256}` |",
           (f"| compared | {compared.pin.tag} | `{compared.pin.commit}` | "
           f"`{compared.pin.sha256}` |"), "",
           "## Summary", "", "| Class | MUST | SHOULD | MAY | All |", "|---|---:|---:|---:|---:|"]
    classes = [("unchanged", [o for o, _ in drift.unchanged]), ("moved", [o for o, _ in drift.moved]),
               ("changed", [o for o, _, _ in drift.changed]), ("added", drift.added),
               ("removed", drift.removed)]
    for label, group in classes:
        counts = [sum(s.level == level for s in group) for level in cc.LEVELS]
        out.append(f"| {label} | {' | '.join(map(str, counts))} | {len(group)} |")
    # Obligations only, as the coverage report counts "obligations not yet assessed": a MAY
    # sentence is a permission, and the triage files judge it only when it states practice.
    def untriaged(group):
        return [s for s in group if s.level in OBLIGATIONS and s not in new_judged]

    total = untriaged(new_sentences)
    by_drift = untriaged([n for _, n, _ in drift.changed] + drift.added)
    out += ["", (f"{len(total)} obligations (MUST and SHOULD sentences) of the compared text "
                 f"have no triage, {len(by_drift)} of them changed or added by this drift.")]
    if not (drift.moved or drift.changed or drift.added or drift.removed):
        out += ["", "The two texts have the same keyword sentences."]
    if drift.changed:
        out += ["", "## Changed sentences"]
        for o, n, ratio in drift.changed:
            levels = o.level if o.level == n.level else f"{o.level} to {n.level}"
            out += ["", f"From {_where(o)} to {_where(n)}, {levels}, similarity {ratio:.2f}.", "",
                    _quote(o.text), "", _quote(n.text)]
            j = old_judged.get(o)
            if j:
                out += ["", f"Old triage, as a hint only: {_describe(j)}."]
    if drift.added:
        out += ["", "## Added sentences"]
        for s in drift.added:
            out += ["", f"At {_where(s)}, {s.level}:", "", _quote(s.text)]
    if drift.removed:
        out += ["", "## Removed sentences"]
        for s in drift.removed:
            j = old_judged.get(s)
            retired = f" The triage retired for the compared text: {_describe(j)}." if j else ""
            out += ["", f"From {_where(s)}, {s.level}.{retired}", "", _quote(s.text)]
    if drift.moved:
        out += ["", "## Moved sentences"]
        for o, n in drift.moved:
            value = entries.get(o.text)
            flag = ""
            if value is not None and any("section" in j for j in cc._judgments(value)):
                flag = " Its triage names a section, so it needs correcting."
            out += ["", f"From {_where(o)} to {_where(n)}.{flag}", "", _quote(o.text)]
    if stale:
        out += ["", "## Triage the compared text would refuse", "",
                ("The coverage tool would refuse each judgment below if the compared text were "
                 "pinned, so each needs correcting in the triage file as part of a repin.")]
        out += [f"\n- {problem}" for problem in stale]
    if unresolved:
        out += ["", "## Cited quotes that do not resolve", "",
                ("Each quote below is cited from the pinned text by the cases named. A case whose "
                "quote does not resolve stays in the pinned text's profile (this.i 7w5m4p36).")]
        for u in unresolved:
            where = f" under {u.section!r}" if u.section else ""
            out += ["", (f"Cited as {u.cited_as}{where}: {u.problem}. Cases: "
                        f"{', '.join(u.cases)}."), "", _quote(u.quote)]
    return "\n".join(out) + "\n"


# --- Where the compared text comes from ---------------------------------------------------------


def _git(argv: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, check=False, capture_output=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DriftError(f"git could not be run ({e}). Check that git is installed and retry.",
                         E_GIT) from None


def _refs(output: bytes) -> list[tuple[str, str]]:
    # A ref name git prints need not be UTF-8; one that is not cannot equal a ref asked for.
    return [tuple(line.split("\t", 1)) for line in output.decode("utf-8", "replace").splitlines()
            if "\t" in line]


def _checked_ref(ref: str) -> str:
    """A full commit id in lower case, or the ref as given; a ref that git would read as an
    option is refused."""
    if ref.startswith("-") or not ref.strip():
        raise DriftError(f"{ref!r} is not a branch, tag or commit id.", E_REF)
    return ref.lower() if _COMMIT.fullmatch(ref.lower()) else ref


def _candidates(ref: str) -> list[str]:
    """The ref names a bare name could mean, as the remote resolution reads it: a branch or a tag
    of exactly that name. A ref given in full means only itself."""
    return [ref] if ref.startswith("refs/") else [f"refs/heads/{ref}", f"refs/tags/{ref}"]


def resolve_remote(repo: str, ref: str) -> str:
    """The commit ``ref`` names in ``repo``: a full commit id as it is, else the commit of the
    branch or tag of exactly that name (the tagged commit for an annotated tag). A short commit
    id is not resolved, because ls-remote lists refs, not commits."""
    ref = _checked_ref(ref)
    if _COMMIT.fullmatch(ref):
        return ref
    names = _candidates(ref)
    # Each name is asked for with its peeled form too: an exact pattern for an annotated tag
    # returns only the tag object unless the peeled name is asked for as well.
    proc = _git(["git", "ls-remote", repo, *names, *(f"{n}^{{}}" for n in names)])
    if proc.returncode != 0:
        raise DriftError(f"git ls-remote {repo} {ref} failed. Retry when the network is "
                         f"available.", E_GIT)
    refs = {name: sha for sha, name in _refs(proc.stdout)}
    found = {n: refs.get(f"{n}^{{}}") or refs[n] for n in names if n in refs}
    if len(found) > 1:
        raise DriftError(f"{ref} names both a branch and a tag in {repo}. Give refs/heads/{ref} "
                         f"or refs/tags/{ref} instead.", E_REF_AMBIGUOUS)
    if not found:
        raise DriftError(f"{ref} names no branch or tag in {repo}. A commit must be given by "
                         f"its full 40-character id.", E_REF)
    return next(iter(found.values()))


def _decoded(data: bytes, origin: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise DriftError(f"The text from {origin} is not UTF-8.", E_TEXT) from None


def _record(pin: spec_source.Pin, ref: str, commit: str, data: bytes, origin: str) -> Text:
    text = _decoded(spec_source._bounded(data, origin), origin)
    return Text(dataclasses.replace(pin, tag=ref, commit=commit,
                                    sha256=spec_source.sha256(text)), text)


def remote_text(pin: spec_source.Pin, ref: str) -> Text:
    commit = resolve_remote(pin.repo, ref)
    url = dataclasses.replace(pin, commit=commit).raw_url
    try:
        with urllib.request.urlopen(url, timeout=spec_source.FETCH_TIMEOUT_SECONDS) as response:
            data = response.read(spec_source.MAX_SPEC_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise spec_source.SpecUnavailable(
                spec_source.E_FETCH, f"The {pin.name} text at {ref} could not be fetched from "
                                     f"{url} ({e}). Retry later.") from None
        # A spec can move its text to other files (~4whm). A commit id given directly was not
        # looked up, so the commit itself may not exist.
        unknown = " or there is no such commit" if commit == ref.lower() else ""
        raise DriftError(f"There is no {pin.file} at {ref} ({commit}) in {pin.repo}{unknown}. "
                         f"The specification may keep its text in other files at that commit; "
                         f"compare a local clone with --repo-dir after checking.",
                         E_NO_FILE) from None
    except (urllib.error.URLError, OSError) as e:
        raise spec_source.SpecUnavailable(
            spec_source.E_FETCH, f"The {pin.name} text at {ref} could not be fetched from {url} "
                                 f"({e}). Retry when the network is available.") from None
    return _record(pin, ref, commit, data, url)


def local_text(pin: spec_source.Pin, ref: str, repo_dir: pathlib.Path) -> Text:
    where = str(repo_dir)
    ref = _checked_ref(ref)
    if not _COMMIT.fullmatch(ref):
        # git would pick one of a branch and a tag of the same name by its own precedence; the
        # remote resolution refuses that, and so does this.
        listed = _git(["git", "-C", where, "for-each-ref", "--format=%(refname)",
                       *_candidates(ref)])
        if listed.returncode != 0:
            raise DriftError(f"git could not list the refs of the clone at {where}.", E_GIT)
        if len(set(_candidates(ref)) & set(listed.stdout.decode("utf-8", "replace").split())) > 1:
            raise DriftError(f"{ref} names both a branch and a tag in the clone at {where}. Give "
                             f"refs/heads/{ref} or refs/tags/{ref} instead.", E_REF_AMBIGUOUS)
    proc = _git(["git", "-C", where, "rev-parse", "--verify", "--quiet", "--end-of-options",
                 f"{ref}^{{commit}}"])
    if proc.returncode != 0:
        raise DriftError(f"{ref} names no commit in the clone at {where}.", E_REF)
    commit = proc.stdout.decode().strip()
    blob = f"{commit}:{pin.file}"
    # Sized first, so that git show never reads a blob larger than a spec text may be.
    size = _git(["git", "-C", where, "cat-file", "-s", blob])
    if size.returncode != 0:
        raise DriftError(f"There is no {pin.file} at {ref} ({commit}) in the clone at {where}.",
                         E_NO_FILE)
    if int(size.stdout) > spec_source.MAX_SPEC_BYTES:
        raise spec_source.SpecUnavailable(
            spec_source.E_OVERSIZE, f"The specification text from {where}@{blob} is larger than "
                                    f"{spec_source.MAX_SPEC_BYTES} bytes and was not used.")
    shown = _git(["git", "-C", where, "show", blob])
    if shown.returncode != 0:
        raise DriftError(f"git could not show {pin.file} at {commit} in {where}.", E_GIT)
    return _record(pin, ref, commit, shown.stdout, f"{where}@{commit}")


def load_pinned(pin: spec_source.Pin) -> str:
    return spec_source.load_spec(pin=pin)


# --- Release tags -------------------------------------------------------------------------------


def _version(tag: str) -> tuple[int, ...] | None:
    """A release tag's version, with trailing zeros dropped so that v1.0 and v1.0.0 are equal.
    A tag with anything after the numbers, such as a release candidate, is not a release."""
    m = _VERSION.fullmatch(tag)
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def newer_tags(pin: spec_source.Pin) -> list[tuple[str, str]]:
    """Each version tag of the pin's repository that sorts after the pinned tag, with the commit
    it tags, in version order. A pin whose tag is not a version is refused, because no tag can be
    said to come after it."""
    pinned = _version(pin.tag)
    if pinned is None:
        raise DriftError(f"The {pin.name} pin's tag {pin.tag} is not a release version, so no "
                         f"tag can be said to come after it.", E_PIN_TAG)
    proc = _git(["git", "ls-remote", "--tags", pin.repo])
    if proc.returncode != 0:
        raise DriftError(f"git ls-remote --tags {pin.repo} failed. Retry when the network is "
                         f"available.", E_GIT)
    tags: dict[str, str] = {}
    for sha, name in _refs(proc.stdout):
        name = name.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            tags[name[:-3]] = sha
        else:
            tags.setdefault(name, sha)
    newer = [(name, sha) for name, sha in tags.items()
             if (v := _version(name)) is not None and v > pinned]
    return sorted(newer, key=lambda t: _version(t[0]))


# --- The command line ---------------------------------------------------------------------------


def _tags() -> int:
    status = 0
    for pin in pins().values():
        newer = newer_tags(pin)
        if not newer:
            print(f"{pin.name}: no release tag after {pin.tag}")
        for tag, sha in newer:
            print(f"{pin.name}: {tag} ({sha}) is after the pinned {pin.tag}")
            status = 1
    return status


def _diff(args) -> int:
    pin = pins()[args.spec]
    compared = (local_text(pin, args.ref, args.repo_dir) if args.repo_dir
                else remote_text(pin, args.ref))
    base = Text(pin, load_pinned(pin))
    drift = classify(cc.keyword_sentences(base.text), cc.keyword_sentences(compared.text))
    unresolved = unresolved_quotes(cc.load_cases(ROOT), args.spec, pin.commit, compared.text)
    report = render(base, compared, drift, cc.load_triage(ROOT, args.spec), unresolved)
    if args.out is None:
        sys.stdout.write(report)
        return 0
    try:
        args.out.write_text(report, encoding="utf-8")
    except OSError as e:
        print(f"{E_OUT}: The report could not be written to {args.out} ({e}).", file=sys.stderr)
        return 4
    print(f"Wrote {args.out}.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tags", help="list release tags after each pin")
    diff = sub.add_parser("diff", help="compare the pinned text with another")
    diff.add_argument("--spec", choices=sorted(pins()), required=True)
    diff.add_argument("--ref", required=True, help="a branch, tag or commit id")
    diff.add_argument("--repo-dir", type=pathlib.Path, help="a local clone to read REF from")
    diff.add_argument("--out", type=pathlib.Path, help="write the report here")
    args = parser.parse_args(argv)
    try:
        return _tags() if args.command == "tags" else _diff(args)
    except spec_source.SpecUnavailable as e:
        print(str(e), file=sys.stderr)
        return 2
    except GeneratorError as e:
        print(str(e), file=sys.stderr)
        return 2 if e.code.endswith(".r") else 3
