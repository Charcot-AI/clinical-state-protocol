<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charcot-horizontal-white.svg">
    <img src="docs/assets/charcot-horizontal-violet.svg" width="320" alt="Charcot">
  </picture>
</p>

# Clinical State Protocol

A lab collects a sample at 09:00. An agent makes a decision at 10:00. The lab releases the result at 11:00. If the order was already visible at 10:00, a replay can include it. The result stays out.

The Clinical State Protocol (CSP) defines what clinical evidence an agent can receive for a decision at a given time. It uses [FHIR R5](https://hl7.org/fhir/R5/) for clinical facts and adds a request, a snapshot, and a receipt around them.

<p align="center">
  <a href="docs/replay.md">Walk through the replay</a> ·
  <a href="docs/contract.md">Read the contract overview</a> ·
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache-2.0"></a>
</p>

## What the protocol delivers

| Part | What it does |
| --- | --- |
| `Request` | Sets the decision cutoff, purpose of use, and projection: which fields and format the caller is asking for. |
| `Snapshot` | Contains the authorized versions that were available at the cutoff. |
| `Receipt` | Records which versions were included and the hashes needed to compare the evidence and the delivered bytes. |

## Project status

The repository is in early development. The JSON Schemas and synthetic lab example are the first implementation work. A resolver, FHIR history and MCP adapters, and cross-implementation tests are planned.

## License

[Apache-2.0](LICENSE).
