"""
Strategy evaluations: one model over many configurations (training x trading frequency x stock x factor universe),
run as ordinary strategy experiments on candidate strategies, compared, and adopted only on request.

File SQLite in a temp dir, a fake worker runner and a fake project manager (no IBKR, no SQL Server, no real process):
the evaluation's runs are executed in-process when the evaluation waits for them.
"""

import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.application.services.strategy.experiment_worker import run_experiment
from src.application.services.strategy.strategy_evaluation_service import EvaluationInvalid
from src.application.services.strategy.strategy_services import StrategyServices
from src.domain.entities.finance.financial_assets.share.company_share.company_share import CompanyShare
from src.domain.entities.strategy.strategy_evaluation import (
    EvaluationGrid,
    StrategyEvaluation,
    StrategyEvaluationConfiguration,
)
from src.domain.entities.universe.universe import Universe
from src.infrastructure.models.factor.factor import CompanyShareFactorModel


# ── domain ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_grid_is_the_cartesian_product_of_the_selected_options():
    grid = EvaluationGrid.of(training_frequencies=["1w", "1mo", "3mo"], trading_frequencies=["1d", "1w", "1mo"],
                             stock_universe_ids=[3, 4], factor_universe_ids=[None, 7, "8", 9])
    assert grid.count == 72 == len(grid.combinations())
    assert grid.sizes == {"model_type": 1, "training_frequency": 3, "trading_frequency": 3, "stock_universe_id": 2,
                          "factor_universe_id": 4}
    first = grid.combinations()[0]
    assert first == {"model_type": None, "training_frequency": "1w", "trading_frequency": "1d",
                     "stock_universe_id": 3, "factor_universe_id": None}
    assert len({tuple(sorted(c.items(), key=str)) for c in grid.combinations()}) == 72      # all distinct
    assert EvaluationGrid.from_dict(grid.to_dict()) == grid


@pytest.mark.parametrize("kwargs, message", [
    ({"training_frequencies": []}, "at least one training frequency"),
    ({"training_frequencies": ["1w", "1w"]}, "selected twice"),
    ({"trading_frequencies": ["daily"]}, "not a frequency"),
    ({"stock_universe_ids": ["abc"]}, "not a universe id"),
    ({"factor_universe_ids": [0]}, "not a universe id"),
])
def test_an_invalid_grid_is_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        EvaluationGrid.of(**kwargs)


def test_evaluation_and_configuration_state_transitions():
    at = datetime(2026, 11, 30, 9)
    with pytest.raises(ValueError):
        StrategyEvaluation(1, "x", date(2026, 2, 1), date(2026, 1, 1), 1e6)           # end before start
    ev = StrategyEvaluation(1, "frequency test", date(2026, 1, 1), date(2026, 6, 1), 1e6, id=5)
    ev.start(10, "host", at)
    assert ev.status == "running"
    ev.finish(at, ["succeeded", "failed", "invalid"])
    assert ev.status == "completed_with_errors" and ev.is_finished
    ev2 = StrategyEvaluation(1, "x", date(2026, 1, 1), date(2026, 6, 1), 1e6)
    ev2.finish(at, ["succeeded", "succeeded"])
    assert ev2.status == "completed"
    ev3 = StrategyEvaluation(1, "x", date(2026, 1, 1), date(2026, 6, 1), 1e6)
    ev3.finish(at, ["failed", "invalid"])
    assert ev3.status == "failed"
    ev4 = StrategyEvaluation(1, "x", date(2026, 1, 1), date(2026, 6, 1), 1e6)
    with pytest.raises(ValueError, match="every configuration has ended"):
        ev4.finish(at, ["succeeded", "pending"])
    ev4.cancel(at)
    with pytest.raises(ValueError):
        ev4.cancel(at)

    cfg = StrategyEvaluationConfiguration(5, 1, training_frequency="1mo")
    with pytest.raises(ValueError, match="no run to attach"):
        cfg.attach_run(3)
    cfg.start(at, candidate_strategy_id=9, snapshot={"a": 1})
    cfg.attach_run(3)
    with pytest.raises(ValueError, match="only a succeeded"):
        cfg.mark_selected(11, at)
    cfg.succeed(at)
    cfg.mark_selected(11, at)
    assert (cfg.status, cfg.selected_strategy_id, cfg.experiment_id) == ("succeeded", 11, 3)
    with pytest.raises(ValueError, match="already"):
        cfg.fail(at, "late")
    other = StrategyEvaluationConfiguration(5, 2)
    other.invalidate(at, "no candidate feature")
    assert other.status == "invalid" and other.error


# ── application + web (SQLite) ───────────────────────────────────────────────────────────────────────────────────

CANDIDATES = ("return_5d", "return_20d", "sharpe_20d", "return_3m")


class FakeRunner:
    def __init__(self):
        self.started = []

    def start(self, job):
        self.started.append(job.id)
        return 4242


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 30, 9, 0)

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


class FakeManager:
    """A project run whose Sharpe depends on the retraining interval and the universe size (so configurations
    differ), with a CSM-like report."""

    def __init__(self, native):
        self.native = native
        cycle = SimpleNamespace(ticker_to_entity={"JPM": 1}, universe_id=None)
        self.runner = SimpleNamespace(algorithm_instance=SimpleNamespace(cycle=cycle, cycle_results=[]))

    def run(self):
        days = int(self.native.get("retrain_every_days") or 21)
        n = len(self.native["csm"]["universe"]["tickers"] or [])
        sharpe = 1.0 + days / 100.0 + n / 100.0
        model = "CSM (LightGBM + Optuna TPE)"
        table = pd.DataFrame({"Sharpe": [sharpe], "E[Return]": [0.1 + days / 1000.0], "Vol.": [0.12],
                              "MDD": [0.05 + n / 1000.0], "Ave. Turnover": [0.8]}, index=[model])
        dates = pd.bdate_range("2026-06-01", periods=5)
        cumulative = pd.DataFrame({model: [1.0, 1.01, 1.02, 1.01, 1.0 + sharpe / 50.0]}, index=dates)
        report = SimpleNamespace(model_name=model, period=("2026-06-01", "2026-06-05"), n_sessions=5,
                                 table_performance=table, cumulative=cumulative, coverage_summary=None)
        return {"report": report, "retrainings": []}


@pytest.fixture
def env(tmp_path, monkeypatch):
    from src.infrastructure.models import ModelBase
    from src.infrastructure.repositories.repository_factory import RepositoryFactory
    from src.interfaces.flask.app import FlaskApp
    monkeypatch.setenv("MONITOR_STATE_DIR", str(tmp_path / "monitor"))
    engine = create_engine(f"sqlite:///{tmp_path / 'evaluation.db'}")
    ModelBase.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    seed = sessions()
    factory = RepositoryFactory(seed)
    shares = {t: factory.company_share_local_repo.add(CompanyShare(id=None, symbol=t, exchange_id=1, company_id=1,
                                                                   currency_id=1, start_date=date(2020, 1, 1))).id
              for t in ("JPM", "BAC", "GS", "MS", "C", "WFC")}
    factor_ids = {}
    for name in CANDIDATES + ("roe",):
        row = CompanyShareFactorModel(name=name, group="momentum", subgroup="TRADES", frequency="1d",
                                      data_type="numeric", source="calculated", definition=name,
                                      factor_type="company_share_factor")
        seed.add(row)
        seed.commit()
        factor_ids[name] = row.id
    universes = factory.universe_local_repo if hasattr(factory, "universe_local_repo") else None
    from src.infrastructure.repositories.local_repo.universe.universe_repository import UniverseRepository
    universes = universes or UniverseRepository(seed)
    banks = Universe(name="big banks", version=1, description="test", created_at=datetime(2026, 11, 1))
    for t in ("JPM", "BAC", "GS", "MS", "C"):
        banks.add_financial_asset(shares[t])
    banks = universes.add(banks)
    wide = Universe(name="six banks", version=1, description="test", created_at=datetime(2026, 11, 1))
    for t in shares:
        wide.add_financial_asset(shares[t])
    wide = universes.add(wide)
    momentum = Universe(name="momentum factors", version=1, description="test", created_at=datetime(2026, 11, 1))
    for name in ("return_5d", "return_20d", "sharpe_20d", "roe"):
        momentum.add_factor(factor_ids[name])
    momentum = universes.add(momentum)
    fundamentals = Universe(name="fundamentals only", version=1, description="test", created_at=datetime(2026, 11, 1))
    fundamentals.add_factor(factor_ids["roe"])
    fundamentals = universes.add(fundamentals)
    seed.close()
    clock = Clock()
    runner, evaluation_runner = FakeRunner(), FakeRunner()
    state = {}

    def services():
        s = StrategyServices(sessions(), runner=runner, session_factory=sessions, results_root=tmp_path / "results",
                             clock=clock, is_alive=lambda pid: False, host="evaluation-test",
                             evaluation_runner=evaluation_runner, sleep=lambda _: run_pending(), poll_seconds=0)
        s.configurations.clock = clock
        state["last"] = s
        return s

    def run_pending():
        """What the experiment worker process would do: run every queued experiment (in-process)."""
        s = StrategyServices(sessions(), runner=runner, session_factory=sessions, results_root=tmp_path / "results",
                             clock=clock, is_alive=lambda pid: False, host="evaluation-test")
        for e in s.experiment_repository.get_by_status("queued"):
            run_experiment(e.id, s.experiment_repository, s.configuration_repository, clock=clock,
                           manager_factory=lambda adapter, native, db: FakeManager(native))
        s.session.close()

    app = FlaskApp().get_app()
    app.config.update(STRATEGY_SERVICES_FACTORY=services, TESTING=True)
    s = services()
    strategy = s.configurations.create("csm eval", "cross_sectional")
    strategy, issues = s.configurations.validate(strategy.id)
    assert strategy.status == "validated", issues
    s.session.close()
    yield SimpleNamespace(client=app.test_client(), services=services, strategy_id=strategy.id, banks=banks.id,
                          wide=wide.id, momentum=momentum.id, fundamentals=fundamentals.id, clock=clock,
                          evaluation_runner=evaluation_runner, run_pending=run_pending, tmp=tmp_path)
    engine.dispose()


def _window(env):
    w = env.services().experiments.default_window(env.strategy_id)
    return {"start": str(w.start), "end": str(w.end), "initial_capital": str(int(w.initial_capital))}


def _create(env, **lists):
    s = env.services()
    form = {"name": "frequency test", **_window(env), **lists}
    grid, info = s.evaluations.build_request(env.strategy_id, form)
    return s, s.evaluations.create(env.strategy_id, grid, info["name"], info["window"])


def test_options_offer_only_what_the_project_can_run(env):
    o = env.services().evaluations.options(env.strategy_id)
    assert [c["value"] for c in o["trading"]] == [""]          # CSM decides every session: not a setting
    training = {c["value"] for c in o["training"]}
    assert {"1d", "1w", "1mo", "3mo"} <= training and "10m" not in training
    assert [c["label"] for c in o["stock_universes"][1:]] == ["big banks v1", "six banks v1"]
    usable = {c["label"]: c.get("usable") for c in o["factor_universes"][1:]}
    assert usable == {"fundamentals only v1": 0, "momentum factors v1": 3}
    assert o["factor_candidates"] == 48


def test_the_request_is_validated_before_anything_is_stored(env):
    s = env.services()
    with pytest.raises(EvaluationInvalid) as e:
        s.evaluations.build_request(env.strategy_id, {
            "name": "", "start": "2026-06-01", "end": "2026-01-01", "initial_capital": "1000000",
            "trading_frequency": ["1w"], "stock_universe_id": ["999"], "factor_universe_id": [str(env.fundamentals)]})
    problems = " | ".join(e.value.problems)
    for expected in ("Trading frequency", "stock universe #999", "none of the model's 48 candidate", "name",
                     "evaluation period"):
        assert expected in problems, expected
    assert s.evaluations.evaluations.get_by_strategies([env.strategy_id]) == []


def test_an_evaluation_runs_every_configuration_without_changing_the_strategy(env):
    s, ev = _create(env, training_frequency=["1w", "1mo", "3mo"], stock_universe_id=["", str(env.banks)],
                    factor_universe_id=["", str(env.momentum)])
    assert env.evaluation_runner.started == [ev.id] and ev.pid == 4242        # a worker process, request returned
    before = s.strategies.get(env.strategy_id)
    assert len(s.evaluations.configurations.get_by_evaluation(ev.id)) == 12
    s.session.close()

    s = env.services()
    done = s.evaluations.run(ev.id, pid=1, host="evaluation-test")            # what the worker process does
    assert done.status == "completed", s.evaluations.progress(ev.id)
    rows = s.evaluations.rows(ev.id)
    assert all(r["configuration"].status == "succeeded" for r in rows)
    assert len({r["experiment"].id for r in rows}) == 12                      # one execution run each
    after = s.strategies.get(env.strategy_id)
    assert after.content_hash == before.content_hash and after.status == "validated"    # never changed

    # each configuration ran on its own candidate with exactly its settings, recorded in the snapshot
    by_request = {(r["configuration"].training_frequency, r["configuration"].stock_universe_id,
                   r["configuration"].factor_universe_id): r for r in rows}
    r = by_request[("1mo", env.banks, env.momentum)]
    candidate = s.strategies.get(r["configuration"].candidate_strategy_id)
    assert candidate.section("training")["retrain_every_days"] == 30
    assert candidate.section("universe")["tickers"] == ["BAC", "C", "GS", "JPM", "MS"]
    kept = set(candidate.section("factors")["exclude"])
    assert {"return_5d", "return_20d", "sharpe_20d"}.isdisjoint(kept) and "return_3m" in kept and len(kept) == 45
    snap = r["configuration"].snapshot
    assert snap["candidate_strategy"]["content_hash"] == candidate.content_hash
    assert snap["source_strategy"]["id"] == env.strategy_id and snap["window"]["start"]
    assert snap["factor_universe"]["factors"] == ["return_20d", "return_5d", "roe", "sharpe_20d"]
    assert r["experiment"].strategy_id == candidate.id and r["metrics"]["Sharpe"] > 1.0

    # candidates stay off the strategy list
    html = env.client.get("/strategies/").get_data(as_text=True)
    assert html.count('class="strategy-row" data-key="csm eval cross_sectional"') == 1
    assert 'data-key="csm eval · evaluation' not in html and "12 evaluation candidate(s) not listed" in html


def test_an_invalid_configuration_does_not_stop_the_evaluation(env):
    s, ev = _create(env, training_frequency=["1mo"], factor_universe_id=["", str(env.momentum)])
    for c in s.evaluations.configurations.get_by_evaluation(ev.id):     # a factor universe emptied after creation
        if c.factor_universe_id:
            from src.infrastructure.repositories.local_repo.universe.universe_repository import UniverseRepository
            repo = UniverseRepository(s.session)
            u = repo.get_by_id(env.momentum)
            for factor_id in list(u.factor_ids()):
                u.remove_factor(factor_id)
            repo.update(u)
    s.session.close()
    s = env.services()
    done = s.evaluations.run(ev.id, pid=1, host="evaluation-test")
    statuses = sorted(c.status for c in s.evaluations.configurations.get_by_evaluation(ev.id))
    assert statuses == ["invalid", "succeeded"] and done.status == "completed_with_errors"
    bad = [c for c in s.evaluations.configurations.get_by_evaluation(ev.id) if c.status == "invalid"][0]
    assert "no longer exists" in bad.error or "none of" in bad.error


def test_results_filter_sort_rank_matrix_and_use(env):
    s, ev = _create(env, training_frequency=["1w", "1mo", "3mo"], stock_universe_id=[str(env.banks), str(env.wide)])
    s.session.close()
    s = env.services()
    s.evaluations.run(ev.id, pid=1, host="evaluation-test")

    res = s.evaluations.results(ev.id, sort="Sharpe")
    sharpes = [r["metrics"]["Sharpe"] for r in res["rows"]]
    assert sharpes == sorted(sharpes, reverse=True) and res["matching"] == 6
    assert res["best"][0]["configuration"].training_frequency == "3mo"          # 90 days -> highest fake Sharpe
    assert res["best"][0]["configuration"].stock_universe_id == env.wide
    mdd = s.evaluations.results(ev.id, sort="MDD")                                 # lower is better: ascending
    assert [r["metrics"]["MDD"] for r in mdd["rows"]] == sorted(r["metrics"]["MDD"] for r in mdd["rows"])
    filtered = s.evaluations.results(ev.id, filters={"training_frequency": ["1w", "1mo"],
                                                     "stock_universe_id": [str(env.banks)]})
    assert filtered["matching"] == 2
    assert {r["configuration"].training_frequency for r in filtered["rows"]} == {"1w", "1mo"}
    matrix = s.evaluations.results(ev.id, metric="Sharpe")["matrix"]
    assert [k for k, _ in matrix["rows"]] == ["1w", "1mo", "3mo"] and [k for k, _ in matrix["columns"]] == [""]
    cell = matrix["cells"]["3mo|"]
    quarterly = [r["metrics"]["Sharpe"] for r in res["rows"] if r["configuration"].training_frequency == "3mo"]
    assert cell["n"] == 2 and cell["value"] == pytest.approx(sum(quarterly) / 2)
    paged = s.evaluations.results(ev.id, per_page=4, page=2)
    assert paged["pages"] == 2 and len(paged["rows"]) == 2

    best = res["best"][0]["configuration"]
    new = s.evaluations.use(ev.id, best.id)
    assert (new.name, new.version, new.parent_id, new.status) == ("csm eval", 2, env.strategy_id, "validated")
    candidate = s.strategies.get(best.candidate_strategy_id)
    assert new.sections == candidate.sections
    assert s.strategies.get(env.strategy_id).version == 1                          # the evaluated version stays
    current = s.evaluations.current(new)
    assert current["selected_from"].id == best.id and "6 tickers" in current["stock_universe"]
    assert current["training"] == "every 3 months"


def test_the_web_workflow(env, monkeypatch):
    c = env.client
    page = c.get(f"/strategies/{env.strategy_id}").get_data(as_text=True)
    assert "Evaluate model" in page and "Current configuration" in page and "Evaluation history" in page
    form = c.get(f"/strategies/{env.strategy_id}/evaluations/new").get_data(as_text=True)
    assert "Training frequencies" in form and "big banks v1" in form and "momentum factors v1" in form

    data = {"name": "web test", **_window(env), "model_type": "", "training_frequency": ["1w", "1mo"],
            "trading_frequency": [""], "stock_universe_id": ["", str(env.banks)],
            "factor_universe_id": [str(env.momentum)]}
    preview = c.post(f"/strategies/{env.strategy_id}/evaluations", data={**data, "action": "preview"})
    html = preview.get_data(as_text=True)
    assert preview.status_code == 200 and "Total configurations: 4" in html and "Run evaluation" in html
    assert env.services().evaluations.evaluations.get_by_strategies([env.strategy_id]) == []   # nothing stored yet

    bad = c.post(f"/strategies/{env.strategy_id}/evaluations", data={**data, "end": data["start"], "action": "run"})
    assert bad.status_code == 400 and "evaluation period" in bad.get_data(as_text=True)

    run = c.post(f"/strategies/{env.strategy_id}/evaluations", data={**data, "action": "run"})
    assert run.status_code == 302
    eid = int(re.search(r"/evaluations/(\d+)", run.headers["Location"]).group(1))
    status = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}/status").get_json()
    assert (status["total"], status["done"], status["status"]) == (4, 0, "pending")
    page = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}").get_data(as_text=True)
    assert "0</b> / 4 configurations finished" in page and "Cancel evaluation" in page

    s = env.services()
    s.evaluations.run(eid, pid=1, host="evaluation-test")
    s.session.close()
    page = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}?sort=Sharpe&metric=Sharpe").get_data(as_text=True)
    assert "4</b> / 4 configurations finished" in page and "Best configurations" in page
    assert 'id="matrix"' in page and 'id="results"' in page and "Return (ann.)" in page
    filtered = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}?f_training_frequency=1w").get_data(as_text=True)
    assert "2 of 4 configurations" in filtered

    configurations = env.services().evaluations.configurations.get_by_evaluation(eid)
    ids = [x.id for x in configurations]
    monkeypatch.setattr(type(env.services().experiments), "report",
                        lambda self, experiment_id: (None, FakeManager({"retrain_every_days": 7, "csm": {
                            "universe": {"tickers": ["A"]}}}).run()["report"], None))
    compared = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}?compare={ids[0]}&compare={ids[1]}")
    assert "data:image/png;base64," in compared.get_data(as_text=True)

    detail = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}/configurations/{ids[0]}").get_data(as_text=True)
    assert "Configuration snapshot" in detail and "Use configuration" in detail and "candidate_strategy" in detail
    confirm = c.get(f"/strategies/{env.strategy_id}/evaluations/{eid}/configurations/{ids[0]}/use")
    text = confirm.get_data(as_text=True)
    assert "You are about to configure" in text and "Sharpe" in text and 'id="confirm-use"' in text
    assert len(env.services().strategies.versions("csm eval")) == 1                # GET changes nothing
    used = c.post(f"/strategies/{env.strategy_id}/evaluations/{eid}/configurations/{ids[0]}/use")
    assert used.status_code == 302
    new_id = int(re.search(r"/strategies/(\d+)", used.headers["Location"]).group(1))
    page = c.get(f"/strategies/{new_id}").get_data(as_text=True)
    assert f"Evaluation #{eid} / Configuration #1" in page
    history = c.get(f"/strategies/{env.strategy_id}").get_data(as_text=True)
    assert "web test" in history and "4 / 4" in history


def test_cancel_and_resume(env):
    s, ev = _create(env, training_frequency=["1w", "1mo"])
    s.evaluations.cancel(ev.id)
    statuses = [c.status for c in s.evaluations.configurations.get_by_evaluation(ev.id)]
    assert statuses == ["cancelled", "cancelled"] and s.evaluations.get(ev.id).status == "cancelled"
    assert s.evaluations.run(ev.id).status == "cancelled"                          # a worker starting late stops

    s, ev = _create(env, training_frequency=["1w"])
    env.clock.now += timedelta(minutes=10)                                         # past the start-up grace
    s.evaluations.recover()                                                        # its worker (pid 4242) is gone
    stopped = s.evaluations.get(ev.id)
    assert stopped.status == "failed" and "no longer running" in stopped.error
    resumed = s.evaluations.resume(ev.id)
    assert resumed.status == "pending" and env.evaluation_runner.started[-1] == ev.id
