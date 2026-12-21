# arch-simulation

A reusable Copilot skill for turning architecture diagrams or project evidence
into colorful, offline, interactive HTML playgrounds. Cloud/provider/framework
neutral; no package installation, service access or deployment required.

## Use in Copilot

This folder is installed at the workspace skill location,
`.github/skills/arch-simulation/`. Start a new chat or reload skill discovery if
it is not listed yet. Ask, for example:

> Use arch-simulation to create a colorful offline simulation for the project in
> `obo-poc-sa`, using its architecture document and implementation. Preserve the
> existing playground and include success, rejection and recovery/alternate flows.

> Use arch-simulation on the attached diagram. Keep assumptions visible and show
> parallel event flows, a synthetic payload inspector and a failure scenario.

Diagrams are interpreted by the assistant, not a universal diagram parser.
The assistant writes a normalized JSON model and renders it using bundled code.
See [SKILL.md](SKILL.md) for the full evidence and verification workflow.

To reuse elsewhere, copy the **entire** `arch-simulation` folder into that
repository's `.github/skills/`, preserving notices. Do not copy just SKILL.md.

## Try the bundled example

From the repository root, using Node.js 18+:

```powershell
node ".github\skills\arch-simulation\scripts\render.mjs" --model ".github\skills\arch-simulation\examples\order-platform.json" --check
node ".github\skills\arch-simulation\scripts\render.mjs" --model ".github\skills\arch-simulation\examples\order-platform.json" --out "simulation\architecture-playground.html"
Start-Process ".\simulation\architecture-playground.html"
```

The generated file opens directly, including offline. The editable source stays
in JSON. To replace an existing HTML output, review its path and add `--force`.
Rendering refuses accidental replacement and never modifies the input model.

### Included experience

- Directed, labeled architecture lanes and semantic request/event/data/identity colors
- Concurrent animated hops, local actions, failure stops and bounded retry frames
- Play/pause/resume/replay, step navigation, reset, speed and zoom/fit
- Component responsibility/evidence inspector, synthetic payloads and modeled checks
- Scenario expectations, jumpable trace, honest modeled counters and JSON export
- Light/dark theme, keyboard controls, responsive layout and reduced motion
- No CDN, external fonts, telemetry, real tokens or backend

An animation is not a live system test. Source evidence, assumptions and
limitations remain visible. Arbitrary code/protocol execution, automatic image
parsing, production capacity calculations and real infrastructure changes are
intentionally out of scope.

## Maintain and verify

```powershell
node --test ".github\skills\arch-simulation\scripts\render.test.mjs"
```

The [model guide](references/model-guide.md) defines supported fields and
architecture families. Add new capabilities to the shared contract, renderer,
template and focused tests together. Browser-check generated output as specified
in the skill; Node tests do not prove visual behavior.

## Built On + Thanks

- [OBO playground](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/simulation/playground.html) and its
  [notice](https://github.com/vinaykumar-git6/Foundry-Samples/blob/ca0d1e36ee92716a5680296f3dbee9bc8a464a93/obo-poc-sa/NOTICE.md): in-workspace interaction inspiration;
  theme tokens adapted from the pinned source listed in the bundled NOTICE.
- [Azure AI Gateway Labs, Lab 00](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/):
  upstream scenario/request-hop teaching inspiration, via the OBO playground.

Full provenance and refresh rules: [bundled NOTICE](NOTICE.md).
