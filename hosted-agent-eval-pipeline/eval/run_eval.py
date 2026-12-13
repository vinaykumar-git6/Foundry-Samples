"""Foundry evaluation pipeline for the weather hosted agent.

Follows https://learn.microsoft.com/azure/foundry/observability/quickstarts/quickstart-evaluate-hosted-agent
(dataset -> built-in evaluators -> eval -> run -> results), with two run modes:

  --mode local    (default) Agent runs on this PC (main.py, :8088). Foundry can't reach localhost, so this
                  script invokes the local agent, then uploads query + response for Foundry to score.
  --mode target   Quickstart "target" mode: Foundry invokes the agent itself. Requires the agent to be
                  deployed to the Foundry project as a hosted agent (--agent-name).
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import TestingCriterionAzureAIEvaluator
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from openai import OpenAI
from openai.types.eval_create_params import DataSourceConfigCustom

load_dotenv()
HERE = Path(__file__).parent
TIMESTAMP = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")

# Must match the tool exposed by main.py.
TOOL_DEFINITIONS = [
    {
        "name": "get_weather",
        "description": "Get the current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {"location": {"type": "string", "description": "City name, e.g. 'Dubai'."}},
            "required": ["location"],
        },
    }
]


# ---------- local mode: collect responses from the agent running on this PC ----------

def to_eval_messages(output_items: list[dict]) -> tuple[list[dict], str]:
    """Map Responses API output items to the evaluator message schema."""
    messages, final_text = [], ""
    for item in output_items:
        kind = item.get("type")
        if kind == "function_call":
            args = item.get("arguments") or "{}"
            messages.append({
                "role": "assistant",
                "content": [{
                    "type": "tool_call",
                    "tool_call_id": item.get("call_id"),
                    "name": item.get("name"),
                    # Local host can emit the arguments JSON twice back-to-back; keep the first object.
                    "arguments": json.JSONDecoder().raw_decode(args)[0] if isinstance(args, str) else args,
                }],
            })
        elif kind == "function_call_output":
            messages.append({
                "role": "tool",
                "tool_call_id": item.get("call_id"),
                "content": [{"type": "tool_result", "tool_result": item.get("output")}],
            })
        elif kind == "message":
            text = "".join(p.get("text", "") for p in item.get("content", []) if p.get("type") == "output_text")
            if text:
                final_text = text
                messages.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
    return messages, final_text


def collect_local_responses(queries: list[str], out_file: Path) -> None:
    agent = OpenAI(base_url=os.getenv("LOCAL_AGENT_URL", "http://localhost:8088"), api_key="local")
    rows = []
    for query in queries:
        # No `model`: the host forwards it to the chat client as the deployment name.
        resp = agent.responses.create(input=query)
        if resp.status != "completed":
            sys.exit(f"Agent failed on '{query}': {resp.error} (check the agent server log)")
        messages, final_text = to_eval_messages([i.model_dump() for i in resp.output])
        tools_called = [c["name"] for m in messages for c in m["content"] if c.get("type") == "tool_call"]
        print(f"Q: {query}\n   tools={tools_called}\n   A: {final_text}")
        rows.append({"query": query, "response": messages, "tool_definitions": TOOL_DEFINITIONS})
    out_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"Saved {len(rows)} agent responses -> {out_file}")


# ---------- Foundry evaluation (quickstart steps 2-4) ----------

def evaluators(judge: str, response_ref: str, tools_ref: str | None) -> list[TestingCriterionAzureAIEvaluator]:
    mapping = {"query": "{{item.query}}", "response": response_ref}
    if tools_ref:
        mapping["tool_definitions"] = tools_ref
    return [
        TestingCriterionAzureAIEvaluator(
            type="azure_ai_evaluator",
            name=display,
            evaluator_name=f"builtin.{name}",
            initialization_parameters={"model": judge},
            data_mapping=mapping,
        )
        for display, name in [
            ("Intent Resolution", "intent_resolution"),
            ("Task Adherence", "task_adherence"),
            ("Tool Call Accuracy", "tool_call_accuracy"),
        ]
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["local", "target"], default="local")
    parser.add_argument("--agent-name", default=os.getenv("FOUNDRY_AGENT_NAME", "weather-agent"))
    args = parser.parse_args()

    judge = os.environ["EVAL_MODEL_DEPLOYMENT_NAME"]
    queries = [json.loads(l)["query"] for l in (HERE / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=credential) as project,
        project.get_openai_client() as client,
    ):
        if args.mode == "local":
            data_file = HERE / "agent_outputs.jsonl"
            collect_local_responses(queries, data_file)
            item_schema = {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "response": {"type": "array"},
                    "tool_definitions": {"type": "array"},
                },
                "required": ["query", "response"],
            }
            criteria = evaluators(judge, "{{item.response}}", "{{item.tool_definitions}}")
        else:
            agent = project.agents.get(args.agent_name)
            print(f"Found agent: {agent.name}")
            data_file = HERE / "dataset.jsonl"
            item_schema = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
            criteria = evaluators(judge, "{{sample.output_items}}", None)

        # Step 2: dataset + evaluators + evaluation
        dataset = project.datasets.upload_file(
            name=f"weather-agent-{args.mode}-{TIMESTAMP}", version="1", file_path=str(data_file)
        )
        print(f"Dataset uploaded: {dataset.id}")
        evaluation = client.evals.create(
            name=f"Weather Agent Quality ({args.mode}) {TIMESTAMP}",
            data_source_config=DataSourceConfigCustom(
                type="custom", item_schema=item_schema, include_sample_schema=args.mode == "target"
            ),
            testing_criteria=criteria,
        )
        print(f"Evaluation created: {evaluation.id}")

        # Step 3: run
        if args.mode == "local":
            data_source = {"type": "jsonl", "source": {"type": "file_id", "id": dataset.id}}
        else:
            data_source = {
                "type": "azure_ai_target_completions",
                "source": {"type": "file_id", "id": dataset.id},
                "input_messages": {
                    "type": "template",
                    "template": [{
                        "type": "message",
                        "role": "user",
                        "content": {"type": "input_text", "text": "{{item.query}}"},
                    }],
                },
                "target": {"type": "azure_ai_agent", "name": args.agent_name},
            }
        eval_run = client.evals.runs.create(
            eval_id=evaluation.id, name=f"Weather Agent Run {TIMESTAMP}", data_source=data_source
        )
        print(f"Evaluation run started: {eval_run.id}")

        # Step 4: results
        while True:
            run = client.evals.runs.retrieve(run_id=eval_run.id, eval_id=evaluation.id)
            if run.status in ("completed", "failed", "canceled"):
                break
            time.sleep(5)

        print(f"Status: {run.status}")
        print(f"Report URL: {run.report_url}")
        print(run.result_counts)
        for c in run.per_testing_criteria_results or []:
            print(f"  {c.testing_criteria}: passed={c.passed} failed={c.failed}")

        items = list(client.evals.runs.output_items.list(run_id=eval_run.id, eval_id=evaluation.id))
        for item in items:
            for r in item.results:
                print(f"  {item.id} {r.name}: passed={r.passed} score={r.score}")
        results_file = HERE / f"eval_results_{TIMESTAMP}.json"
        results_file.write_text(json.dumps([i.model_dump() for i in items], indent=2, default=str), encoding="utf-8")
        print(f"Row-level results -> {results_file}")
        if run.status != "completed":
            sys.exit(f"Evaluation run ended with status {run.status}: {run.error}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
