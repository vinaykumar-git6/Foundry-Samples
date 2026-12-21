# arch-simulation provenance

Keep this notice with the entire skill when moving it between workspaces.
This notice records provenance; it does not grant a license or relicense source.

## Theme adaptation

- Upstream: [Foundry-Samples OBO playground](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/simulation/playground.html)
- Pinned commit: `ca0d1e36ee92716a5680296f3dbee9bc8a464a93`
- Material: light/dark `--cp-*` CSS tokens and typography convention.
- Ownership/license: existing repository contributors retain ownership; no
  separate repository-level license grant is asserted here. Check applicable
  source permissions before redistribution.
- Adapted file: [assets/playground.html](assets/playground.html).
- Consumer: [arch-simulation](SKILL.md), through [scripts/render.mjs](scripts/render.mjs).
- Sync rule: review the pinned source when intentionally updating shared visual
  conventions. Never import its Azure-specific behavior into the generic engine.

## Pattern inspiration

| Source | Adaptation | Referenced on | License / ownership | Consumer | Refresh rule |
|---|---|---|---|---|---|
| [OBO playground](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/simulation/playground.html) | Scenario selection, animated hops, trace, inspector and offline disclosure; no OBO model copied | 2026-12-17 | Original repository contributors | Generic playground | Review when changing the teaching interaction |
| [Azure AI Gateway Labs - Lab 00](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/) ([repository](https://github.com/Azure/aigateway)) | Upstream conceptual inspiration via the OBO playground; no code, artwork or prose copied | 2026-12-17 | Microsoft / Azure project; conceptual inspiration only | Generic playground | Revisit teaching patterns only; user evidence governs modeled behavior |

The generic JSON model, validator, layout and playback implementation are new.
