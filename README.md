# keri-conformance-suite

[![CI](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/ci.yml)
[![CodeQL](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/codeql.yml/badge.svg)](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/codeql.yml)
[![Pages](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/pages.yml/badge.svg)](https://github.com/keri-foundation/keri-conformance-suite/actions/workflows/pages.yml)

A conformance suite for implementations of [CESR](https://github.com/trustoverip/kswg-cesr-specification), [KERI](https://github.com/trustoverip/kswg-keri-specification), [ACDC](https://github.com/trustoverip/kswg-acdc-specification) and [IPEX](https://trustoverip.github.io/kswg-acdc-specification/#issuance-and-presentation-exchange-ipex). See the [published results](https://keri-foundation.github.io/keri-conformance-suite/results/).

Each test case is a fixed input together with assertions that do not depend on any implementation: for CESR, the decoded structure or a rejection; for KERI, what a validator does with each message (accepts it, holds it pending, rejects it, records it as duplicitous) and the resulting key state; for ACDC, whether a credential bundle is valid, revoked, invalid or incomplete; for IPEX, whether each exchange message is well-formed, signed and correctly referenced. Every assertion cites the specification clause it tests. An implementation shows conformance by running the cases through a small adapter and satisfying every MUST assertion.

**Status: pre-release.** The case format, the adapter protocol and the first cases are being designed now.

## Who this is for

**If you maintain an implementation** and want to show it conforms, you will write an adapter: a small program that lets the runner drive your implementation. Start with [`docs/adapter-protocol.md`](docs/adapter-protocol.md). The runner's `run` and `check-adapter` commands and the first cases are still being built, so there is not yet a conformance run to point an adapter at.

**If you want to work on the suite itself** — the runner, the case generators, the documents — the runner is a Python package with no runtime dependencies, managed with [uv](https://docs.astral.sh/uv/):

```sh
uv sync --dev
uv run pytest
uv run kcs --version
```

## Results and documentation

Each of the [published conformance results](https://keri-foundation.github.io/keri-conformance-suite/results/) is labelled as either run by the suite's maintainer from an adapter in this repository or submitted by an implementation's maintainer; [`docs/reading-a-result.md`](docs/reading-a-result.md) explains the difference, and [`docs/publishing-results.md`](docs/publishing-results.md) how to submit one.

## Documents

- [`docs/design.md`](docs/design.md) — principles, verdicts, case format, versioning and CI.
- [`docs/adapter-protocol.md`](docs/adapter-protocol.md) — how an adapter talks to the runner.
- [`docs/reading-a-result.md`](docs/reading-a-result.md) and [`docs/verdicts.md`](docs/verdicts.md) — what a published result says and what its verdict means.
- [`docs/publishing-results.md`](docs/publishing-results.md) — how results are produced and submitted, and how to build the site locally.

## License

Apache-2.0, for the code and the test vectors alike, so implementations can copy vectors into their own test trees. See [`LICENSE`](LICENSE).
