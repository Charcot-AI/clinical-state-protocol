<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charcot-horizontal-white.svg">
    <img src="docs/assets/charcot-horizontal-violet.svg" width="240" alt="Charcot">
  </picture>
</p>

# Contributing

The Clinical State Protocol is a small protocol. Changes should keep it that way.

## Setup

Install [uv](https://docs.astral.sh/uv/) and prepare the project:

```sh
uv sync
```

Optionally, run the same checks before each commit:

```sh
uvx pre-commit install
```

## Standards

- Keep `src/csp/` on the Python standard library. Integrations stay behind optional extras.
- A change to the contract updates `docs/contract.md`, the schemas, and the conformance cases together.
- Use synthetic data only. Never include personal or health information.
- Write short text. Comment only to explain a non-obvious intent.
- Prefer a few parametrized tests through the public API.

## Before you open a pull request

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

CI runs these on Python 3.10 to 3.14 with the `examples` group installed, and runs `tests/test_fhir_integration.py` against a disposable HAPI FHIR R5 server.

Add a line under `Unreleased` in [CHANGELOG.md](CHANGELOG.md) when the change is visible to users.

By contributing, you agree that your work is licensed under [Apache-2.0](LICENSE) and that you follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report vulnerabilities as described in [SECURITY.md](SECURITY.md).
