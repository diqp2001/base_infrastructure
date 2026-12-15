# CLAUDE.md – research_experiments (Research & Experiment Management, 2026-12-14)

**An experiment is a research question. Its runs are configurations of sweeps. Execution, models and results are
the existing machinery: nothing here trains, backtests or stores a metric itself.**

```
ResearchExperiment  (research_experiments: name, type, project, description; status DERIVED from its runs)
   └──< StrategyEvaluation = a SWEEP  (strategy_evaluations.experiment_id; one strategy x a grid; own worker process)
          └──< StrategyEvaluationConfiguration = one EXPERIMENT RUN (request + parameters, immutable snapshot,
                 │                                  status, timestamps, error, source_configuration_id for re-runs)
                 └──1 candidate Strategy (locked copy with the run's settings: the exact definition that ran)
                 └──1 StrategyExperiment (execution: experiment_worker -> project manager -> model training ->
                 │                         Misbuffet engine -> report; summary: metrics, classification, quintiles)
                 └──1 backtest_runs (registry: config, commit, portfolios, equity, series, linked ML models)
```

The spec's concepts map onto existing ones; nothing was duplicated:

| Spec concept | Implemented by |
|---|---|
| Experiment | `ResearchExperiment` (new, `src/domain/entities/research/experiment.py`) |
| ExperimentRun | `StrategyEvaluationConfiguration` + its `StrategyExperiment` + its `backtest_runs` row |
| ExperimentConfiguration | the configuration's `snapshot` (version 2: request, parameters, window, source + candidate strategy definition and sections, stock / factor universe members, commit) |
| ExperimentResult | `StrategyExperiment.summary` (metrics, classification, quintiles), `run_metrics`, `research_series` |
| ExperimentArtifact | `StrategyExperiment.provenance['artifacts']` -> `model_artifacts`; `backtest_run_models` |
| Parameter sweep | `EvaluationGrid`: 5 axes + parameter axes (`section.field: v1, v2`) |
| Execution / background jobs | `StrategyEvaluationService` worker (detached process), `ExperimentService` worker |
| Model reuse | `training.own_models_only = false` (CSM): `CSMArtifactStore.select` takes any compatible artifact |

## Services

* `ResearchExperimentService` (`StrategyServices.research`): create / edit / archive; `add_sweep` (build + validate
  the grid, limits: > 12 runs needs `confirm`, > 200 refused, 1000 per evaluation); `preview`; `cancel_sweep` /
  `resume_sweep`; `runs` (numbered 1.. per experiment, with metrics and registry links), `run_detail` (timeline,
  artifacts, linked models, log tail), `progress`; `rerun` (reproduce); `duplicate_form`; `summaries`; `dashboard`.
* `ExperimentComparisonService` (`StrategyServices.comparison`): `compare(configuration_ids, metric)` across
  experiments: performance / classification / quintile tables, ranking in the metric's direction (`LOWER_IS_BETTER`:
  MDD, Vol., turnover), configuration differences from the snapshots, warnings (period, capital, failed runs, code
  versions, uncommitted code); `cumulative` for the equity and drawdown charts.
* `StrategyEvaluationService` additions: parameter axes (`_parameter_problems`, `apply`), `reuse_parameter`, `rerun`
  (new evaluation, one configuration, preset locked candidate; refused while one is active), snapshot v2.

## Rules

* A run is never overwritten. Re-running creates a new evaluation of one configuration on the same locked candidate
  strategy and window (`source_configuration_id`); the original keeps its execution and results.
* The snapshot is written once (`StrategyEvaluationConfiguration.start` refuses a different one).
* The evaluated strategies never change; "use configuration" stays on the strategy evaluation page.
* Reproducibility covers configuration + code commit + universe members, not market data: stored `factor_values`
  can be re-imported or extended (see backtest_registry/CLAUDE.md).
* Swept parameters are scalars of the project form (`schema().section(s).field(f)`, coerced and range-checked) or,
  for projects without a form, existing keys of the strategy's sections.
* No module here imports `application/services/strategy` (import-cycle test): the strategy package wires this one.

## Web (`research_experiment_controller.py`, templates `research_experiments/`)

`/research/dashboard`, `/research/experiments` (filters, sort, best run by metric), `/research/experiments/new`,
`/research/experiments/<id>` (sweeps, runs, ranking, compare selection, status polling), `.../sweeps/new`
(`?from_run=` duplicates a run), `.../runs/<configuration id>` (+ `/rerun`), `/research/experiments/compare?run=..`.
A run links to the registry page `/research/runs/<backtest run id>` (equity, orders, positions).

```bash
python -m src.interfaces.flask.app          # http://127.0.0.1:5000/research/dashboard
```
Database: revision `0003` (`alembic upgrade head`; base_infra needs the owner's approval and a COPY_ONLY backup).

## Known limitations

* Runs execute one at a time (shared IBKR client), so a large sweep takes hours; there is no cross-sweep queue
  priority.
* Classification metrics and quintiles come from the project report (CSM today). STM and folder projects report
  performance metrics only.
* Model reuse is a CSM setting; other projects always train their own models.
* Trading frequency is a sweep axis only for projects whose schedule exposes it (CSM decides every session).
* Running experiments cannot be stopped mid-backtest; cancelling stops further runs only.

Tests: `tests/research_experiments/test_research_experiments.py`.
