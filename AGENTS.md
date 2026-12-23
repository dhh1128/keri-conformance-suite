## This repository

`keri-conformance-suite` is a conformance suite for implementations of CESR, KERI, ACDC and IPEX: fixed test cases with implementation-neutral expected verdicts, a runner, and adapters that connect implementations to the runner. It belongs to the KERI Foundation.

Rules specific to this repo, on top of the standards below:

- **Cases are generated, never hand-edited.** Fixtures under `cases/` come from scenario files and generators; CI regenerates them and fails on any difference. Never edit a fixture or an expected verdict to make an implementation pass.
- **A published case's expected verdict never changes.** Correcting one means a new case id and a deprecated old one.
- **Every case cites a normative spec clause.** Behavior only an implementation defines goes into a labeled non-normative profile, not into conformance cases.
- **Work on an adapter's code never touches `cases/`, and work on cases never touches adapter code.** Keeping those disjoint is how a mismatch gets reported instead of papered over. The one exception is a shipped adapter's committed results (`results/<implementation>/<version>/<profile>.json`, labeled `maintainer-run`) and the generated results table in its README: they record what a run produced, and they change in the same pull request as the cases, profiles, runner, protocol or adapter that moved them.
- **CI never runs an adapter against the suite, so the results gate is local.** Before merging any change that could move a shipped adapter's results, install the toolchains the adapters' READMEs name and run `uv run python scripts/reproduce-results check`, which builds each adapter from its lockfile and reruns it. If it reports a difference, commit the change, run `uv run python scripts/reproduce-results refresh` (it refuses a working tree with other changes, so the suite commit a result names is the code that ran), and commit the refreshed results with a message saying what moved and why. A case added to a prerequisite profile reaches every profile layered on it, so pass `--stale` to refresh every build whose committed result the change made unpublishable. When a merge conflicts in `results/`, keep either side, commit the merge, and refresh the builds whose results conflicted, with `--stale`. Never edit a result or a README results table by hand. `docs/design.md` (Continuous integration) has the detail.
- **The spec text is the authority.** Where keripy's output contradicts the spec, the case is marked `disputed`; it is not resolved here.
- **Enable the embargo guard in every clone:** `git config core.hooksPath .githooks`. Its pre-push hook (`tools/embargo_guard.py`) refuses a push whose added lines or commit messages mention anything on the embargo list. A maintainer who holds the list names it with `git config kcs.embargoPatterns <path>` or the `KCS_EMBARGO_PATTERNS` environment variable; a list named that way and missing refuses the push. With nothing configured the guard looks for `.git/info/embargo-patterns.txt`, and without it warns and lets the push through. `docs/design.md` (Security) has the detail.
- **This repo is public.** Review-panel output never lands in this tree; it goes to a private archive.
- **Prose under `docs/` stands on its own.** The suite now belongs to the KERI Foundation, and it keeps `this.i` and the `tick` ledger. Not every maintainer will use them, so everything a future maintainer needs must also be stated in plain prose under `docs/`; `this.i` may record why, but it must never be the only place a rule lives.

## Engineering standards

This repository was developed at Bakobo and donated to the KERI Foundation. It keeps the engineering practices it was built under, and this section states them in full. Some rules were first written down in Bakobo's internal standards, which are not public; the rule as stated here is the whole of what applies.

- **Intent-first** development and **strict TDD at 100% branch coverage of new code**: see the sections below. A new `this.i` node's id is a `nid:`, 8 digit-first bech32 characters minted by `i id` or `i add` and never typed or generated any other way; a legacy `id:` (base32, hand-made, older) is grandfathered and never rewritten.
- **Fail closed.** Untrusted input never carries authority; when something can't be checked, the effect does not land.
- **High-quality errors.** Every error carries a stable symbolic code, says whether retrying could help (permanent vs. transient), and reads as complete, plain sentences, never "something went wrong."
- **Error codes are named, not invented.** A code is `<sorter>.<descriptor>[.<sub>].<disposition>` (`e.state.conflict.r`, `w.feature.deprecated.f`), classified by what the *obstacle* was rather than by which component raised it, with retryability in the trailing token so a caller can prefix-match a whole branch of meaning. Codes are unique within the repository and declared as module-scope literals. Declarative configuration is in scope and carries its code as a literal prefix on the message, `"<code>: <sentence>"`; test-assertion messages are the one exclusion.
- **Repo layout.** Architecture and developer docs live in `docs/`; the root holds only repo-level files (`README`, `LICENSE`, `CONTRIBUTING`), the instruction and config files, build manifests, and `this.i` as the source of truth. Don't leave `design.md` loose at the root.
- **Terminology.** Where a word is doing the work of a KERI, ACDC or CESR concept, use the term those specifications define, and don't let a general word masquerade as a formal term. Look a term up before relying on it; ordinary English doing ordinary work needs no definition.
- **No security reviews in the tree.** This repository is public, and a security review is a map of a running system's weak points. Review output does not get committed here; open findings become ticks whose titles say where to look, not how it breaks.
- **Input is bounded before it is trusted.** Size, then shape, then meaning, each only trustworthy if the one before it ran. Nothing crosses a boundary unbounded, every input kind enters through a named door, and the set of doors is kept complete by a test rather than by memory.
- **Tasks and tech debt in `tick`**: see the tick stanza below, not an external tracker.

## Intent methodology

This repository develops intent-first. Its source of truth for design decisions is `this.i` (the intent tree) at the repository root; code and `docs/` are derived from it. Record each consequential decision in `this.i` **first**, in its own commit, **before** the code commit it justifies. A decision's `why` has to be specific enough that a reader could reply "I disagree because ___"; a `why` nobody could disagree with explains nothing. Everything a maintainer needs must also be stated in plain prose under `docs/`, so `this.i` may record why a rule exists but is never the only place the rule lives.

## Testing and CI

Follow strict TDD: for each requirement, write failing tests that capture the happy path and the unhappy paths, run them and observe them fail, then implement until they pass. Never commit without proving the whole suite passes. New code needs 100% branch coverage, and CI enforces it.

- Set up and test: `uv sync --dev && uv run pytest` (the coverage gate is in `pyproject.toml`).
- Lint: `uv run ruff check .`
- CI is `.github/workflows/ci.yml` (required check: `test`) plus CodeQL. Pin every action by full commit SHA with the version in a trailing comment, and use node24-runtime versions; verify with `curl -sL https://raw.githubusercontent.com/<org>/<action>/<sha>/action.yml | grep using:`.

<!-- >>> tick stanza >>> (managed by `tick init`) -->

## Task tracking: `tick`

This repo tracks tasks, tech debt, and ideas in a local [`tick`](https://github.com/dhh1128/tick)
ledger (an orphan `tick` branch; the `tick` CLI is the interface). Reads are plain
files — do **not** use an external API for task tracking.

- **First, if a `tick` command says the repo isn't initialized**, run `tick init`
  once to connect this clone to the ledger — it adopts the existing remote ledger
  if a colleague already set one up, or creates a new one otherwise.
- **A tick mark is the sigil `~` immediately followed by a digit-first 4-char
  base32 id** (the id part looks like `4mz3`, so the full mark is that id with a
  leading `~`). It pins a tick to a code location.
- **Before editing a file**, grep it for marks and read what they reference:
  `rg '~[2-7][a-z2-7]{3}\b' <file>` then `tick show <id>`. A mark means recorded
  context exists for that spot — read it first.
- **Search** existing ticks with `tick grep <text>`; **list** with `tick ls`.
- **Capture** new work with `tick add "<title>"` and place the printed mark
  (`~` + the new id) at the relevant code spot.
- When your change **resolves** a tick, run `tick off <id>` and **delete the
  mark(s)** it reports still in the code.

<!-- <<< tick stanza <<< -->
