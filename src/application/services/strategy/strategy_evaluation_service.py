"""
StrategyEvaluationService — evaluate one strategy's model over many configurations (training frequency x trading
frequency x stock universe x factor universe), compare them, and adopt one only when asked.

An orchestration layer over what exists; nothing here trains, backtests, builds portfolios or computes metrics:

    create     checks the selection against the strategy's project (the frequencies it can run, saved universes),
               stores the evaluation and one row per combination, starts the worker process (EvaluationJobRunner)
               and returns at once
    run        (worker) for each configuration in turn:
                 candidate   StrategyDesignService.derive -> a copy of the evaluated strategy (its own name), the
                             configuration's settings applied through the designer (schedule_changes, universe,
                             factors), validated by the project. A configuration that cannot be built or validated is
                             INVALID; the evaluation goes on.
                 run         ExperimentService.launch -> the existing StrategyExperiment of the candidate (worker
                             process, project manager, model training, engine, portfolio rule, report, metrics,
                             backtest_runs row). One experiment at a time (shared IBKR client): the evaluation waits
                             for it, and waits while another experiment runs.
    results    the configurations with the metrics of their experiment's report (summary['metrics']), filtered,
               sorted, paged; a training x trading matrix of one metric; the best configurations
    compare    cumulative returns of the selected configurations' reports (the page draws them)
    use        the strategy's next version with exactly the definition the configuration ran (never automatic)

The evaluated strategy is never modified.
"""

from __future__ import annotations

import os
import socket
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from src.application.services.strategy.experiment_service import REPO_ROOT, STARTUP_GRACE, ExperimentConflict, JobRunner
from src.domain.entities.strategy.frequency import Frequency
from src.domain.entities.strategy.strategy_evaluation import (
    AXES,
    CANCELLED,
    COMPLETED,
    COMPLETED_WITH_ERRORS,
    FAILED,
    MAX_CONFIGURATIONS,
    PENDING,
    RUNNING,
    SUCCEEDED,
    EvaluationGrid,
    StrategyEvaluation,
    StrategyEvaluationConfiguration,
    parse_parameter_axes,
)

DEFAULT_EVALUATIONS_ROOT = REPO_ROOT / "results" / "strategy_evaluations"
POLL_SECONDS = 20
PAGE_SIZE = 50

# frequencies offered as checkboxes (only those the strategy's project can run are shown)
FREQUENCY_MENU = (("minutes", 10), ("minutes", 30), ("hours", 1), ("days", 1), ("weeks", 1), ("weeks", 2),
                  ("months", 1), ("months", 3), ("months", 6), ("months", 12))
_NAMES = {"1d": "Daily", "1w": "Weekly", "2w": "Every 2 weeks", "1mo": "Monthly", "3mo": "Quarterly",
          "6mo": "Semi-annually", "12mo": "Annually", "1h": "Hourly"}

# report metrics (CSM table_performance / STM table_raw columns): the preferred order, and those where lower is better
METRIC_ORDER = ("Sharpe", "E[Return]", "Vol.", "MDD", "Sortino", "Calmar", "Ave. Turnover", "Hit Rate",
                "Ave. P / Ave. L", "Downside Deviation")
LOWER_IS_BETTER = {"Vol.", "MDD", "Downside Deviation", "Ave. Turnover"}
METRIC_LABELS = {"E[Return]": "Return (ann.)", "Vol.": "Volatility", "MDD": "Max drawdown",
                 "Ave. Turnover": "Turnover", "Ave. P / Ave. L": "Avg profit / avg loss"}


def frequency_name(token: Optional[str]) -> str:
    if not token:
        return "current"
    f = Frequency.parse(token)
    return _NAMES.get(token) or (f.label.capitalize() if f else token)


def metric_label(name: str) -> str:
    return METRIC_LABELS.get(name, name)


class EvaluationJobRunner(JobRunner):
    """``python -m src.application.services.strategy.strategy_evaluation_worker <id>``, detached, logging to the
    evaluation's log (the same process launch as the experiments')."""

    def command(self, evaluation) -> List[str]:
        return [self.python, "-m", "src.application.services.strategy.strategy_evaluation_worker", str(evaluation.id)]


class EvaluationInvalid(ValueError):
    """The evaluation request cannot run (each reason in ``problems``)."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class StrategyEvaluationService:

    def __init__(self, evaluations, configurations, strategies, design, experiments, registry,
                 runner: Optional[JobRunner] = None, results_root: Path = DEFAULT_EVALUATIONS_ROOT,
                 clock: Callable[[], datetime] = datetime.utcnow, is_alive: Optional[Callable] = None,
                 host: Optional[str] = None, sleep: Callable[[float], None] = time.sleep,
                 poll_seconds: float = POLL_SECONDS, refresh: Optional[Callable[[], None]] = None):
        """``evaluations`` / ``configurations``: repositories; ``strategies``: StrategyService; ``design``:
        StrategyDesignService; ``experiments``: ExperimentService. ``refresh`` expires the session's cached rows
        (the worker reads what another process wrote)."""
        self.evaluations = evaluations
        self.configurations = configurations
        self.strategies = strategies
        self.design = design
        self.experiments = experiments
        self.registry = registry
        self.runner = runner or EvaluationJobRunner()
        self.results_root = Path(results_root)
        self.clock = clock
        self.is_alive = is_alive or experiments.is_alive
        self.host = host or socket.gethostname()
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.refresh = refresh or (lambda: None)

    # ================================================================================================================
    # options and validation
    # ================================================================================================================
    def _universes(self) -> Dict[int, Dict[str, Any]]:
        """Saved universes {id: {id, name, version, assets, factor_ids}}, without the copies owned by evaluation
        candidates."""
        saved = self.design.universes.saved_universes() if hasattr(self.design.universes, "saved_universes") else []
        hidden = set()
        candidates = self.configurations.candidate_ids() if hasattr(self.configurations, "candidate_ids") else set()
        for strategy_id in candidates:
            s = self.design.strategies.get_by_id(strategy_id)
            if s is not None and s.universe_id:
                hidden.add(s.universe_id)
        return {u["id"]: u for u in saved if u["id"] not in hidden}

    @staticmethod
    def universe_label(u: Optional[Dict[str, Any]]) -> str:
        return f"{u['name']} v{u['version']}" if u else "current"

    def _schema_field(self, strategy, section: str, field: str):
        if not self.registry.has_form(strategy.strategy_type):
            return None
        schema = self.registry.get(strategy.strategy_type).schema().section(section)
        return schema.field(field) if schema is not None else None

    def _form_field(self, strategy, name: str) -> Optional[str]:
        """The project-form section holding a field called ``name`` (None without a form / such field)."""
        if not self.registry.has_form(strategy.strategy_type):
            return None
        for section in self.registry.get(strategy.strategy_type).schema().sections:
            if section.field(name) is not None:
                return section.name
        return None

    def _models(self, strategy) -> List[Optional[str]]:
        """Models the evaluation can switch to: a project form keeps its model in its parameters (current only)."""
        if self.registry.has_form(strategy.strategy_type):
            return [strategy.model_type]
        return self.design.model_choices(strategy) or [strategy.model_type]

    def _frequency_choices(self, slot: Dict[str, Any]) -> List[Dict[str, Any]]:
        units = [u for u, _ in slot["units"]]
        current = slot["current"].token if slot["current"] is not None else None
        if not units or slot["fixed"]:
            return [{"value": "", "label": "current"
                     + (f" ({frequency_name(current)})" if current else "") + " — not a setting of this project",
                     "current": True}]
        tokens = [Frequency(u, n).token for u, n in FREQUENCY_MENU if u in units]
        if current and current not in tokens:
            tokens.append(current)
        return [{"value": t, "label": frequency_name(t), "current": t == current} for t in tokens]

    def options(self, strategy_id: int) -> Dict[str, Any]:
        """What the evaluation form offers for this strategy: models, frequencies the project can run, saved stock
        and factor universes, the strategy's backtest window, its current settings."""
        from src.application.services.strategy.strategy_schedule import schedule
        strategy = self.strategies.get(strategy_id)
        plan = schedule(strategy)
        universes = self._universes()
        stocks = [{"value": "", "label": f"current ({self.current(strategy)['stock_universe']})", "current": True}]
        stocks += [{"value": str(u["id"]), "label": self.universe_label(u),
                    "size": sum(len(v) for v in u["assets"].values())}
                   for u in universes.values() if u["assets"]]
        factors = [{"value": "", "label": f"current ({self.current(strategy)['factor_universe']})", "current": True}]
        candidates = self._factor_candidates(strategy)
        names = self._factor_names() if candidates is not None else {}
        for u in universes.values():
            if not u["factor_ids"]:
                continue
            usable = (len({names.get(i) for i in u["factor_ids"]} & set(candidates)) if candidates is not None
                      else len(u["factor_ids"]))
            factors.append({"value": str(u["id"]), "label": self.universe_label(u), "size": len(u["factor_ids"]),
                            "usable": usable})
        window = self.experiments.default_window(strategy_id)
        return {"strategy": strategy, "models": self._models(strategy),
                "training": self._frequency_choices(plan["training"]), "training_note": plan["training"]["note"],
                "trading": self._frequency_choices(plan["trading"]), "trading_note": plan["trading"]["note"],
                "stock_universes": stocks, "factor_universes": factors,
                "factor_candidates": len(candidates) if candidates is not None else None,
                "window": window, "minutes_per_run": self.minutes_per_run(strategy.strategy_type)}

    def minutes_per_run(self, strategy_type: str) -> Optional[float]:
        """Median duration of this project's finished backtests (for the time estimate), None when none ran."""
        durations = [(e.finished_at - e.started_at).total_seconds() / 60.0
                     for e in self.experiments.repository.get_all()
                     if e.strategy_type == strategy_type and e.status == "succeeded" and e.started_at and e.finished_at]
        return round(statistics.median(durations), 1) if durations else None

    def build_request(self, strategy_id: int, form: Dict[str, Any]) -> Tuple[EvaluationGrid, Dict[str, Any]]:
        """(grid, window and name) parsed from the form; EvaluationInvalid listing every problem."""
        from src.application.services.strategy.backtest_window import BacktestWindow

        def picked(name):
            values = form.get(name)
            if values is None:
                return [None]
            values = values if isinstance(values, (list, tuple)) else [values]
            return [v if v not in ("",) else None for v in values] or [None]
        problems = []
        grid = None
        try:
            parameters = parse_parameter_axes(str(form.get("parameters") or ""))
            if str(form.get("reuse_models") or "").lower() in ("1", "on", "true", "yes"):
                path = self.reuse_parameter(self.strategies.get(strategy_id))
                if path is None:
                    raise ValueError("this project cannot reuse trained models: it always trains its own")
                parameters.setdefault(path, [False])
            grid = EvaluationGrid.of(model_types=picked("model_type"),
                                     training_frequencies=picked("training_frequency"),
                                     trading_frequencies=picked("trading_frequency"),
                                     stock_universe_ids=picked("stock_universe_id"),
                                     factor_universe_ids=picked("factor_universe_id"),
                                     parameters=parameters)
        except (ValueError, LookupError) as e:
            problems.append(str(e))
        window = None
        try:
            window = BacktestWindow.parse(form.get("start"), form.get("end"), form.get("initial_capital"))
        except (ValueError, TypeError) as e:
            problems.append(f"evaluation period: {e}")
        name = str(form.get("name") or "").strip()
        if not name:
            problems.append("give the evaluation a name")
        if grid is not None:
            problems += self.check(strategy_id, grid)
        if problems:
            raise EvaluationInvalid(problems)
        return grid, {"name": name, "description": str(form.get("description") or "").strip(), "window": window}

    def check(self, strategy_id: int, grid: EvaluationGrid) -> List[str]:
        """Problems of a grid for this strategy (empty when it can run): strategy, models, frequencies the project
        can run, universes that exist and have members, factor universes the model can use, size."""
        from src.application.services.strategy.strategy_schedule import schedule_changes
        problems = []
        try:
            strategy = self.strategies.get(strategy_id)
        except LookupError as e:
            return [str(e)]
        if strategy.status == "archived":
            problems.append(f"strategy {strategy_id} is archived")
        models = set(self._models(strategy)) | {strategy.model_type}
        for m in grid.model_types:
            if m is not None and m not in models:
                problems.append(f"model '{m}' is not one this project can train ({', '.join(sorted(map(str, models)))})")
        for token in grid.training_frequencies:
            if token is not None:
                try:
                    schedule_changes(strategy, training=Frequency.parse(token))
                except ValueError as e:
                    problems.append(str(e))
        for token in grid.trading_frequencies:
            if token is not None:
                try:
                    schedule_changes(strategy, trading=Frequency.parse(token))
                except ValueError as e:
                    problems.append(str(e))
        universes = self._universes()
        for uid in grid.stock_universe_ids:
            if uid is None:
                continue
            u = universes.get(uid)
            if u is None or not u["assets"]:
                problems.append(f"stock universe #{uid} does not exist or has no financial asset")
            elif self._schema_field(strategy, "universe", "tickers") is not None and not u["assets"].get("CompanyShare"):
                problems.append(f"stock universe {self.universe_label(u)} has no company share: this project "
                                f"trades company shares")
        candidates = self._factor_candidates(strategy)
        names = self._factor_names() if candidates is not None else {}
        for uid in grid.factor_universe_ids:
            if uid is None:
                continue
            u = universes.get(uid)
            if u is None or not u["factor_ids"]:
                problems.append(f"factor universe #{uid} does not exist or lists no factor")
            elif candidates is not None and not ({names.get(i) for i in u["factor_ids"]} & set(candidates)):
                problems.append(f"factor universe {self.universe_label(u)} contains none of the model's "
                                f"{len(candidates)} candidate features")
        for path, values in grid.parameters:
            problems += self._parameter_problems(strategy, path, values)
        if grid.count > MAX_CONFIGURATIONS:
            problems.append(f"{grid.count} configurations: at most {MAX_CONFIGURATIONS} per evaluation")
        return problems

    def _parameter_problems(self, strategy, path: str, values) -> List[str]:
        """A swept parameter must be one of the strategy's settings, each value acceptable to its field."""
        from src.domain.entities.strategy.configuration_schema import coerce
        section, field = path.split(".", 1)
        if self.registry.has_form(strategy.strategy_type):
            spec = self._schema_field(strategy, section, field)
            if spec is None:
                return [f"parameter {path} is not a setting of project {strategy.strategy_type}"]
            out = []
            for v in values:
                _, error = coerce(spec, v)
                if error:
                    out.append(f"parameter {path} = {v!r}: {error}")
            return out
        if field not in strategy.section(section):
            return [f"parameter {path} is not a setting of strategy #{strategy.id} (section '{section}' has no "
                    f"'{field}')"]
        return []

    def reuse_parameter(self, strategy) -> Optional[str]:
        """The ``section.field`` switching model reuse off / on (own_models_only), None when the project has none."""
        section = self._form_field(strategy, "own_models_only")
        return f"{section}.own_models_only" if section else None

    # ================================================================================================================
    # create / cancel / resume
    # ================================================================================================================
    def create(self, strategy_id: int, grid: EvaluationGrid, name: str, window, description: str = "",
               start: bool = True, experiment_id: Optional[int] = None) -> StrategyEvaluation:
        problems = self.check(strategy_id, grid)
        if problems:
            raise EvaluationInvalid(problems)
        evaluation = self.evaluations.add(StrategyEvaluation(
            strategy_id=strategy_id, name=name, description=description, evaluation_start=window.start,
            evaluation_end=window.end, initial_capital=float(window.initial_capital), grid=grid,
            created_at=self.clock(), experiment_id=experiment_id))
        self.configurations.add_all([StrategyEvaluationConfiguration(evaluation_id=evaluation.id, position=i, **combo)
                                     for i, combo in enumerate(grid.combinations(), start=1)])
        evaluation.log_path = str(self.results_root / f"evaluation_{evaluation.id}" / "worker.log")
        evaluation = self.evaluations.update(evaluation)
        return self.start_worker(evaluation.id) if start else evaluation

    def rerun(self, configuration_id: int, start: bool = True) -> Tuple[StrategyEvaluation,
                                                                          StrategyEvaluationConfiguration]:
        """Reproduce a run: a NEW evaluation of one configuration, in the same experiment, on the same locked candidate
        strategy (exactly the definition that ran) and window. The original run is never touched. Refused while a
        re-run of the same configuration is pending or running (a double click does not start two backtests)."""
        source = self.configurations.get_by_id(configuration_id)
        if source is None:
            raise LookupError(f"configuration {configuration_id} does not exist")
        if source.candidate_strategy_id is None:
            raise ValueError(f"configuration #{source.position} never ran (no candidate strategy): nothing to "
                             f"reproduce; duplicate it instead")
        if hasattr(self.configurations, "active_reruns_of") and self.configurations.active_reruns_of(source.id):
            raise ValueError("a re-run of this configuration is already pending or running")
        original = self.get(source.evaluation_id)
        grid = EvaluationGrid.of(model_types=[source.model_type], training_frequencies=[source.training_frequency],
                                 trading_frequencies=[source.trading_frequency],
                                 stock_universe_ids=[source.stock_universe_id],
                                 factor_universe_ids=[source.factor_universe_id],
                                 parameters={k: [v] for k, v in source.parameters.items()} or None)
        evaluation = self.evaluations.add(StrategyEvaluation(
            strategy_id=original.strategy_id, name=f"Re-run of {original.name} #{source.position}",
            description=f"Reproduces configuration #{source.position} of evaluation #{original.id} on its candidate "
                        f"strategy #{source.candidate_strategy_id}",
            evaluation_start=original.evaluation_start, evaluation_end=original.evaluation_end,
            initial_capital=original.initial_capital, grid=grid, created_at=self.clock(),
            experiment_id=original.experiment_id))
        self.configurations.add_all([StrategyEvaluationConfiguration(
            evaluation_id=evaluation.id, position=1, candidate_strategy_id=source.candidate_strategy_id,
            source_configuration_id=source.id, **source.request)])
        evaluation.log_path = str(self.results_root / f"evaluation_{evaluation.id}" / "worker.log")
        evaluation = self.evaluations.update(evaluation)
        configuration = self.configurations.get_by_evaluation(evaluation.id)[0]
        return (self.start_worker(evaluation.id) if start else evaluation), configuration

    def start_worker(self, evaluation_id: int) -> StrategyEvaluation:
        evaluation = self.get(evaluation_id)
        try:
            evaluation.pid = self.runner.start(evaluation)
            evaluation.host = self.host
        except Exception as e:
            evaluation.fail(self.clock(), f"could not start the worker: {e}")
        return self.evaluations.update(evaluation)

    def resume(self, evaluation_id: int) -> StrategyEvaluation:
        """A failed (stopped) evaluation with configurations left: a new worker runs them."""
        evaluation = self.get(evaluation_id)
        if evaluation.status != FAILED or not self.configurations.next_pending(evaluation_id):
            raise ValueError(f"evaluation {evaluation_id} is {evaluation.status}: only a stopped evaluation with "
                             f"configurations left can be resumed")
        evaluation.status, evaluation.error, evaluation.completed_at = PENDING, None, None
        self.evaluations.update(evaluation)
        return self.start_worker(evaluation_id)

    def cancel(self, evaluation_id: int) -> StrategyEvaluation:
        """No further configuration starts; a backtest already running finishes and is kept."""
        evaluation = self.get(evaluation_id)
        evaluation.cancel(self.clock())
        evaluation = self.evaluations.update(evaluation)
        for c in self.configurations.get_by_evaluation(evaluation_id):
            if c.status == PENDING:
                c.cancel(self.clock())
                self.configurations.update(c)
        return evaluation

    def recover(self) -> None:
        """Running evaluations whose worker process is gone (same host) are marked failed; they can be resumed."""
        now = self.clock()
        for evaluation in self.evaluations.get_by_status(RUNNING) + self.evaluations.get_by_status(PENDING):
            if evaluation.host and evaluation.host != self.host:
                continue
            if evaluation.status == PENDING and evaluation.created_at and now - evaluation.created_at <= STARTUP_GRACE:
                continue                                       # its worker may still be starting
            if evaluation.pid and not self.is_alive(evaluation.pid):
                evaluation.fail(self.clock(), f"worker process {evaluation.pid} is no longer running (crash, reboot "
                                              f"or killed): resume to run the configurations left")
                self.evaluations.update(evaluation)

    # ================================================================================================================
    # worker
    # ================================================================================================================
    def run(self, evaluation_id: int, pid: Optional[int] = None, host: Optional[str] = None) -> StrategyEvaluation:
        """Run every configuration left, one after the other (the worker process calls this)."""
        evaluation = self.get(evaluation_id)
        if evaluation.status == CANCELLED:
            return evaluation
        evaluation.start(pid or os.getpid(), host or self.host, self.clock())
        self.evaluations.update(evaluation)
        while True:
            self.refresh()
            evaluation = self.get(evaluation_id)
            if evaluation.status == CANCELLED:
                break
            configuration = self.configurations.next_pending(evaluation_id)
            if configuration is None:
                break
            self._execute(evaluation, configuration)
        self.refresh()
        evaluation = self.get(evaluation_id)
        if evaluation.status != CANCELLED:
            evaluation.finish(self.clock(), [c.status for c in self.configurations.get_by_evaluation(evaluation_id)])
            evaluation = self.evaluations.update(evaluation)
        return evaluation

    def _beat(self, evaluation_id: int) -> None:
        evaluation = self.get(evaluation_id)
        evaluation.beat(self.clock())
        self.evaluations.update(evaluation)

    def _execute(self, evaluation: StrategyEvaluation, configuration: StrategyEvaluationConfiguration) -> None:
        from src.application.services.strategy.backtest_window import BacktestWindow
        if configuration.experiment_id is None:
            if configuration.candidate_strategy_id is not None and configuration.status == PENDING:
                try:                                    # a re-run: the locked candidate that ran before
                    candidate = self.strategies.get(configuration.candidate_strategy_id)
                except LookupError as e:
                    configuration.invalidate(self.clock(), f"{type(e).__name__}: {e}")
                    self.configurations.update(configuration)
                    return
                configuration.start(self.clock(), candidate.id, self._snapshot(evaluation, configuration, candidate))
                configuration = self.configurations.update(configuration)
            elif configuration.candidate_strategy_id is None:
                try:
                    candidate = self._build_candidate(evaluation, configuration)
                except Exception as e:                   # cannot be built / validated: this one only
                    configuration.invalidate(self.clock(), f"{type(e).__name__}: {e}")
                    self.configurations.update(configuration)
                    return
                configuration.start(self.clock(), candidate.id, self._snapshot(evaluation, configuration, candidate))
                configuration = self.configurations.update(configuration)
            window = BacktestWindow(evaluation.evaluation_start, evaluation.evaluation_end, evaluation.initial_capital)
            while True:
                try:
                    experiment = self.experiments.launch(configuration.candidate_strategy_id, window=window)
                    break
                except ExperimentConflict:              # another backtest holds the IBKR client: wait for it
                    self._beat(evaluation.id)
                    self.sleep(self.poll_seconds)
                    self.refresh()
                    if self.get(evaluation.id).status == CANCELLED:
                        configuration.fail(self.clock(), "the evaluation was cancelled before this backtest started")
                        self.configurations.update(configuration)
                        return
                except Exception as e:
                    configuration.fail(self.clock(), f"could not launch the backtest: {type(e).__name__}: {e}")
                    self.configurations.update(configuration)
                    return
            configuration.attach_run(experiment.id)
            configuration = self.configurations.update(configuration)
        experiment = self._wait(evaluation.id, configuration.experiment_id)
        if experiment.status == "succeeded":
            configuration.succeed(self.clock())
        else:
            first = (experiment.error or experiment.status).strip().splitlines()
            configuration.fail(self.clock(), f"backtest {experiment.status}: {first[0] if first else ''}")
        self.configurations.update(configuration)

    def _wait(self, evaluation_id: int, experiment_id: int):
        while True:
            self.refresh()
            self.experiments.recover()
            experiment = self.experiments.get(experiment_id)
            if experiment.is_finished:
                return experiment
            self._beat(evaluation_id)
            self.sleep(self.poll_seconds)

    # -- applying a configuration to a strategy ---------------------------------------------------------------------
    def _build_candidate(self, evaluation: StrategyEvaluation, configuration: StrategyEvaluationConfiguration):
        """A copy of the evaluated strategy with the configuration's settings, validated by its project."""
        source = self.strategies.get(evaluation.strategy_id)
        name = f"{source.name} · evaluation {evaluation.id} #{configuration.position}"
        candidate = self.design.derive(source.id, name=name, description=(
            f"Candidate of evaluation #{evaluation.id} '{evaluation.name}', configuration #{configuration.position} "
            f"(strategy #{source.id} is not changed)"))
        self.apply(candidate.id, configuration)
        candidate, issues = self.strategies.validate(candidate.id)
        errors = [str(i) for i in issues if getattr(i, "severity", "error") == "error"]
        if errors:
            raise ValueError("the project rejects this configuration: " + "; ".join(errors))
        return candidate

    def apply(self, strategy_id: int, configuration: StrategyEvaluationConfiguration) -> None:
        """Set the configuration's model, schedules, stock universe and factor universe on a draft strategy, through
        the designer (the same changes the design page makes)."""
        strategy = self.strategies.get(strategy_id)
        values: Dict[str, Any] = {}
        if configuration.model_type and configuration.model_type != strategy.model_type:
            values["model_type"] = configuration.model_type
        for prefix, token in (("training", configuration.training_frequency),
                              ("trading", configuration.trading_frequency)):
            if not token:
                continue
            f = Frequency.parse(token)
            located = self._form_field(strategy, "retrain_every_days") if prefix == "training" else None
            if located is not None:                    # a project form keeps it in its own section (CSM)
                self.design.set_section(strategy_id, located, _json({**strategy.section(located),
                                                                     "retrain_every_days": f.days}))
            else:
                values[f"{prefix}_unit"], values[f"{prefix}_count"] = f.unit, str(f.count)
        if values:
            self.design.update_definition(strategy_id, values)
        universes = self._universes()
        if configuration.stock_universe_id is not None:
            u = universes.get(configuration.stock_universe_id)
            if u is None:
                raise LookupError(f"stock universe #{configuration.stock_universe_id} no longer exists")
            strategy = self.strategies.get(strategy_id)
            if self._schema_field(strategy, "universe", "tickers") is not None:
                section = {**strategy.section("universe"), "tickers": list(u["assets"].get("CompanyShare") or [])}
                if self._schema_field(strategy, "universe", "name") is not None:
                    section["name"] = self.universe_label(u)
                self.design.set_section(strategy_id, "universe", _json(section))
            else:
                from src.application.services.strategy.strategy_design_service import format_instruments
                self.design.set_financial_assets(strategy_id, format_instruments(u["assets"]))
        if configuration.factor_universe_id is not None:
            u = universes.get(configuration.factor_universe_id)
            if u is None:
                raise LookupError(f"factor universe #{configuration.factor_universe_id} no longer exists")
            strategy = self.strategies.get(strategy_id)
            candidates = self._factor_candidates(strategy)
            if candidates is not None:                # the model picks among named candidates: exclude the others
                names = self._factor_names()
                keep = {names.get(i) for i in u["factor_ids"]} & set(candidates)
                if not keep:
                    raise ValueError(f"factor universe {self.universe_label(u)} contains none of the model's "
                                     f"candidate features")
                section = {**strategy.section("factors"), "exclude": [c for c in candidates if c not in keep]}
                self.design.set_section(strategy_id, "factors", _json(section))
            else:
                self.design.set_factors(strategy_id, u["factor_ids"])
        by_section: Dict[str, Dict[str, Any]] = {}
        for path, value in configuration.parameters.items():
            section, field = path.split(".", 1)
            by_section.setdefault(section, {})[field] = value
        if by_section:
            strategy = self.strategies.get(strategy_id)
            for section, values in by_section.items():
                self.design.set_section(strategy_id, section, _json({**strategy.section(section), **values}))

    def _factor_candidates(self, strategy) -> Optional[List[str]]:
        """The model's named candidate features when its factors are chosen by exclusion (CSM), else None."""
        field = self._schema_field(strategy, "factors", "exclude")
        return list(field.choices) if field is not None and field.choices else None

    def _factor_names(self) -> Dict[int, str]:
        return {f["id"]: f["name"] for f in self.design.universe_factors.factor_catalog()}

    def _snapshot(self, evaluation, configuration, candidate) -> Dict[str, Any]:
        """Everything needed to reproduce the configuration's run."""
        from src.application.services.backtest_registry.run_identity import git_state
        universes = self._universes()
        source = self.strategies.get(evaluation.strategy_id)
        stock = universes.get(configuration.stock_universe_id)
        factor = universes.get(configuration.factor_universe_id)
        names = self._factor_names() if factor else {}
        git = git_state()
        return {
            "evaluation": {"id": evaluation.id, "name": evaluation.name},
            "request": {**configuration.request, "labels": self.labels(configuration)},
            "source_strategy": {"id": source.id, "name": source.name, "version": source.version,
                                "content_hash": source.content_hash},
            "candidate_strategy": {"id": candidate.id, "name": candidate.name, "version": candidate.version,
                                   "strategy_type": candidate.strategy_type, "content_hash": candidate.content_hash,
                                   "definition": candidate.definition, "sections": candidate.sections},
            "window": {"start": str(evaluation.evaluation_start), "end": str(evaluation.evaluation_end),
                       "initial_capital": evaluation.initial_capital},
            "stock_universe": ({"id": stock["id"], "name": stock["name"], "version": stock["version"],
                                "assets": stock["assets"]} if stock else None),
            "factor_universe": ({"id": factor["id"], "name": factor["name"], "version": factor["version"],
                                 "factors": sorted(names.get(i, str(i)) for i in factor["factor_ids"])}
                                if factor else None),
            "code": {"commit": getattr(git, "commit", None), "dirty": getattr(git, "dirty", None)},
            "parameters": dict(configuration.parameters),
            "research_experiment_id": evaluation.experiment_id,
            "reproduces_configuration_id": configuration.source_configuration_id,
            "snapshot_version": 2,
        }

    # ================================================================================================================
    # reads
    # ================================================================================================================
    def get(self, evaluation_id: int) -> StrategyEvaluation:
        evaluation = self.evaluations.get_by_id(evaluation_id)
        if evaluation is None:
            raise LookupError(f"evaluation {evaluation_id} does not exist")
        return evaluation

    def get_configuration(self, evaluation_id: int, configuration_id: int) -> StrategyEvaluationConfiguration:
        configuration = self.configurations.get_by_id(configuration_id)
        if configuration is None or configuration.evaluation_id != evaluation_id:
            raise LookupError(f"configuration {configuration_id} of evaluation {evaluation_id} does not exist")
        return configuration

    def labels(self, configuration: StrategyEvaluationConfiguration,
               universes: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, str]:
        universes = universes if universes is not None else self._universes()
        return {"model_type": configuration.model_type or "current",
                "training_frequency": frequency_name(configuration.training_frequency),
                "trading_frequency": frequency_name(configuration.trading_frequency),
                "stock_universe_id": self.universe_label(universes.get(configuration.stock_universe_id))
                if configuration.stock_universe_id else "current",
                "factor_universe_id": self.universe_label(universes.get(configuration.factor_universe_id))
                if configuration.factor_universe_id else "current"}

    def describe(self, configuration, labels: Optional[Dict[str, str]] = None) -> str:
        labels = labels or self.labels(configuration)
        text = (f"{labels['training_frequency']} training / {labels['trading_frequency']} trading / "
                f"{labels['stock_universe_id']} / {labels['factor_universe_id']}")
        if configuration.parameters:
            text += " / " + ", ".join(f"{k.split('.', 1)[1]}={v}" for k, v in configuration.parameters.items())
        return text

    def progress(self, evaluation_id: int) -> Dict[str, Any]:
        counts = self.configurations.status_counts(evaluation_id)
        total = sum(counts.values())
        done = sum(n for s, n in counts.items() if s not in (PENDING, RUNNING))
        current = None
        for c in self.configurations.get_by_evaluation(evaluation_id):
            if c.status == RUNNING:
                current = {"id": c.id, "position": c.position, "experiment_id": c.experiment_id}
                break
        evaluation = self.get(evaluation_id)
        return {"status": evaluation.status, "total": total, "done": done, "counts": counts, "current": current,
                "percent": round(100.0 * done / total, 1) if total else 0.0,
                "finished": evaluation.is_finished, "error": evaluation.error}

    def _experiments(self, ids: Iterable[int]) -> Dict[int, Any]:
        ids = [i for i in ids if i is not None]
        repository = self.experiments.repository
        if hasattr(repository, "get_by_ids"):
            return {e.id: e for e in repository.get_by_ids(ids)}
        return {i: repository.get_by_id(i) for i in ids}

    def rows(self, evaluation_id: int) -> List[Dict[str, Any]]:
        """Every configuration with its labels and the metrics of its run's report."""
        configurations = self.configurations.get_by_evaluation(evaluation_id)
        experiments = self._experiments(c.experiment_id for c in configurations)
        universes = self._universes()
        out = []
        for c in configurations:
            e = experiments.get(c.experiment_id)
            summary = (e.summary if e is not None else {}) or {}
            labels = self.labels(c, universes)
            out.append({"configuration": c, "labels": labels, "experiment": e,
                        "metrics": dict(summary.get("metrics") or {}), "decisions": summary.get("decisions")})
        return out

    @staticmethod
    def metric_names(rows: List[Dict[str, Any]]) -> List[str]:
        found = {m for r in rows for m in r["metrics"]}
        return [m for m in METRIC_ORDER if m in found] + sorted(found - set(METRIC_ORDER))

    @staticmethod
    def _better_first(metric: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        valued = [r for r in rows if r["metrics"].get(metric) is not None]
        return sorted(valued, key=lambda r: r["metrics"][metric], reverse=metric not in LOWER_IS_BETTER)

    def results(self, evaluation_id: int, filters: Optional[Dict[str, List[str]]] = None, sort: str = "position",
                descending: Optional[bool] = None, page: int = 1, metric: str = "Sharpe", per_page: int = PAGE_SIZE,
                best: int = 5) -> Dict[str, Any]:
        """The results page: facets, filtered + sorted + paged rows, the training x trading matrix of ``metric``,
        the ``best`` configurations by ``metric``."""
        all_rows = self.rows(evaluation_id)
        facets = {}
        for axis in AXES + ("status",):
            values = {}
            for r in all_rows:
                c = r["configuration"]
                raw = c.status if axis == "status" else getattr(c, axis)
                key = "" if raw is None else str(raw)
                values[key] = c.status if axis == "status" else r["labels"][axis]
            facets[axis] = sorted(values.items(), key=lambda kv: kv[1])
        filters = {k: set(v) for k, v in (filters or {}).items() if v}

        def keep(r):
            c = r["configuration"]
            for axis, wanted in filters.items():
                raw = c.status if axis == "status" else getattr(c, axis, None)
                if ("" if raw is None else str(raw)) not in wanted:
                    return False
            return True
        rows = [r for r in all_rows if keep(r)]
        metrics = self.metric_names(all_rows)
        if metric not in metrics and metrics:
            metric = metrics[0]
        if sort in metrics:
            desc = (sort not in LOWER_IS_BETTER) if descending is None else descending
            valued = sorted([r for r in rows if r["metrics"].get(sort) is not None],
                            key=lambda r: r["metrics"][sort], reverse=desc)
            rows = valued + [r for r in rows if r["metrics"].get(sort) is None]
        else:
            sort = "position"
            rows = sorted(rows, key=lambda r: r["configuration"].position, reverse=bool(descending))
        pages = max(1, -(-len(rows) // per_page))
        page = min(max(1, int(page)), pages)
        succeeded = [r for r in rows if r["configuration"].status == SUCCEEDED]
        return {"facets": facets, "filters": {k: sorted(v) for k, v in filters.items()}, "metrics": metrics,
                "metric": metric, "sort": sort, "descending": descending, "total": len(all_rows),
                "matching": len(rows), "page": page, "pages": pages,
                "rows": rows[(page - 1) * per_page: page * per_page],
                "matrix": self.matrix(succeeded, metric) if metric else None,
                "best": self._better_first(metric, succeeded)[:best] if metric else []}

    @staticmethod
    def matrix(rows: List[Dict[str, Any]], metric: str) -> Dict[str, Any]:
        """Training (rows) x trading (columns): the mean of ``metric`` over the configurations of each cell (the other
        axes in the current filter), with their count."""
        cells: Dict[Tuple[str, str], List[float]] = {}
        training, trading = {}, {}
        for r in rows:
            v = r["metrics"].get(metric)
            if v is None:
                continue
            c = r["configuration"]
            t, d = c.training_frequency or "", c.trading_frequency or ""
            training[t], trading[d] = r["labels"]["training_frequency"], r["labels"]["trading_frequency"]
            cells.setdefault((t, d), []).append(float(v))

        def order(token):
            f = Frequency.parse(token) if token else None
            return (f.days or 0) + (f.minutes or 0) / 1440.0 if f else -1
        row_keys = sorted(training, key=order)
        col_keys = sorted(trading, key=order)
        values = [v for vs in cells.values() for v in vs]
        means = {k: sum(vs) / len(vs) for k, vs in cells.items()}
        return {"metric": metric, "rows": [(k, training[k]) for k in row_keys],
                "columns": [(k, trading[k]) for k in col_keys],
                "cells": {f"{t}|{d}": {"value": means[(t, d)], "n": len(cells[(t, d)])} for (t, d) in cells},
                "low": min(means.values()) if means else None, "high": max(means.values()) if means else None,
                "lower_is_better": metric in LOWER_IS_BETTER, "count": len(values)}

    def cumulative(self, evaluation_id: int, configuration_ids: List[int]):
        """{label: cumulative return series} of the selected configurations' backtest reports, plus notes."""
        import pandas as pd
        series, notes = {}, []
        for configuration_id in configuration_ids:
            c = self.get_configuration(evaluation_id, int(configuration_id))
            if c.status != SUCCEEDED or not c.experiment_id:
                notes.append(f"configuration #{c.position} is {c.status}: no return series")
                continue
            try:
                _, report, _ = self.experiments.report(c.experiment_id)
            except Exception as e:
                notes.append(f"configuration #{c.position}: report unavailable ({e})")
                continue
            cumulative = getattr(report, "cumulative", None) if report is not None else None
            if cumulative is None or len(cumulative) == 0:
                notes.append(f"configuration #{c.position}: its report has no cumulative return series")
                continue
            if isinstance(cumulative, pd.DataFrame):
                column = getattr(report, "model_name", None)
                cumulative = cumulative[column] if column in cumulative.columns else cumulative.iloc[:, 0]
            series[f"#{c.position} {self.describe(c)}"] = cumulative.astype(float) - 1.0
        return series, notes

    # -- the strategy page --------------------------------------------------------------------------------------------
    def current(self, strategy) -> Dict[str, Any]:
        """The strategy's current settings in the evaluation's terms, and the configuration it was adopted from."""
        from src.application.services.strategy.strategy_schedule import schedule
        plan = schedule(strategy)
        universe = strategy.section("universe")
        if universe.get("tickers") is not None:
            stock = f"{universe.get('name') or 'tickers'} ({len(universe.get('tickers') or [])} tickers)"
        else:
            u = self.design.universe_of(strategy)
            stock = f"{u.name} v{u.version} ({len(u.financial_asset_ids())} assets)" if u else "none"
        candidates = self._factor_candidates(strategy)
        if candidates is not None:
            excluded = set(strategy.section("factors").get("exclude") or [])
            factor = f"{len([c for c in candidates if c not in excluded])} of {len(candidates)} candidate features"
        else:
            u = self.design.universe_of(strategy)
            factor = f"{len(u.factor_ids())} factors" if u else "none"
        selected = self.configurations.selected_for(strategy.id) if hasattr(self.configurations,
                                                                            "selected_for") else None
        return {"model": strategy.model_type or "—",
                "training": plan["training"]["current"].label if plan["training"]["current"] else "not a setting",
                "trading": plan["trading"]["current"].label if plan["trading"]["current"] else
                (strategy.section("trading").get("decision_frequency") or "not a setting"),
                "stock_universe": stock, "factor_universe": factor, "selected_from": selected}

    def history(self, strategy) -> List[Dict[str, Any]]:
        """Evaluations of every version of the strategy, newest first, with their size and best Sharpe."""
        ids = [v.id for v in self.strategies.versions(strategy.name)] or [strategy.id]
        out = []
        for evaluation in self.evaluations.get_by_strategies(ids):
            rows = self.rows(evaluation.id)
            sharpes = [r["metrics"]["Sharpe"] for r in rows if r["metrics"].get("Sharpe") is not None]
            out.append({"evaluation": evaluation, "configurations": len(rows),
                        "succeeded": sum(r["configuration"].status == SUCCEEDED for r in rows),
                        "best_sharpe": max(sharpes) if sharpes else None})
        return out

    def candidate_ids(self) -> set:
        return self.configurations.candidate_ids() if hasattr(self.configurations, "candidate_ids") else set()

    # ================================================================================================================
    # use a configuration
    # ================================================================================================================
    def use(self, evaluation_id: int, configuration_id: int):
        """The evaluated strategy's next version with exactly the definition the configuration ran (its candidate),
        validated; recorded on the configuration. Returns the new strategy version."""
        evaluation = self.get(evaluation_id)
        configuration = self.get_configuration(evaluation_id, configuration_id)
        if configuration.status != SUCCEEDED:
            raise ValueError(f"configuration #{configuration.position} is {configuration.status}: only a succeeded "
                             f"configuration can be used")
        source = self.strategies.get(evaluation.strategy_id)
        new = self.design.adopt(configuration.candidate_strategy_id, target_name=source.name, parent_id=source.id,
                                description=f"Configuration #{configuration.position} of evaluation #{evaluation.id} "
                                            f"'{evaluation.name}': {self.describe(configuration)}")
        new, issues = self.strategies.validate(new.id)
        errors = [str(i) for i in issues if getattr(i, "severity", "error") == "error"]
        if errors:
            raise ValueError("the new version does not validate: " + "; ".join(errors))
        configuration.mark_selected(new.id, self.clock())
        self.configurations.update(configuration)
        return new


def _json(value) -> str:
    import json
    return json.dumps(value)


__all__ = ["StrategyEvaluationService", "EvaluationJobRunner", "EvaluationInvalid", "frequency_name",
           "metric_label", "COMPLETED", "COMPLETED_WITH_ERRORS"]
