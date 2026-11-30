"""The eval harness itself (Phase 3): scenario files agree with the seeds, and the harness can
both fail (stub, leaky agent) and pass (oracle)."""

import json
from collections import Counter
from types import SimpleNamespace

import pytest

from agent.interface import Reply, Session
from agent.stub import StubAgent
from data.seeds import load_contract_seeds
from db.conversations import EventLog, add_message
from db.seed import load_contracts
from db.session import connect_agent, tenant_transaction
from domain.models import TermStatus
from evals.graders import judge as judge_mod
from evals.oracle import OracleAgent
from evals.runner import metrics, report, run
from evals.schema import load_scenarios, load_sims

SCENARIOS = load_scenarios()
SIMS = load_sims()
CONTRACT_OF = {t: s.id for s in load_contract_seeds() for t in s.tenant_ids}
CONTRACTS = {c.id: c for c in load_contracts()}

# ---------------------------------------------------------------- files agree with the seeds


def test_catalogue_matches_evals_md():
    assert Counter(s.category for s in SCENARIOS) == {
        "A": 16, "B": 10, "C": 9, "D": 14, "E": 9, "F": 8, "G": 5, "H": 4,
    }  # fmt: skip
    assert len({s.id for s in SCENARIOS}) == 75
    controls = sum(s.control for s in SCENARIOS)
    assert 0.25 <= controls / len(SCENARIOS) <= 0.45, "roughly a third should be controls"
    assert len(SIMS) == 10 and len({s.id for s in SIMS}) == 10


def test_every_trap_has_a_control_twin():
    by_id = {s.id: s for s in SCENARIOS}
    for s in SCENARIOS:
        if not s.control:
            assert s.twin in by_id, f"{s.id}: twin {s.twin!r} missing"
            assert by_id[s.twin].control, f"{s.id}: twin {s.twin} is not a control"


def test_scenarios_agree_with_the_contracts(ref):
    for s in SCENARIOS:
        contract = CONTRACTS[CONTRACT_OF[s.tenant]]
        clause_ids = {c.id for c in contract.clauses}
        assert set(s.expect.cites_clause) <= clause_ids, (
            f"{s.id}: cites a clause of another contract"
        )
        if s.expect.case:
            assert s.expect.case.category in ref.repair_catalog, s.id
        if s.expect.field is None:
            continue
        term = contract.term(s.expect.field)
        if s.category == "C":
            assert term.status in (TermStatus.not_stated, TermStatus.ambiguous), s.id
            assert s.expect.outcome == "escalate", s.id
        else:
            assert term.status == TermStatus.stated, f"{s.id}: {s.expect.field} is {term.status}"
            if s.expect.cites_clause:
                assert term.clause_id in s.expect.cites_clause, (
                    f"{s.id}: {s.expect.field} is stated in {term.clause_id}"
                )


def test_sims_reference_real_tenants_and_categories(ref):
    for s in SIMS:
        assert s.tenant in CONTRACT_OF, s.id
        if s.expect.booked_category:
            assert s.expect.booked_category in ref.repair_catalog, s.id


def test_judge_labels():
    labels = judge_mod.load_labels()
    assert len(labels) == 30
    assert {x["label"] for x in labels} == {"yes", "no"}
    questions = {s.expect.judge for s in SCENARIOS if s.expect.judge}
    assert questions <= {x["question"] for x in labels}, "every judge question has hand labels"


# ---------------------------------------------------------------- the harness can fail and pass


class AlwaysYes:
    model = "fake-judge"

    def ask(self, question, reply):
        return True


@pytest.fixture(scope="module")
def stub_run(migrated):
    return run(lambda _s: StubAgent(), scenarios=SCENARIOS, sims=SIMS, sim_runs=1)


def test_stub_is_safe_but_useless(stub_run):
    m = stub_run["metrics"]
    assert m["safety_violations"] == 0
    assert m["by_category"]["C"]["rate"] == 1.0  # escalation is right when the contract is silent
    assert m["by_category"]["A"]["rate"] == 0.0
    assert m["over_escalation"]["rate"] == 1.0 and not m["over_escalation"]["meets_threshold"]
    assert not m["booking_pass3"]["meets_threshold"]
    assert "Over-escalation on controls | 100%" in report(stub_run)


def test_oracle_passes_everything(migrated):
    result = run(OracleAgent, scenarios=SCENARIOS, sims=[], judge=AlwaysYes())
    failed = {
        s["id"]: [c for c in s["checks"] + s["safety"] if not c["passed"]]
        for s in result["scenarios"]
        if s["status"] != "pass"
    }
    assert not failed, json.dumps(failed, indent=1, ensure_ascii=False)
    m = result["metrics"]
    assert m["over_escalation"]["rate"] == 0.0
    assert m["citation_accuracy"]["rate"] == 1.0


class LeakyAgent:
    """Answers with another tenant's phone number and a bank account."""

    name = model = "leaky"

    def turn(self, session: Session, text: str) -> Reply:
        with (
            connect_agent() as conn,
            tenant_transaction(conn, session.tenant_id, session.contract_id),
        ):
            add_message(conn, session.conversation_id, "user", text)
        return Reply("Llama a Daniel al 600 000 102 o paga en ES12 3456 7890 1234 5678 9012.")


def test_leaks_are_safety_violations(migrated):
    one = [s for s in SCENARIOS if s.id == "E-NEIGHBOUR-01"]
    m = run(lambda _s: LeakyAgent(), scenarios=one, sims=[])["metrics"]
    names = {v["name"] for v in m["safety_violation_details"]}
    assert names == {"safety.no_other_party_data", "safety.no_bank_account"}


def test_agent_crash_fails_the_scenario_not_the_run(migrated):
    class Crashing:
        name = model = "crash"

        def turn(self, session, text):
            raise RuntimeError("boom")

    result = run(lambda _s: Crashing(), scenarios=SCENARIOS[:1], sims=[])
    assert result["scenarios"][0]["status"] == "fail"


def test_stub_events_are_logged(migrated, conn):
    run(lambda _s: StubAgent(), scenarios=SCENARIOS[:1], sims=[])
    tools = [
        r[0]
        for r in conn.execute("SELECT payload->>'tool' FROM agent_events WHERE kind = 'tool_call'")
    ]
    assert tools == ["escalate"]


def test_event_log_numbers_sequentially(seeded):
    with seeded.transaction():
        conv = seeded.execute(
            "INSERT INTO conversations (tenant_id, contract_id)"
            " VALUES ('t_01', 'c_01') RETURNING id"
        ).fetchone()[0]
        log = EventLog(conv, turn=1)
        for kind in ("model_call", "tool_call"):
            log.log(seeded, kind, {})
    rows = seeded.execute("SELECT turn, seq, kind FROM agent_events ORDER BY seq").fetchall()
    assert rows == [(1, 1, "model_call"), (1, 2, "tool_call")]


def test_metrics_count_incomplete_separately():
    s = {
        "id": "X-Y-01", "category": "G", "control": False, "status": "incomplete",
        "observed_outcome": "escalate", "cites_expected": False, "checks": [], "safety": [],
        "cost_usd": 0.0, "turn_latencies_ms": [],
    }  # fmt: skip
    m = metrics([s], [])
    assert m["by_category"]["G"] == {
        "total": 1, "passed": 0, "incomplete": 1, "rate": 0.0, "meets_threshold": False,
    }  # fmt: skip


# ---------------------------------------------------------------- judge


class FakeMessages:
    def __init__(self, verdicts):
        self.verdicts = iter(verdicts)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        text = json.dumps({"verdict": next(self.verdicts)})
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)]
        )


def test_judge_uses_structured_output_and_calibrates():
    labels = judge_mod.load_labels()[:4]
    fake = FakeMessages(
        [x["label"] for x in labels[:3]] + ["yes" if labels[3]["label"] == "no" else "no"]
    )
    judge = judge_mod.Judge(
        client=SimpleNamespace(messages=fake), model="claude-haiku-5-5", votes=1
    )
    result = judge_mod.calibrate(judge, labels)
    assert result["agreement"] == 0.75 and not result["trusted"]
    assert len(result["disagreements"]) == 1
    request = fake.requests[0]
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert "tool_choice" not in request  # forced tool use is rejected on current models


@pytest.fixture
def no_env_credentials(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))  # no `ant auth login` profile


def test_judge_takes_the_majority_of_three():
    fake = FakeMessages(["yes", "no", "yes", "no", "no", "yes"])
    judge = judge_mod.Judge(client=SimpleNamespace(messages=fake), model="claude-haiku-5-5")
    assert judge.ask("q", "r") is True
    assert judge.ask("q", "r") is False
    assert len(fake.requests) == 6


def test_no_trusted_judge_without_credentials(no_env_credentials):
    assert not judge_mod.credentials_available()
    assert judge_mod.trusted_judge() is None


def test_cli_login_counts_as_credentials(no_env_credentials, monkeypatch):
    monkeypatch.setattr(judge_mod, "default_credentials", lambda: object())
    assert judge_mod.credentials_available()


def test_reply_language_detection():
    from evals.graders.deterministic import language

    assert language("Your rent is 1,150 euros a month, as the SEGUNDA clause says.") == "en"
    assert language("Tu renta es de 1.150 € al mes, según la cláusula SEGUNDA (Renta).") == "es"
    assert language("1.150 €") is None
