"""
Research experiments: an investigation grouping sweeps of any strategies; every configuration of a sweep is one run
(immutable snapshot, own candidate strategy, own backtest through the strategy experiment worker), compared on
standardised metrics, duplicated with other parameters and reproduced.

Domain tests need nothing. Application and web tests reuse the strategy-evaluation fixture: file SQLite, a fake worker
runner and a fake project manager (no IBKR, no SQL Server, no process). The real project path (CSM manager -> model
training -> Misbuffet engine) is exercised by the evaluation worker against a database, see the module's CLAUDE.md.
"""

from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest

import tests.strategy.test_strategy_evaluation as evaluation_tests
from src.application.services.research_experiments.experiment_comparison_service import (
    best_run,
    configuration_differences,
    rank,
)
from src.application.services.research_experiments.research_experiment_service import SweepNeedsConfirmation
from src.application.services.strategy.strategy_evaluation_service import EvaluationInvalid
from src.domain.entities.research.experiment import ResearchExperiment, experiment_status
from src.domain.entities.strategy.strategy_evaluation import (
    EvaluationGrid,
    StrategyEvaluationConfiguration,
    parse_parameter_axes,
)
from tests.strategy.test_strategy_evaluation import _window, env  # noqa: F401  (fixture)


# ── domain ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_experiment_has_a_name_and_a_known_type():
    e = ResearchExperiment("CSM retraining", "model", description="weekly vs monthly", project=" cross_sectional ")
    assert (e.name, e.project, e.type_label) == ("CSM retraining", "cross_sectional", "Model research")
    with pytest.raises(ValueError, match="needs a name"):
        ResearchExperiment("  ")
    with pytest.raises(ValueError, match="unknown experiment type"):
        ResearchExperiment("x", "astrology")
    at = datetime(2026, 12, 14, 10)
    e.edit(at, name="CSM retraining v2", experiment_type="strategy", project="")
    assert (e.name, e.experiment_type, e.project, e.updated_at) == ("CSM retraining v2", "strategy", None, at)
    with pytest.raises(ValueError):
        e.edit(at, experiment_type="nope")


@pytest.mark.parametrize("statuses, expected", [
    ([], "draft"),
    (["succeeded", "pending"], "running"),
    (["running", "failed"], "running"),
    (["succeeded", "succeeded"], "completed"),
    (["succeeded", "cancelled"], "completed"),
    (["succeeded", "failed"], "completed_with_errors"),
    (["failed", "invalid"], "failed"),
    (["cancelled", "cancelled"], "cancelled"),
])
def test_the_experiment_status_is_derived_from_its_runs(statuses, expected):
    assert experiment_status(statuses) == expected


def test_parameter_axes_extend_the_grid_and_round_trip():
    axes = parse_parameter_axes("portfolio.long_short_quantile: 0.1, 0.2\n# comment\ntraining.own_models_only: false")
    assert axes == {"portfolio.long_short_quantile": [0.1, 0.2], "training.own_models_only": [False]}
    grid = EvaluationGrid.of(training_frequencies=["1w", "1mo"], parameters=axes)
    assert grid.count == 4 and grid.sizes["portfolio.long_short_quantile"] == 2
    combos = grid.combinations()
    assert combos[1]["parameters"] == {"portfolio.long_short_quantile": 0.2, "training.own_models_only": False}
    assert EvaluationGrid.from_dict(grid.to_dict()) == grid
    assert "parameters" not in EvaluationGrid.of().combinations()[0]             # former grids are unchanged
    for bad, message in [("quantile: 0.1", "section.field"), ("a.b: {\"x\": 1}", "single values"),
                         ("a.b: 1\na.b: 2", "given twice"), ("a.b 1", "expected")]:
        with pytest.raises(ValueError, match=message):
            EvaluationGrid.of(parameters=parse_parameter_axes(bad))


def test_a_run_snapshot_is_written_once_and_never_replaced():
    at = datetime(2026, 12, 14, 9)
    c = StrategyEvaluationConfiguration(1, 1, parameters={"portfolio.long_short_quantile": "0.2"})
    assert c.parameters == {"portfolio.long_short_quantile": 0.2}
    assert c.request["parameters"] == {"portfolio.long_short_quantile": 0.2}
    c.start(at, candidate_strategy_id=7, snapshot={"window": {"start": "2026-06-01"}})
    c.start(at, candidate_strategy_id=7, snapshot={"window": {"start": "2026-06-01"}})      # resumed: same snapshot
    with pytest.raises(ValueError, match="immutable"):
        c.start(at, candidate_strategy_id=7, snapshot={"window": {"start": "2027-01-01"}})


def test_ranking_follows_the_direction_of_the_metric():
    runs = [{"status": "succeeded", "metrics": {"Sharpe": 1.0, "MDD": 0.10}, "classification": {}},
            {"status": "succeeded", "metrics": {"Sharpe": 2.0, "MDD": 0.20}, "classification": {}},
            {"status": "failed", "metrics": {"Sharpe": 9.0}, "classification": {}},
            {"status": "succeeded", "metrics": {}, "classification": {"Mean AUC (vs realised above-median)": 0.55}}]
    assert [x["value"] for x in rank(runs, "Sharpe")] == [2.0, 1.0]                  # failed runs never win
    assert best_run(runs, "MDD")["value"] == 0.10                                   # lower drawdown is better
    assert best_run(runs, "Mean AUC (vs realised above-median)")["run"] is runs[3]
    assert best_run(runs, "Calmar") is None


def test_configuration_differences_come_from_the_snapshots():
    def run(training, q):
        return {"configuration": SimpleNamespace(snapshot={
            "request": {"training_frequency": training, "labels": {"x": training}},
            "parameters": {"portfolio.long_short_quantile": q}, "window": {"start": "2026-06-01"},
            "candidate_strategy": {"id": 9, "sections": {"portfolio": {"long_short_quantile": q}}}})}
    diffs = {d["field"]: d["values"] for d in configuration_differences([run("1w", 0.2), run("1mo", 0.2),
                                                                         run("1w", 0.1)])}
    assert diffs["request.training_frequency"] == ["1w", "1mo", "1w"]
    assert diffs["parameters.portfolio.long_short_quantile"] == [0.2, 0.2, 0.1]
    assert "window.start" not in diffs and "candidate_strategy.id" not in diffs and not any(
        k.startswith("request.labels") for k in diffs)


# ── application + web (SQLite, fake project manager) ─────────────────────────────────────────────────────────────

class ClassifierManager(evaluation_tests.FakeManager):
    """The evaluation fake plus a classifier report (prediction quality, quintiles); the quantile per side moves the
    Sharpe; a quantile of 0.33 fails like a backtest without market data."""

    def run(self):
        quantile = float(self.native["csm"]["training"]["long_short_quantile"])
        if abs(quantile - 0.33) < 1e-9:
            raise RuntimeError("no market data for the requested window")
        out = super().run()
        report = out["report"]
        report.table_performance["Sharpe"] += quantile
        report.table_prediction = pd.DataFrame({"Value": {"Mean AUC (vs realised above-median)": 0.5 + quantile / 10,
                                                          "Accuracy (prob. above / below the median)": 0.51,
                                                          "Decisions evaluated": 5}})
        report.table_quintiles = pd.DataFrame({"Cumulative return": [-0.01, 0.0, 0.01, 0.02, 0.03 + quantile],
                                               "Sharpe": [-0.5, 0.0, 0.4, 0.8, 1.2]},
                                              index=["Q1", "Q2", "Q3", "Q4", "Q5"])
        out["report"] = report
        return out


@pytest.fixture
def research(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(evaluation_tests, "FakeManager", ClassifierManager)
    return env


def _sweep(ctx, experiment_id, run=True, **form):
    s = ctx.services()
    evaluation = s.research.add_sweep(experiment_id, ctx.strategy_id, {"name": "sweep", **_window(ctx), **form})
    s.session.close()
    if run:
        s = ctx.services()
        s.evaluations.run(evaluation.id, pid=1, host="evaluation-test")             # what the worker process does
        s.session.close()
    return evaluation


def test_the_research_lifecycle_end_to_end(research):
    ctx = research
    s = ctx.services()
    experiment = s.research.create("CSM quantile study", "end_to_end", description="does a narrower book help?",
                                   project="cross_sectional")
    with pytest.raises(ValueError, match="already exists"):
        s.research.create("CSM quantile study", "model")
    assert s.research.progress(experiment.id)["status"] == "draft"
    before = s.strategies.get(ctx.strategy_id).content_hash
    s.session.close()

    # a sweep: 2 training frequencies x 2 quantiles = 4 runs, each on its own candidate strategy
    _sweep(ctx, experiment.id, training_frequency=["1w", "1mo"],
           parameters="portfolio.long_short_quantile: 0.1, 0.2")
    s = ctx.services()
    runs = s.research.runs(experiment.id)
    assert [r["number"] for r in runs] == [1, 2, 3, 4] and {r["status"] for r in runs} == {"succeeded"}
    assert s.research.progress(experiment.id)["status"] == "completed"
    assert s.strategies.get(ctx.strategy_id).content_hash == before                 # the strategy never changes
    r = next(r for r in runs if r["configuration"].training_frequency == "1mo"
             and r["configuration"].parameters == {"portfolio.long_short_quantile": 0.1})
    candidate = s.strategies.get(r["configuration"].candidate_strategy_id)
    assert candidate.section("portfolio")["long_short_quantile"] == 0.1
    assert candidate.section("training")["retrain_every_days"] == 30
    snap = r["configuration"].snapshot
    assert snap["parameters"] == {"portfolio.long_short_quantile": 0.1}
    assert snap["research_experiment_id"] == experiment.id and snap["candidate_strategy"]["content_hash"]
    assert r["metrics"]["Sharpe"] > 1 and r["classification"]["Mean AUC (vs realised above-median)"] == 0.51
    assert r["quintiles"]["Q5"]["Cumulative return"] == pytest.approx(0.13)
    assert "long_short_quantile=0.1" in r["description"]

    # compare and rank: the highest Sharpe is monthly retraining with the wider book; lowest drawdown differs
    ids = [x["configuration"].id for x in runs]
    c = s.comparison.compare(ids, metric="Sharpe")
    assert c["ranking"][0]["run"]["configuration"].training_frequency == "1mo"
    assert c["ranking"][0]["run"]["configuration"].parameters == {"portfolio.long_short_quantile": 0.2}
    fields = {d["field"] for d in c["differences"]}
    assert {"request.training_frequency", "parameters.portfolio.long_short_quantile"} <= fields
    assert "Mean AUC (vs realised above-median)" in c["classification"] and c["quintiles"] == ["Q1", "Q2", "Q3",
                                                                                              "Q4", "Q5"]
    assert not [w for w in c["warnings"] if "uncommitted" not in w]           # same period, capital, experiment

    # duplicate run 1 with another quantile, run it: a 5th run in the same experiment
    form = s.research.duplicate_form(experiment.id, runs[0]["configuration"].id)
    assert form["training_frequency"] == ["1w"] and "long_short_quantile: 0.1" in form["parameters"]
    s.session.close()
    _sweep(ctx, experiment.id, **{**{k: v for k, v in form.items() if k != "strategy_id"},
                                  "parameters": "portfolio.long_short_quantile: 0.15"})
    s = ctx.services()
    runs = s.research.runs(experiment.id)
    assert len(runs) == 5 and runs[-1]["configuration"].parameters == {"portfolio.long_short_quantile": 0.15}

    # reproduce run 2: a NEW run on the same locked candidate, same metrics, the original untouched
    original = runs[1]
    evaluation, rerun = s.research.rerun(experiment.id, original["configuration"].id)
    with pytest.raises(ValueError, match="already pending or running"):
        s.research.rerun(experiment.id, original["configuration"].id)             # double click
    s.session.close()
    s = ctx.services()
    s.evaluations.run(evaluation.id, pid=1, host="evaluation-test")
    runs = s.research.runs(experiment.id)
    again = runs[-1]
    assert len(runs) == 6 and again["reproduces"] == original["configuration"].id
    assert again["configuration"].candidate_strategy_id == original["configuration"].candidate_strategy_id
    assert again["execution"].id != original["execution"].id
    assert again["metrics"] == original["metrics"]
    assert again["configuration"].snapshot["reproduces_configuration_id"] == original["configuration"].id
    assert s.research.run(experiment.id, original["configuration"].id)["execution"].id == original["execution"].id

    # list and dashboard
    rows = s.research.summaries(metric="Sharpe")
    assert rows[0]["experiment"].id == experiment.id and rows[0]["runs"] == 6 and rows[0]["best"]
    assert s.research.summaries(experiment_type="factor") == []
    assert s.research.summaries(query="narrower")[0]["experiment"].id == experiment.id
    d = s.research.dashboard()
    assert (d["experiments"], d["runs"], d["running"], d["failed"]) == (1, 6, 0, 0)
    assert d["backtests"] == {"succeeded": 6}
    s.session.close()


def test_a_failed_backtest_fails_its_run_only(research):
    ctx = research
    s = ctx.services()
    experiment = s.research.create("failure", "strategy")
    s.session.close()
    _sweep(ctx, experiment.id, parameters="portfolio.long_short_quantile: 0.2, 0.33")
    s = ctx.services()
    runs = s.research.runs(experiment.id)
    assert sorted(r["status"] for r in runs) == ["failed", "succeeded"]
    failed = next(r for r in runs if r["status"] == "failed")
    assert "no market data" in (failed["execution"].error or "") and failed["error"]
    assert s.research.progress(experiment.id)["status"] == "completed_with_errors"
    assert s.research.dashboard()["failed_experiments"][0]["experiment"].id == experiment.id
    s.session.close()


def test_invalid_sweeps_are_refused_before_anything_is_stored(research):
    ctx = research
    s = ctx.services()
    experiment = s.research.create("validation", "model")
    window = _window(ctx)
    with pytest.raises(EvaluationInvalid) as e:
        s.research.add_sweep(experiment.id, ctx.strategy_id, {"name": "x", **window,
                                                              "parameters": "portfolio.no_such_field: 1"})
    assert "not a setting" in " ".join(e.value.problems)
    with pytest.raises(EvaluationInvalid) as e:
        s.research.add_sweep(experiment.id, ctx.strategy_id, {"name": "x", **window,
                                                              "parameters": "portfolio.long_short_quantile: 0.9"})
    assert "0.9" in " ".join(e.value.problems)                                       # above the field's maximum
    with pytest.raises(SweepNeedsConfirmation):
        s.research.add_sweep(experiment.id, ctx.strategy_id, {
            "name": "big", **window, "training_frequency": ["1d", "1w", "1mo", "3mo"],
            "parameters": "portfolio.long_short_quantile: 0.1, 0.15, 0.2, 0.25"})        # 16 runs
    assert s.research.sweeps(experiment.id) == [] and s.research.runs(experiment.id) == []
    evaluation = s.research.add_sweep(experiment.id, ctx.strategy_id, {
        "name": "big", **window, "training_frequency": ["1d", "1w", "1mo", "3mo"], "confirm": "yes",
        "parameters": "portfolio.long_short_quantile: 0.1, 0.15, 0.2, 0.25"}, start=False)
    assert evaluation.grid.count == 16 and len(s.research.runs(experiment.id)) == 16
    s.session.close()


def test_model_reuse_is_a_recorded_setting_of_the_run(research):
    ctx = research
    s = ctx.services()
    experiment = s.research.create("reuse", "model")
    s.session.close()
    _sweep(ctx, experiment.id, reuse_models="on")
    s = ctx.services()
    run = s.research.runs(experiment.id)[0]
    assert run["configuration"].parameters == {"training.own_models_only": False}
    candidate = s.strategies.get(run["configuration"].candidate_strategy_id)
    assert s.strategies.native_config(candidate)["own_models_only"] is False
    own = s.strategies.native_config(s.strategies.get(ctx.strategy_id))
    assert own["own_models_only"] is True                                          # the default: train its own
    assert s.research.duplicate_form(experiment.id, run["configuration"].id)["reuse_models"] is True
    s.session.close()


def test_an_interrupted_sweep_is_recovered_and_resumed(research):
    ctx = research
    s = ctx.services()
    experiment = s.research.create("interrupted", "strategy")
    s.session.close()
    evaluation = _sweep(ctx, experiment.id, run=False, parameters="portfolio.long_short_quantile: 0.1, 0.2")
    s = ctx.services()
    ctx.clock.now = ctx.clock.now.replace(year=2027)                              # past the start-up grace
    s.evaluations.recover()                                                       # worker pid 4242 is not alive
    assert s.evaluations.get(evaluation.id).status == "failed"
    s.research.resume_sweep(experiment.id, evaluation.id)
    s.session.close()
    s = ctx.services()
    assert s.evaluations.run(evaluation.id, pid=2, host="evaluation-test").status == "completed"
    assert s.research.progress(experiment.id)["status"] == "completed"
    with pytest.raises(LookupError):
        s.research.cancel_sweep(experiment.id + 1, evaluation.id)
    s.session.close()


def test_the_research_pages(research, monkeypatch):
    ctx = research
    client = ctx.client
    r = client.post("/research/experiments", data={"name": "web study", "experiment_type": "end_to_end",
                                                   "description": "pages", "project": "cross_sectional"})
    assert r.status_code == 302
    experiment_id = int(r.headers["Location"].rstrip("/").split("/")[-1])
    assert client.post("/research/experiments", data={"name": "web study", "experiment_type": "model"}
                       ).status_code == 400
    page = client.get(f"/research/experiments/{experiment_id}/sweeps/new?strategy_id={ctx.strategy_id}")
    assert page.status_code == 200 and "portfolio.long_short_quantile" in page.get_data(as_text=True)
    form = {"strategy_id": str(ctx.strategy_id), "name": "web sweep", **_window(ctx), "training_frequency": ["1w"],
            "parameters": "portfolio.long_short_quantile: 0.1, 0.2"}
    preview = client.post(f"/research/experiments/{experiment_id}/sweeps", data={**form, "action": "preview"})
    assert preview.status_code == 200 and "<b>2</b> run(s)" in preview.get_data(as_text=True)
    created = client.post(f"/research/experiments/{experiment_id}/sweeps", data={**form, "action": "run"})
    assert created.status_code == 302 and ctx.evaluation_runner.started                 # a worker, not the request
    bad = client.post(f"/research/experiments/{experiment_id}/sweeps",
                      data={**form, "action": "run", "parameters": "nope.field: 1"})
    assert bad.status_code == 400 and "not a setting" in bad.get_data(as_text=True)

    s = ctx.services()
    evaluation = s.research.sweeps(experiment_id)[0]
    s.session.close()
    s = ctx.services()
    s.evaluations.run(evaluation.id, pid=1, host="evaluation-test")
    ids = [r["configuration"].id for r in s.research.runs(experiment_id)]
    s.session.close()

    for url in ("/research/dashboard", "/research/experiments", "/research/experiments?type=model&sort=best",
                f"/research/experiments/{experiment_id}", f"/research/experiments/{experiment_id}?sort=metric&metric=MDD",
                f"/research/experiments/{experiment_id}/runs/{ids[0]}",
                f"/research/experiments/{experiment_id}/edit",
                f"/research/experiments/{experiment_id}/sweeps/new?from_run={ids[0]}"):
        assert client.get(url).status_code == 200, url
    detail = client.get(f"/research/experiments/{experiment_id}/runs/{ids[0]}").get_data(as_text=True)
    assert "Configuration snapshot" in detail and "Mean AUC" in detail and "long_short_quantile" in detail
    assert client.get(f"/research/experiments/{experiment_id}/status").get_json()["status"] == "completed"
    # the fake manager stores no report file (the CSM manager does): serve one, as the evaluation page test does
    report = ClassifierManager({"retrain_every_days": 7, "csm": {"universe": {"tickers": ["A"]},
                                                                 "training": {"long_short_quantile": 0.2}}}).run()
    monkeypatch.setattr(type(ctx.services().experiments), "report",
                        lambda self, experiment_id: (None, report["report"], None))
    compare = client.get(f"/research/experiments/compare?run={ids[0]}&run={ids[1]}&metric=Sharpe")
    text = compare.get_data(as_text=True)
    assert compare.status_code == 200 and "Configuration differences" in text and "data:image/png;base64" in text
    assert "parameters.portfolio.long_short_quantile" in text
    rerun = client.post(f"/research/experiments/{experiment_id}/runs/{ids[0]}/rerun")
    assert rerun.status_code == 302
    edited = client.post(f"/research/experiments/{experiment_id}/edit",
                         data={"name": "web study (renamed)", "experiment_type": "model", "description": "",
                               "project": ""})
    assert edited.status_code == 302
    assert client.get(f"/research/experiments/{experiment_id + 99}").status_code == 404
    # the existing pages still work
    assert client.get("/strategies/").status_code == 200
    assert client.get(f"/strategies/{ctx.strategy_id}/evaluations/{evaluation.id}").status_code == 200


# ── persistence contract (SQLite and, with DB_NAME=*_test, SQL Server) ─────────────────────────────────────────────

def test_the_experiment_repository_on_each_backend(backend):
    from src.infrastructure.repositories.local_repo.research.research_experiment_repository import (
        ResearchExperimentRepository,
    )
    session = backend.session()
    try:
        repo = ResearchExperimentRepository(session)
        kept = repo.add(ResearchExperiment("kept", "factor", description="d", project="p"))
        hidden = repo.add(ResearchExperiment("hidden", "model"))
        hidden.archive(datetime(2026, 12, 14))
        repo.update(hidden)
        assert [e.name for e in repo.get_all()] == ["kept"]                  # archived filter (SQL Server: = 0)
        assert [e.name for e in repo.get_all(include_archived=True)] == ["hidden", "kept"]
        assert repo.get_by_name("kept").id == kept.id and repo.get_by_id(hidden.id).archived is True
        with pytest.raises(Exception):
            repo.add(ResearchExperiment("kept", "model"))                    # names are unique
        assert repo.get_by_name("kept").description == "d"                    # rolled back, still usable
    finally:
        session.close()
