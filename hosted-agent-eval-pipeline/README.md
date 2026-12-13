# hosted-agent-eval-pipeline (POC)

Minimal Foundry evaluation pipeline for a **Microsoft Agent Framework** weather agent that runs as a
**hosted agent on the local PC** (Responses protocol on `http://localhost:8088`).

```
eval/dataset.jsonl ──► local hosted agent (main.py :8088) ──► eval/agent_outputs.jsonl
                                                                   │ upload as Foundry dataset
                                                                   ▼
                                        Foundry project (<foundry-project>)
                                        built-in evaluators (judge = gpt-5.2)
                                                                   │
                                                                   ▼
                                        report URL in Foundry portal + eval/eval_results_*.json
```

## Files

| File | Purpose |
|------|---------|
| `main.py` | Weather agent (Agent Framework `Agent` + `get_weather` tool, deterministic mock data) served by `ResponsesHostServer` |
| `eval/dataset.jsonl` | 6 test queries (happy path, multi-city, unknown city, off-topic) |
| `eval/run_eval.py` | Pipeline: call local agent → convert to evaluator format → upload → run Foundry eval → save results |
| `.env.example` | Project endpoint + model deployment names. Copy to `.env` (gitignored) and fill in |
| `requirements.txt` | Python dependencies |

## Evaluation approach

The pipeline follows [Quickstart: Evaluate your hosted agent](https://learn.microsoft.com/azure/foundry/observability/quickstarts/quickstart-evaluate-hosted-agent)
(Python SDK path): upload dataset, define built-in evaluators with a judge model (`initialization_parameters={"model": ...}`),
`client.evals.create`, `client.evals.runs.create`, then poll and read `result_counts`, `per_testing_criteria_results`, and output items.

The quickstart's run uses `azure_ai_target_completions` with `target: azure_ai_agent`. In that mode Foundry
calls the agent itself, so the agent must be deployed to Foundry; Foundry can't reach `localhost`. The script supports both modes:

| Mode | Command | When |
|------|---------|------|
| `local` (default) | `python eval\run_eval.py` | Agent runs on this PC. The script invokes it, then uploads query + response (incl. tool calls) and Foundry scores them (`jsonl` data source). |
| `target` | `python eval\run_eval.py --mode target --agent-name weather-agent` | Exactly the quickstart. Use after the agent is deployed as a Foundry hosted agent. Foundry invokes the agent and scores `{{sample.output_items}}`. |

## Evaluators (Foundry built-in, judge = `gpt-5.2`)

| Evaluator | Checks |
|-----------|--------|
| `builtin.intent_resolution` | Did the agent understand and resolve the user's intent |
| `builtin.task_adherence` | Did the agent follow its instructions (weather-only, use the tool, short) |
| `builtin.tool_call_accuracy` | Correct tool + correct `location` arguments |

---

## Step log

### Step 1 — Inspect the Foundry resource
- Account: `/subscriptions/<subscription-id>/resourceGroups/<resource-group>/providers/Microsoft.CognitiveServices/accounts/<foundry-account>` (AIServices, `swedencentral`)
- Model deployments found: `gpt-5.2` (GlobalStandard), `text-embedding-3-large`
- One existing project (not used here)
- Signed-in user has `Owner` + `Foundry User` at subscription scope (enough for data-plane calls)

### Step 2 — Create a dedicated Foundry project
```powershell
$rg      = '<resource-group>'    # resource group of your Foundry account
$account = '<foundry-account>'   # your Foundry (AIServices) account
$project = '<foundry-project>'   # name of the new project
$acct = "/subscriptions/$(az account show --query id -o tsv)/resourceGroups/$rg/providers/Microsoft.CognitiveServices/accounts/$account"
@{ location = 'swedencentral'; identity = @{ type = 'SystemAssigned' }; properties = @{ displayName = $project } } | ConvertTo-Json | Set-Content body.json
az rest --method put --url "https://management.azure.com$acct/projects/$project`?api-version=2025-06-01" --body "@body.json" --headers "Content-Type=application/json"
```
Result: provisioned, endpoint `https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>`.

### Step 3 — Create the agent and pipeline code
`main.py`, `eval/dataset.jsonl`, `eval/run_eval.py`, `.env` (copied from `.env.example`), `requirements.txt` (this folder).

### Step 4 — Python environment
Public PyPI is blocked on the corp network, so the Microsoft package proxy is used:
```powershell
$env:UV_DEFAULT_INDEX = 'https://packagefeedproxy.microsoft.io/pypi/simple/'
uv venv --python 3.13
uv pip install --prerelease=allow -r requirements.txt
```
Installed: `agent-framework-core 1.24.0`, `agent-framework-foundry 1.16.0`,
`agent-framework-foundry-hosting 1.0.0b261030`, `azure-ai-projects 2.7.0`, `openai 3.42.1`.

### Step 5 — Run the hosted agent locally (terminal 1)
```powershell
az login   # DefaultAzureCredential uses this identity
.\.venv\Scripts\python.exe main.py      # listens on http://localhost:8088
```

### Step 6 — Run the evaluation pipeline (terminal 2)
```powershell
.\.venv\Scripts\python.exe eval\run_eval.py
# re-run only the Foundry part on existing outputs:
.\.venv\Scripts\python.exe eval\run_eval.py --skip-agent
```
Output: per-query tool calls + answers, Foundry eval/run IDs, **report URL** (open in Foundry portal →
your project → Evaluations) and `eval/eval_results_<timestamp>.json`.

### Step 7 — Issues hit and fixes
| Issue | Fix |
|-------|-----|
| Agent returned `404 The API deployment for this resource does not exist` right after project creation | New project data plane needs a few minutes to propagate; retried later. |
| Agent still 404 when called with `responses.create(model="weather-agent")` | `ResponsesHostServer` forwards `model` to the chat client as the deployment name, so the client now omits `model`. |
| `JSONDecodeError: Extra data` on tool-call arguments | Local host can emit the arguments JSON twice, so the first object is parsed with `raw_decode`. |

### Step 8 — Results (first successful run, local mode)
- Eval `<eval-id>`, run `<run-id>` — status `completed`
- Report in Foundry portal: the `Report URL` printed by `run_eval.py` (project → Evaluations → the run)
- Rows: 6 total, 4 passed, 2 failed, 0 errored

| Evaluator | Passed | Failed |
|-----------|--------|--------|
| Intent Resolution | 4 | 2 (Tokyo: no data; Paris flight: off-topic) |
| Task Adherence | 5 | 1 (Paris flight) |
| Tool Call Accuracy | 5 | 0 (Paris row N/A — no tool call) |

The two failures are the deliberate edge cases (unknown city, off-topic request). They're useful baselines for tuning the instructions or test data.
