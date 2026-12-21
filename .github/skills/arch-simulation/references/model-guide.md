# Architecture model and pattern guide

## Contract (version 1)

The assistant authors JSON from evidence. The renderer validates it, safely embeds
it in the template and creates standalone HTML. It does not interpret images.
All displayed prose is plain text, never executable markup or Markdown.

| Field | Contract |
|---|---|
| `version` | `1` |
| `title`, `description` | Nonempty strings |
| `sources` | Nonempty array of `{ id, label, location }`; location is plain text, ideally a project-relative path plus section/line, or diagram label |
| `assumptions`, `limitations` | Arrays of nonempty strings, required even if empty |
| `groups` | Nonempty array of `{ id, label }`, displayed top to bottom |
| `nodes` | Nonempty array of `{ id, label, kind, group, column, detail, basis, evidence, notes? }` |
| `edges` | Array of `{ id, from, to, label, kind, detail, basis, evidence, notes? }` |
| `scenarios` | Nonempty array of `{ id, label, description, expectation, basis, evidence, notes?, steps }` |

IDs match `[a-z][a-z0-9-]{0,63}` and are unique within each collection.
References must exist. `column` is an integer from 0 to 19. Group/column pairs
must be unique. Group order is explicit; it does not imply execution order.
Limits: 40 groups, 200 nodes, 500 edges, 40 scenarios and 200 frames per scenario.
Split larger diagrams into linked overview/detail deliverables, disclosing scope.

`basis` is `observed`, `inferred` or `illustrative`. `evidence` is an array of
source IDs, nonempty for observed entities. Inferred/illustrative entities require
nonempty `notes` to explain the uncertainty. Evidence can ground part of an
illustrative scenario without proving its injected fault actually happened.
Observed source code is not an assertion about deployed infrastructure.

Node kinds: `user`, `service`, `gateway`, `identity`, `store`, `queue`, `compute`,
`external`, `observe`, `edge`. These are presentation roles, not provider products.
Use actual provider/product names in labels when evidence names them.

Edge kinds: `request`, `event`, `data`, `identity`, `control`.
An edge is directed, including a self-loop where explicitly useful. Request and
response edges are distinct; a stream can repeat an edge in multiple frames.

### Frame contract

```json
{
  "title": "Publish the accepted order",
  "detail": "A synthetic event becomes available to both subscribers.",
  "edges": ["api-broker"],
  "focus": ["broker"],
  "status": "running",
  "durationMs": 900,
  "checks": [{ "label": "Schema accepted (modeled)", "pass": true }],
  "payload": { "orderId": "demo-order-001", "event": "OrderAccepted" }
}
```

- `title`, `detail`, `status`, `durationMs` are required.
- `edges` and `focus` default to empty arrays; at least one must be nonempty.
  Every listed edge in a frame is active concurrently. List only real modeled
  connections; do not synthesize transitive hops.
- `status`: `running`, `warning`, `success`, `failure`, `blocked`.
- `durationMs`: integer, 100-60000. This controls illustration timing, **not**
  network latency or throughput. Speed changes playback only, not modeled time.
- `checks` is optional, defaults to `[]`; `pass` is strictly boolean. A false
  check requires `warning`, `failure` or `blocked`, never a green success.
- `payload` is optional, any JSON value. Label all payloads synthetic.
- The final frame is terminal: `success`, `failure` or `blocked`. Earlier frames
  must not be terminal. `warning` can represent a recoverable attempt; the
  following frame explicitly retries or takes another supported action.
- Scenarios inherit evidence/basis for frames. Split scenarios if their evidence
  or operation differs significantly.

Use `examples/order-platform.json` as a complete authoring reference. It combines
synchronous ingress, persistence, async fan-out, a blocked request and bounded
retry. Its scenarios and values are illustrative, not claims about a real app.

## Architecture coverage playbook

Use only patterns justified by the input. Failure ideas below are teaching
suggestions, not permission to invent implementation details as facts.

| Family | Model explicitly | Useful scenario contrasts |
|---|---|---|
| Monolith / layered / web | UI, API/controller, business module, persistence, response | Valid operation vs validation/domain conflict; local call is `focus`, not fake HTTP |
| Microservices / service mesh | Ingress, service contracts, independent stores, discovery/mesh only if present | Dependency timeout vs documented circuit breaker/fallback |
| Async events / pub-sub | Producer, broker/topic, consumers, acknowledgment, correlation | Fan-out concurrently; duplicate delivery/idempotency; bounded retry or actual DLQ |
| Saga / workflow | Orchestrator or choreography, steps, state, compensations | Partial failure vs documented compensation; never call compensation an ACID rollback |
| Batch / ETL / lakehouse | Ingest, raw/curated stores, transformations, lineage | Valid batch vs schema rejection/quarantine; synthetic row counts |
| Streaming | Partitions, checkpoints, windows, late events, sink | Restart/replay vs watermark behavior; do not imply global ordering across partitions |
| RAG / search | Ingest/index flow separately from query/retrieval/generation | Grounded answer vs empty retrieval; labels distinguish vectors and source documents |
| Agents / MCP / AI tools | Planner/model, tool contract, executor, approval/check boundary | Allowed read vs denied tool action; reasoning is narrated, never a real model call |
| Identity / zero trust | Actor, issuer, audience, delegated/app identity, actual policy boundary | Wrong audience, missing consent, scope or role; consent != authorization |
| Network / hybrid | Client, DNS/proxy/LB, firewall, VPN/private link, endpoints | Unreachable route vs authorization denial; private networking is not identity |
| IoT / edge | Device, gateway, local processing, transport, cloud ingestion | Disconnection/buffer/reconnect only if supported; never operate a physical device |
| Multi-region / DR | Regions, replication direction, traffic policy, consistency | Failover or stale read, with explicitly assumed RPO/RTO, not guaranteed metrics |
| Multi-tenant SaaS | Tenant routing, isolation, shared/dedicated state, enforcement | Tenant mismatch blocked before data access; use synthetic tenants only |
| CI/CD / supply chain | Source, build, tests, artifact, approval, deployment stages | Failed check prevents release; simulated promotion never deploys |
| Serverless / scheduled | Trigger, function/job, state, output, retry semantics | Trigger success vs poison message/throttle; do not invent concurrency limits |
| HPC / compute / media | Scheduler, workers, shared input/output, aggregation | Parallel workers, failed shard and supported rerun; modeled durations only |

## Fidelity checklist

- Identify the initiating actor and operation; include result/ack only if known.
- Do not infer identity or trust from component color or proximity in a drawing.
- Keep control, data and identity planes distinct. A logical dependency is not
  necessarily a request. Label protocols only when supported by evidence.
- Distinguish intended architecture from current implementation and deployment.
- Explain omitted plumbing (DNS, TLS handshake, discovery, polling, streaming)
  instead of implying a complete protocol emulator.
- Use synthetic fixtures; no real IDs, secrets, customer information or logs.
- Never infer cost, capacity, availability, actual consumption or performance from
  animation timing. No benchmarking, load generation or production claims.

## Layout and extension

Start with 3-6 columns and 2-5 lanes; keep labels short and details in the inspector.
Parallel services can share a column in separate lanes. Put return/control paths
on their own labeled edges. Dense cross-links may require additional columns or
separate scenario-specific views. The lane rectangles indicate author-defined
grouping; label them accurately instead of implying security isolation.

Versioned extensions must update validation, the template, this contract, example
and tests together. Keep the output self-contained and network-free.
