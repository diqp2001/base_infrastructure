"""
ResearchExperimentService — the research lifecycle on top of the existing strategy evaluation machinery.

    create experiment ─> add sweeps (strategy + grid) ─> worker runs each configuration (= one experiment RUN) as a
    strategy experiment (project manager -> model training -> Misbuffet backtest -> report) ─> results ─> compare ─>
    duplicate with other parameters / re-run (reproduce) ─> ...

Nothing is executed here: sweeps are created and started through StrategyEvaluationService (its own detached worker
process per sweep, one backtest at a time because of the shared IBKR client), runs are read from the evaluation
configurations, their StrategyExperiment (report summary, provenance) and their backtest_runs row (registry: equity,
series, linked ML models). The experiment's status is derived from its runs.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional

from src.domain.entities.research.experiment import (
    EXPERIMENT_TYPES,
    ResearchExperiment,
    experiment_status,
)
from src.domain.entities.strategy.strategy_evaluation import format_parameter_axes

# a sweep above this many runs needs an explicit confirmation; above MAX_RUNS_PER_SWEEP it is refused
CONFIRM_ABOVE = 12
MAX_RUNS_PER_SWEEP = 200
DEFAULT_RANK_METRIC = "Sharpe"


class SweepTooLarge(ValueError):
    """More runs than one sweep may create."""


class SweepNeedsConfirmation(ValueError):
    def __init__(self, count: int):
        super().__init__(f"this sweep creates {count} runs (more than {CONFIRM_ABOVE}): confirm to create them")
        self.count = count


class ResearchExperimentService:

    def __init__(self, experiments, evaluation_service, backtest_runs=None, model_links=None,
                 clock: Callable[[], datetime] = datetime.utcnow):
        """``experiments``: ResearchExperimentPort; ``evaluation_service``: StrategyEvaluationService (sweeps, runs,
        workers); ``backtest_runs``: BacktestRunRepository (registry rows, optional); ``model_links``:
        BacktestRunModelRepository (models a run used, optional)."""
        self.experiments = experiments
        self.evaluations = evaluation_service
        self.backtest_runs = backtest_runs
        self.model_links = model_links
        self.clock = clock

    # ================================================================================================================
    # experiments
    # ================================================================================================================
    def create(self, name: str, experiment_type: str, description: str = "", project: Optional[str] = None,
               created_by: Optional[str] = None) -> ResearchExperiment:
        experiment = ResearchExperiment(name=name, experiment_type=experiment_type, description=description,
                                        project=project, created_by=created_by, created_at=self.clock())
        if self.experiments.get_by_name(experiment.name) is not None:
            raise ValueError(f"an experiment named '{experiment.name}' already exists")
        return self.experiments.add(experiment)

    def get(self, experiment_id: int) -> ResearchExperiment:
        experiment = self.experiments.get_by_id(experiment_id)
        if experiment is None:
            raise LookupError(f"research experiment {experiment_id} does not exist")
        return experiment

    def edit(self, experiment_id: int, **fields) -> ResearchExperiment:
        experiment = self.get(experiment_id)
        name = fields.get("name")
        if name is not None and name.strip() != experiment.name:
            other = self.experiments.get_by_name(name.strip())
            if other is not None and other.id != experiment.id:
                raise ValueError(f"an experiment named '{name.strip()}' already exists")
        experiment.edit(self.clock(), **{k: v for k, v in fields.items()
                                         if k in ("name", "description", "experiment_type", "project")})
        return self.experiments.update(experiment)

    def archive(self, experiment_id: int) -> ResearchExperiment:
        experiment = self.get(experiment_id)
        if any(r["status"] in ("pending", "running") for r in self.runs(experiment_id)):
            raise ValueError("an experiment with pending or running runs cannot be archived: cancel its sweeps first")
        experiment.archive(self.clock())
        return self.experiments.update(experiment)

    # ================================================================================================================
    # sweeps (each one creates runs)
    # ================================================================================================================
    def sweeps(self, experiment_id: int) -> list:
        return self.evaluations.evaluations.get_by_experiments([experiment_id])

    def add_sweep(self, experiment_id: int, strategy_id: int, form: Dict[str, Any], start: bool = True):
        """A sweep of one strategy: every combination of the selected options becomes a run. The form is the
        evaluation form (frequencies, universes, ``parameters`` text, ``reuse_models``, period, capital, name).
        More than CONFIRM_ABOVE runs needs ``confirm``; more than MAX_RUNS_PER_SWEEP is refused."""
        experiment = self.get(experiment_id)
        if experiment.archived:
            raise ValueError(f"experiment '{experiment.name}' is archived")
        grid, info = self.evaluations.build_request(strategy_id, form)          # EvaluationInvalid lists problems
        if grid.count > MAX_RUNS_PER_SWEEP:
            raise SweepTooLarge(f"{grid.count} runs: at most {MAX_RUNS_PER_SWEEP} per sweep (narrow the grid or "
                                f"split it into several sweeps)")
        if grid.count > CONFIRM_ABOVE and str(form.get("confirm") or "") not in ("1", "yes", "on", "true"):
            raise SweepNeedsConfirmation(grid.count)
        return self.evaluations.create(strategy_id, grid, info["name"], info["window"],
                                       description=info["description"], start=start, experiment_id=experiment.id)

    def preview(self, strategy_id: int, form: Dict[str, Any]) -> Dict[str, Any]:
        """How many runs the form would create and how long they would take (no write)."""
        grid, info = self.evaluations.build_request(strategy_id, form)
        strategy = self.evaluations.strategies.get(strategy_id)
        minutes = self.evaluations.minutes_per_run(strategy.strategy_type)
        return {"count": grid.count, "sizes": grid.sizes, "minutes_per_run": minutes,
                "hours": round(grid.count * minutes / 60.0, 1) if minutes else None,
                "needs_confirmation": grid.count > CONFIRM_ABOVE, "too_many": grid.count > MAX_RUNS_PER_SWEEP}

    def cancel_sweep(self, experiment_id: int, evaluation_id: int):
        self._sweep_of(experiment_id, evaluation_id)
        return self.evaluations.cancel(evaluation_id)

    def resume_sweep(self, experiment_id: int, evaluation_id: int):
        self._sweep_of(experiment_id, evaluation_id)
        return self.evaluations.resume(evaluation_id)

    def _sweep_of(self, experiment_id: int, evaluation_id: int):
        evaluation = self.evaluations.get(evaluation_id)
        if evaluation.experiment_id != experiment_id:
            raise LookupError(f"sweep {evaluation_id} is not part of experiment {experiment_id}")
        return evaluation

    def rerun(self, experiment_id: int, configuration_id: int, start: bool = True):
        """Reproduce a run (its saved configuration on its locked candidate strategy): a new run, the original kept."""
        self.run(experiment_id, configuration_id)                    # belongs to the experiment, else LookupError
        return self.evaluations.rerun(configuration_id, start=start)

    def duplicate_form(self, experiment_id: int, configuration_id: int) -> Dict[str, Any]:
        """The sweep form pre-filled with a run's configuration, to change some parameters and run it again."""
        run = self.run(experiment_id, configuration_id)
        c, evaluation = run["configuration"], run["evaluation"]
        reuse_path = None
        try:
            reuse_path = self.evaluations.reuse_parameter(self.evaluations.strategies.get(evaluation.strategy_id))
        except LookupError:
            pass
        parameters = {k: [v] for k, v in c.parameters.items() if k != reuse_path}
        return {"strategy_id": evaluation.strategy_id, "name": f"{evaluation.name} #{c.position} (copy)",
                "description": f"Duplicated from run {run['number']} (configuration {c.id})",
                "model_type": [c.model_type or ""], "training_frequency": [c.training_frequency or ""],
                "trading_frequency": [c.trading_frequency or ""],
                "stock_universe_id": [str(c.stock_universe_id or "")],
                "factor_universe_id": [str(c.factor_universe_id or "")],
                "parameters": format_parameter_axes(parameters),
                "reuse_models": bool(reuse_path and c.parameters.get(reuse_path) is False),
                "start": str(evaluation.evaluation_start), "end": str(evaluation.evaluation_end),
                "initial_capital": str(int(evaluation.initial_capital))}

    # ================================================================================================================
    # runs
    # ================================================================================================================
    def runs(self, experiment_id: int) -> List[Dict[str, Any]]:
        return self._runs_of([experiment_id]).get(experiment_id, [])

    def _runs_of(self, experiment_ids: Iterable[int]) -> Dict[int, List[Dict[str, Any]]]:
        """{experiment id: its runs, numbered 1.. in creation order} with metrics and registry links (few queries)."""
        evaluations = self.evaluations.evaluations.get_by_experiments(list(experiment_ids))
        by_id = {e.id: e for e in evaluations}
        repo = self.evaluations.configurations
        configurations = repo.get_by_evaluations(list(by_id)) if by_id else []
        executions = self.evaluations._experiments(c.experiment_id for c in configurations)
        registry = (self.backtest_runs.get_by_strategy_experiments(executions)
                    if self.backtest_runs is not None and executions else {})
        universes = self.evaluations._universes() if configurations else {}
        strategies: Dict[int, Any] = {}
        out: Dict[int, List[Dict[str, Any]]] = {}
        for c in configurations:
            evaluation = by_id[c.evaluation_id]
            if evaluation.strategy_id not in strategies:
                try:
                    strategies[evaluation.strategy_id] = self.evaluations.strategies.get(evaluation.strategy_id)
                except LookupError:
                    strategies[evaluation.strategy_id] = None
            execution = executions.get(c.experiment_id)
            summary = (execution.summary if execution is not None else {}) or {}
            labels = self.evaluations.labels(c, universes)
            out.setdefault(evaluation.experiment_id, []).append({
                "configuration": c, "evaluation": evaluation, "strategy": strategies[evaluation.strategy_id],
                "execution": execution, "backtest_run": registry.get(c.experiment_id), "labels": labels,
                "description": self.evaluations.describe(c, labels), "status": c.status,
                "metrics": dict(summary.get("metrics") or {}),
                "classification": dict(summary.get("classification") or {}),
                "quintiles": dict(summary.get("quintiles") or {}),
                "started_at": c.started_at, "completed_at": c.completed_at,
                "duration": (c.completed_at - c.started_at) if c.started_at and c.completed_at else None,
                "error": c.error, "commit": (c.snapshot.get("code") or {}).get("commit"),
                "reproduces": c.source_configuration_id})
        for runs in out.values():
            for number, r in enumerate(sorted(runs, key=lambda r: (r["evaluation"].id, r["configuration"].position)),
                                       start=1):
                r["number"] = number
        return out

    def run(self, experiment_id: int, configuration_id: int) -> Dict[str, Any]:
        for r in self.runs(experiment_id):
            if r["configuration"].id == configuration_id:
                return r
        raise LookupError(f"run (configuration {configuration_id}) is not part of experiment {experiment_id}")

    def run_detail(self, experiment_id: int, configuration_id: int) -> Dict[str, Any]:
        """One run with its snapshot, execution timeline, artifacts, linked models and the end of its log."""
        r = dict(self.run(experiment_id, configuration_id))
        c, execution = r["configuration"], r["execution"]
        timeline = [("Sweep created", r["evaluation"].created_at), ("Run started", c.started_at)]
        if execution is not None:
            timeline += [("Backtest queued", execution.created_at), ("Backtest started", execution.started_at),
                         ("Backtest finished", execution.finished_at)]
        timeline.append((f"Run {c.status}", c.completed_at))
        r["timeline"] = [(label, at) for label, at in timeline if at is not None]
        provenance = (execution.provenance if execution is not None else {}) or {}
        r["artifacts"] = provenance.get("artifacts") or []
        r["provenance"] = provenance
        r["models"] = []
        if self.model_links is not None and r["backtest_run"] is not None:
            try:
                r["models"] = self.model_links.get_by_run(r["backtest_run"].id)
            except Exception:                                       # registry tables missing: show the rest
                r["models"] = []
        r["log_tail"] = _tail(getattr(execution, "log_path", None)) if execution is not None else None
        return r

    def progress(self, experiment_id: int) -> Dict[str, Any]:
        """Polled while runs are active: counts per status and the run in progress."""
        runs = self.runs(experiment_id)
        counts = Counter(r["status"] for r in runs)
        current = next((r for r in runs if r["status"] == "running"), None)
        done = sum(n for s, n in counts.items() if s not in ("pending", "running"))
        return {"status": experiment_status(r["status"] for r in runs), "total": len(runs), "done": done,
                "counts": dict(counts), "percent": round(100.0 * done / len(runs), 1) if runs else 0.0,
                "current": {"number": current["number"], "configuration_id": current["configuration"].id,
                            "description": current["description"]} if current else None}

    # ================================================================================================================
    # lists and dashboard
    # ================================================================================================================
    def summaries(self, experiment_type: Optional[str] = None, status: Optional[str] = None,
                  query: Optional[str] = None, sort: str = "updated", metric: str = DEFAULT_RANK_METRIC,
                  include_archived: bool = False) -> List[Dict[str, Any]]:
        """The experiment list: runs, latest run, derived status, best run by ``metric``; filtered and sorted."""
        rows = self._summaries(include_archived, metric)[0]
        return self._filter_sort(rows, experiment_type, status, query, sort, metric)

    def _summaries(self, include_archived: bool, metric: str):
        from src.application.services.research_experiments.experiment_comparison_service import best_run
        experiments = self.experiments.get_all(include_archived=include_archived)
        runs = self._runs_of(e.id for e in experiments) if experiments else {}
        rows = []
        for e in experiments:
            mine = runs.get(e.id, [])
            latest = max(mine, key=lambda r: (r["started_at"] or r["evaluation"].created_at or datetime.min,
                                              r["number"]), default=None)
            row = {"experiment": e, "runs": len(mine), "status": experiment_status(r["status"] for r in mine),
                   "latest": latest, "best": best_run(mine, metric),
                   "latest_at": (latest["completed_at"] or latest["started_at"] or latest["evaluation"].created_at)
                   if latest else e.created_at,
                   "strategies": sorted({r["strategy"].name for r in mine if r["strategy"] is not None})}
            rows.append(row)
        return rows, runs

    def _filter_sort(self, rows, experiment_type, status, query, sort, metric):
        if experiment_type:
            rows = [r for r in rows if r["experiment"].experiment_type == experiment_type]
        if status:
            rows = [r for r in rows if r["status"] == status]
        if query:
            q = query.lower()
            rows = [r for r in rows if q in r["experiment"].name.lower() or q in r["experiment"].description.lower()
                    or q in (r["experiment"].project or "").lower()]
        if sort == "name":
            rows.sort(key=lambda r: r["experiment"].name.lower())
        elif sort == "runs":
            rows.sort(key=lambda r: r["runs"], reverse=True)
        elif sort == "best":
            from src.application.services.research_experiments.experiment_comparison_service import lower_is_better
            sign = -1.0 if lower_is_better(metric) else 1.0
            rows.sort(key=lambda r: (r["best"] is not None, sign * r["best"]["value"] if r["best"] else 0.0),
                      reverse=True)
        else:
            rows.sort(key=lambda r: r["latest_at"] or datetime.min, reverse=True)
        return rows

    def dashboard(self, days: int = 30, metric: str = DEFAULT_RANK_METRIC) -> Dict[str, Any]:
        """Totals, active / failed work, recent completions and their performance, training and backtest activity."""
        rows, runs = self._summaries(True, metric)
        experiment_of = {r["configuration"].id: row["experiment"] for row in rows
                         for r in runs.get(row["experiment"].id, [])}
        all_runs = [r for row in rows for r in runs.get(row["experiment"].id, [])]
        since = self.clock() - timedelta(days=days)
        recent = sorted([r for r in all_runs if r["status"] == "succeeded" and r["completed_at"]
                         and r["completed_at"] >= since], key=lambda r: r["completed_at"], reverse=True)
        counts = Counter(r["status"] for r in all_runs)
        backtests = Counter()
        for r in all_runs:
            if r["execution"] is not None and r["execution"].created_at and r["execution"].created_at >= since:
                backtests[r["execution"].status] += 1
        trainings = sum(len((r["execution"].provenance or {}).get("artifacts") or [])
                        for r in all_runs if r["execution"] is not None and r["execution"].created_at
                        and r["execution"].created_at >= since)
        return {"experiments": len(rows), "runs": len(all_runs), "running": counts.get("running", 0),
                "pending": counts.get("pending", 0), "failed": counts.get("failed", 0) + counts.get("invalid", 0),
                "running_experiments": [row for row in rows if row["status"] == "running"],
                "failed_experiments": [row for row in rows if row["status"] in ("failed", "completed_with_errors")],
                "recent": [{"run": r, "experiment": experiment_of.get(r["configuration"].id)} for r in recent[:10]],
                "backtests": dict(backtests), "trained_models": trainings, "days": days, "metric": metric,
                "types": EXPERIMENT_TYPES}


def _tail(path: Optional[str], lines: int = 40) -> Optional[str]:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:])
    except OSError:
        return None
