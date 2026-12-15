"""
ExperimentComparisonService — compare runs of one or several experiments on standardised metrics.

Every run reports the same headline metrics (its project report's performance row: Sharpe, E[Return], Vol., MDD,
Sortino, Calmar, Ave. Turnover, Hit Rate, ...), its classification quality when the model is a classifier (mean AUC,
accuracy, top-minus-bottom spread and its t-stat) and its score-quintile returns. Runs with different models,
strategies, universes or schedules are therefore comparable on these numbers; what differs between them is listed
from their immutable snapshots, and what makes a comparison doubtful is said (warnings, never refusals).

"Best" is always relative to a chosen metric and its direction (a lower drawdown, volatility or turnover is better);
the highest return is not assumed to be the best configuration.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.domain.entities.backtest.run_comparison import flatten

METRIC_ORDER = ("Sharpe", "E[Return]", "Vol.", "MDD", "Sortino", "Calmar", "Ave. Turnover", "Hit Rate",
                "Ave. P / Ave. L", "Downside Deviation")
LOWER_IS_BETTER = {"Vol.", "MDD", "Downside Deviation", "Ave. Turnover"}
CLASSIFICATION_ORDER = ("Mean AUC (vs realised above-median)", "Accuracy (prob. above / below the median)",
                        "Share of decisions with AUC > 0.5", "t-stat of the spread", "Decisions evaluated")
# criteria offered for "best configuration": risk-adjusted, drawdown, classification, turnover, return
RANKING_METRICS = ("Sharpe", "Sortino", "Calmar", "MDD", "Vol.", "Ave. Turnover", "E[Return]",
                   "Mean AUC (vs realised above-median)", "Accuracy (prob. above / below the median)",
                   "t-stat of the spread")
# snapshot parts whose differences are listed (the rest is identity: ids, names of the candidate copies)
_DIFF_KEYS = ("request", "parameters", "window", "stock_universe", "factor_universe", "source_strategy",
              "candidate_strategy.sections", "candidate_strategy.strategy_type", "code")


def lower_is_better(metric: str) -> bool:
    return metric in LOWER_IS_BETTER


def metric_value(run: Dict[str, Any], metric: str) -> Optional[float]:
    """A run's value of a metric: its performance metrics first, then its classification metrics."""
    for source in ("metrics", "classification"):
        value = (run.get(source) or {}).get(metric)
        if isinstance(value, (int, float)) and value == value:
            return float(value)
    return None


def rank(runs: List[Dict[str, Any]], metric: str) -> List[Dict[str, Any]]:
    """Succeeded runs with a value of ``metric``, best first (direction of the metric)."""
    valued = [(r, metric_value(r, metric)) for r in runs if r.get("status") == "succeeded"]
    valued = [(r, v) for r, v in valued if v is not None]
    valued.sort(key=lambda rv: rv[1], reverse=not lower_is_better(metric))
    return [{"run": r, "value": v, "rank": i} for i, (r, v) in enumerate(valued, start=1)]


def best_run(runs: List[Dict[str, Any]], metric: str) -> Optional[Dict[str, Any]]:
    ranked = rank(runs, metric)
    return ranked[0] if ranked else None


def _ordered(found, order) -> List[str]:
    return [m for m in order if m in found] + sorted(set(found) - set(order))


def snapshot_view(run: Dict[str, Any]) -> Dict[str, Any]:
    """The flattened, comparable part of a run's snapshot."""
    snapshot = run["configuration"].snapshot or {}
    flat = flatten(snapshot)
    return {k: v for k, v in flat.items() if any(k == p or k.startswith(p + ".") for p in _DIFF_KEYS)
            and not k.startswith("request.labels")}


def configuration_differences(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every snapshot field whose value is not the same in all runs: {field, values (one per run)}."""
    views = [snapshot_view(r) for r in runs]
    keys = sorted(set().union(*views)) if views else []
    out = []
    for key in keys:
        values = [v.get(key) for v in views]
        if len({repr(v) for v in values}) > 1:
            out.append({"field": key, "values": values})
    return out


class ExperimentComparisonService:

    def __init__(self, experiment_service):
        """``experiment_service``: ResearchExperimentService (runs and their reports)."""
        self.experiments = experiment_service

    def runs(self, configuration_ids: List[int]) -> List[Dict[str, Any]]:
        """The runs of these configurations, from whichever experiments they belong to, in the order given."""
        wanted = [int(i) for i in configuration_ids]
        evaluations = self.experiments.evaluations
        experiment_ids = set()
        for cid in wanted:
            c = evaluations.configurations.get_by_id(cid)
            if c is None:
                raise LookupError(f"run (configuration {cid}) does not exist")
            evaluation = evaluations.get(c.evaluation_id)
            if evaluation.experiment_id is None:
                raise LookupError(f"configuration {cid} is not a run of a research experiment")
            experiment_ids.add(evaluation.experiment_id)
        by_id = {}
        for experiment_id, runs in self.experiments._runs_of(experiment_ids).items():
            experiment = self.experiments.get(experiment_id)
            for r in runs:
                by_id[r["configuration"].id] = {**r, "experiment": experiment}
        return [by_id[cid] for cid in wanted if cid in by_id]

    def compare(self, configuration_ids: List[int], metric: str = "Sharpe") -> Dict[str, Any]:
        runs = self.runs(configuration_ids)
        metrics = _ordered({m for r in runs for m in r["metrics"]}, METRIC_ORDER)
        classification = _ordered({m for r in runs for m in r["classification"]}, CLASSIFICATION_ORDER)
        quintiles = sorted({q for r in runs for q in r["quintiles"]})
        warnings = []
        if len({(str(r["evaluation"].evaluation_start), str(r["evaluation"].evaluation_end)) for r in runs}) > 1:
            warnings.append("the runs cover different backtest periods: their metrics are not measured on the same "
                            "sessions")
        if len({r["evaluation"].initial_capital for r in runs}) > 1:
            warnings.append("the runs start with different capital")
        not_done = [r["number"] for r in runs if r["status"] != "succeeded"]
        if not_done:
            warnings.append(f"run(s) {', '.join(map(str, not_done))} did not succeed: they have no (or partial) "
                            f"results")
        commits = {r["commit"] for r in runs if r["commit"]}
        if len(commits) > 1:
            warnings.append(f"the runs were produced by {len(commits)} different code versions")
        if any(((r["configuration"].snapshot or {}).get("code") or {}).get("dirty") for r in runs):
            warnings.append("a run was produced from uncommitted code: it may not be reproducible")
        if len({r["experiment"].id for r in runs}) > 1:
            warnings.append("the runs belong to different experiments")
        available = [m for m in RANKING_METRICS if m in metrics or m in classification]
        if metric not in available and available:
            metric = available[0]
        return {"runs": runs, "metrics": metrics, "classification": classification, "quintiles": quintiles,
                "differences": configuration_differences(runs), "warnings": warnings, "metric": metric,
                "ranking": rank(runs, metric), "ranking_metrics": available,
                "lower_is_better": lower_is_better(metric),
                "registry_run_ids": [r["backtest_run"].id for r in runs if r["backtest_run"] is not None]}

    def cumulative(self, runs: List[Dict[str, Any]]):
        """{label: cumulative return series} of the runs' reports, plus notes for runs without one."""
        series, notes = {}, []
        for r in runs:
            s, n = self.experiments.evaluations.cumulative(r["evaluation"].id, [r["configuration"].id])
            for _, values in s.items():
                series[f"run {r['number']} · {r['experiment'].name[:30]} · {r['description'][:60]}"] = values
            notes += [f"run {r['number']}: {x}" for x in n]
        return series, notes
