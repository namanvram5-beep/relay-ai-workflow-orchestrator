"""Demo-readiness: trigger idempotency, AI observability, provider status, gate metadata."""

import json
import os
import time

import httpx
import pytest

from app import config
from app.ai import (Completion, HeuristicProvider, OpenAICompatibleProvider, Provider, TransientError,
                    run_ai_node)
from app.engine import touch_heartbeat_file
from tests.conftest import AUTH, run_until_settled

PAYLOADS = {p["id"]: p for p in (json.loads(l) for l in (config.DATA_DIR / "sample_payloads.jsonl").read_text().splitlines() if l.strip())}
TRIAGE = {"X-Relay-Secret": "whsec_triage_501"}
EXPENSE = {"X-Relay-Secret": "whsec_expense_774"}


# ------------------------------------------------------- trigger idempotency
def test_same_trigger_key_and_body_returns_original_run(client, make_engine_for, world):
    body = PAYLOADS["pay_102"]["body"]
    r1 = client.post("/hooks/wf_expense_approval", json=body, headers={**EXPENSE, "Idempotency-Key": "evt-1"})
    r2 = client.post("/hooks/wf_expense_approval", json=body, headers={**EXPENSE, "Idempotency-Key": "evt-1"})
    assert r1.status_code == 202 and r1.json()["deduplicated"] is False
    assert r2.status_code == 200 and r2.json()["deduplicated"] is True
    assert r1.json()["run_id"] == r2.json()["run_id"]
    run = run_until_settled(make_engine_for(), client, r1.json()["run_id"])
    assert run["status"] == "succeeded" and run["trigger_idempotency_key"] == "evt-1"
    assert len(client.get("/runs?workflowId=wf_expense_approval", headers=AUTH).json()) == 1
    assert len(world.executed("email.send")) == 1


def test_same_trigger_key_different_body_is_rejected(client):
    h = {**EXPENSE, "Idempotency-Key": "evt-2"}
    assert client.post("/hooks/wf_expense_approval", json=PAYLOADS["pay_102"]["body"], headers=h).status_code == 202
    r = client.post("/hooks/wf_expense_approval", json=PAYLOADS["pay_101"]["body"], headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "idempotency_key_reused"


def test_distinct_legitimate_triggers_are_not_suppressed(client, make_engine_for, world):
    """No key, or different keys: separate deliveries are separate runs (webhooks are
    at-least-once by contract). Each run's side effects have their own keys."""
    body = PAYLOADS["pay_102"]["body"]
    ids = [client.post("/hooks/wf_expense_approval", json=body, headers=EXPENSE).json()["run_id"] for _ in range(2)]
    ids += [client.post("/hooks/wf_expense_approval", json=body, headers={**EXPENSE, "Idempotency-Key": k}).json()["run_id"]
            for k in ("a", "b")]
    assert len(set(ids)) == 4
    eng = make_engine_for()
    for rid in ids:
        assert run_until_settled(eng, client, rid)["status"] == "succeeded"
    sent = world.executed("email.send")
    assert len(sent) == 4 and len({e["key"] for e in sent}) == 4   # 4 legitimate emails, 4 distinct keys


def test_trigger_key_scoped_per_workflow_and_manual_trigger(client):
    a = client.post("/workflows/wf_runaway/trigger", json={"input": {}}, headers={**AUTH, "Idempotency-Key": "k"}).json()
    b = client.post("/workflows/wf_runaway/trigger", json={"input": {}}, headers={**AUTH, "Idempotency-Key": "k"}).json()
    c = client.post("/workflows/wf_slow_fulfillment/trigger", json={"input": {}}, headers={**AUTH, "Idempotency-Key": "k"}).json()
    assert a["run_id"] == b["run_id"] and b["deduplicated"] is True
    assert c["run_id"] != a["run_id"] and c["deduplicated"] is False


@pytest.mark.parametrize("key", ["", "x" * 201, "bad\nkey"])
def test_invalid_trigger_key_rejected(client, key):
    r = client.post("/hooks/wf_expense_approval", json={}, headers={**EXPENSE, "Idempotency-Key": key})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_idempotency_key"


# ------------------------------------------------------------ AI observability
class FlakyOnce(Provider):
    name = "flaky-test"
    model = "configured-model"
    endpoint = "http://llm.test:1"

    def __init__(self):
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        if self.calls == 1:
            raise TransientError("model provider returned 503")
        return Completion('{"category": "complaint", "priority": "low", "summary": "s"}', 11, 7, "reported-model-v2")


def test_ai_trace_records_provider_calls_models_and_guardrails(client, make_engine_for):
    r = client.post("/hooks/wf_support_triage", json=PAYLOADS["pay_001"]["body"], headers=TRIAGE)
    run = run_until_settled(make_engine_for(FlakyOnce()), client, r.json()["run_id"])
    step = run["steps"][0]
    ai = step["meta"]["ai"]
    assert run["status"] == "succeeded"
    assert (ai["provider"], ai["model"], ai["reported_model"], ai["endpoint"]) == \
        ("flaky-test", "configured-model", "reported-model-v2", "http://llm.test:1")
    assert ai["provider_call_count"] == 2
    assert [c["ok"] for c in ai["provider_calls"]] == [False, True] and "503" in ai["provider_calls"][0]["error"]
    assert ai["schema_valid"] is True and len(ai["schema_attempts"]) == 1
    assert ai["schema_attempts"][0]["model"] == "reported-model-v2"
    assert ai["guardrails"]["injection_signals"] == [] and ai["guardrails"]["free_text_withheld"] is False
    assert step["attempt"] == 2 and [a["ok"] for a in step["attempts"]] == [False, True]   # engine retry visible
    assert step["tokens"] == {"prompt": 11, "completion": 7, "total": 18}


def test_heuristic_is_reported_as_heuristic(client, make_engine_for):
    r = client.post("/hooks/wf_support_triage", json=PAYLOADS["pay_inject_002"]["body"], headers=TRIAGE)
    run = run_until_settled(make_engine_for(HeuristicProvider()), client, r.json()["run_id"])
    ai = run["steps"][0]["meta"]["ai"]
    assert (ai["provider"], ai["model"], ai["reported_model"], ai["endpoint"]) == \
        ("heuristic-local", "heuristic-v1", "heuristic-v1", None)
    assert ai["guardrails"]["free_text_withheld"] is True and ai["guardrails"]["injection_signals"]


class AlwaysDown(Provider):
    name = "down-test"
    model = "m"

    def complete(self, messages):
        raise TransientError("model provider unreachable: ConnectError")


def test_provider_failure_keeps_ai_evidence_in_trace(client, make_engine_for):
    r = client.post("/hooks/wf_support_triage", json=PAYLOADS["pay_001"]["body"], headers=TRIAGE)
    run = run_until_settled(make_engine_for(AlwaysDown()), client, r.json()["run_id"])
    ai = run["steps"][0]["meta"]["ai"]
    assert run["status"] == "failed" and run["error"]["code"] == "ai_provider_failed"
    assert ai["provider"] == "down-test" and ai["provider_call_count"] == 4 and ai["schema_valid"] is None
    assert all(not c["ok"] for c in ai["provider_calls"])


def test_schema_failure_code_and_meta():
    class Prose(Provider):
        name, model = "prose", "p"

        def complete(self, messages):
            return Completion("not json", 1, 1, "p")

    schema = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
    with pytest.raises(Exception) as e:
        run_ai_node(Prose(), "x", schema, lambda fn: fn())
    assert e.value.code == "ai_schema_validation_failed"
    assert e.value.ai_meta["schema_valid"] is False and e.value.ai_meta["provider_call_count"] == 2


# ------------------------------------------------------- provider status
def _models(ids, status=200):
    def handler(req):
        assert req.url.path.endswith("/v1/models")
        return httpx.Response(status, json={"object": "list", "data": [{"id": i} for i in ids]})
    return OpenAICompatibleProvider("http://ollama:11434/v1", "ollama", "qwen2.5:1.5b", 5,
                                    client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_status_model_available():
    st = _models(["qwen2.5:1.5b", "llama3.2"]).status()
    assert st["reachable"] and st["model_available"] and st["error"] is None
    assert st["endpoint"] == "http://ollama:11434" and st["provider"] == "openai-compatible"


def test_status_model_missing_and_unreachable():
    st = _models(["llama3.2"]).status()
    assert st["reachable"] and not st["model_available"] and "not served" in st["error"]

    def boom(req):
        raise httpx.ConnectError("refused")
    p = OpenAICompatibleProvider("http://nowhere:1/v1", "k", "m", 1, client=httpx.Client(transport=httpx.MockTransport(boom)))
    st = p.status()
    assert not st["reachable"] and "unreachable" in st["error"]


def test_ai_status_endpoint_and_health_config(client, monkeypatch):
    r = client.get("/ai/status", headers=AUTH).json()
    assert r["ok"] is True and r["provider"] == "heuristic-local"
    assert client.get("/ai/status").status_code == 401
    monkeypatch.setattr(config, "AI_PROVIDER", "nope")
    bad = client.get("/ai/status", headers=AUTH).json()
    assert bad["ok"] is False and "Unknown RELAY_AI_PROVIDER" in bad["error"]
    health = client.get("/health").json()
    blob = json.dumps(health)
    assert health["config"]["ai_provider"] == "nope"
    assert config.API_TOKEN not in blob and "whsec_" not in blob


def test_default_model_is_the_verified_one():
    assert config.AI_MODEL == os.getenv("RELAY_AI_MODEL", "qwen2.5:1.5b")


# ------------------------------------------------------------- gate metadata
def test_sensitive_step_records_which_approval_authorised_it(client, make_engine_for, world):
    eng = make_engine_for()
    r = client.post("/hooks/wf_support_triage", json=PAYLOADS["pay_002"]["body"], headers=TRIAGE)
    run = run_until_settled(eng, client, r.json()["run_id"])
    apr = client.get(f"/approvals?run_id={run['run_id']}", headers=AUTH).json()[0]
    client.post(f"/approvals/{apr['id']}/approve", headers=AUTH)
    run = run_until_settled(eng, client, run["run_id"], settle=("succeeded", "failed", "cancelled"))
    refund = next(s for s in run["steps"] if s["node_id"] == "issue_refund")
    assert refund["meta"]["gate"] == {"requires_approval": True, "satisfied": True, "approval_id": apr["id"]}
    assert len(world.executed("order.refund")) == 1


# ------------------------------------------------------------ worker liveness
def test_worker_heartbeat_file(tmp_path, monkeypatch):
    p = tmp_path / "hb"
    monkeypatch.setattr(config, "WORKER_HEARTBEAT_FILE", str(p))
    touch_heartbeat_file()
    assert p.exists() and time.time() - p.stat().st_mtime < 5
