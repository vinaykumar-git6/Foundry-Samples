# Attribution and provenance

## Architecture simulation skill

### In-repository theme adaptation

- Source: [OBO request playground](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/simulation/playground.html)
- Pinned commit: `ca0d1e36ee92716a5680296f3dbee9bc8a464a93`
- Material: light/dark `--cp-*` theme tokens and typography convention. The generic
  model, validator, layout, playback engine and template implementation are new.
- Ownership/license: existing repository contributors retain ownership of the
  source. No separate repository-level license grant is asserted by this notice.
  This notice does not relicense the source or grant third-party redistribution rights.
- Adapted path: [.github/skills/arch-simulation/assets/playground.html](.github/skills/arch-simulation/assets/playground.html)
- Consumer: [.github/skills/arch-simulation/SKILL.md](.github/skills/arch-simulation/SKILL.md)
- Refresh rule: review the pinned source when intentionally updating shared visual
  conventions; do not import its Azure-specific behavior into the generic engine.

## Pattern inspiration

| Source | Adaptation | Referenced on | License / ownership | Consumer | Refresh rule |
|---|---|---|---|---|---|
| [OBO playground](obo-poc-sa/simulation/playground.html) ([pinned source](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/simulation/playground.html)) | Scenario selection, animated request hops, trace, component inspection, offline disclosure and accessible controls; no domain-specific OBO model copied | 2026-12-17 | Same repository; existing contributors retain ownership | arch-simulation skill and template | Review when changing the teaching interaction; preserve general architecture support |
| [Azure AI Gateway Labs - Lab 00](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/) ([repository](https://github.com/Azure/aigateway)) | Original upstream conceptual inspiration, via the OBO playground; no upstream code, artwork or prose copied | 2026-12-17 | Microsoft / Azure project; conceptual inspiration only | arch-simulation skill | Revisit teaching patterns only; the user's architecture evidence governs modeled behavior |

Existing sample-level notices remain authoritative for their respective samples.
