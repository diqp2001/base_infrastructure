"""
/research (experiments) — create, run, monitor, compare and reproduce research experiments (2026-12-14).

    GET  /research/dashboard                                   totals, running / failed, recent results, activity
    GET  /research/experiments                                 list: filters (type, status, text), sort, best run
    GET  /research/experiments/new  ·  POST /research/experiments          create
    GET  /research/experiments/<id>                            metadata, sweeps, runs, ranking, compare selection
    GET  /research/experiments/<id>/status                     JSON progress (polled while runs are active)
    GET|POST /research/experiments/<id>/edit  ·  POST .../archive
    GET  /research/experiments/<id>/sweeps/new[?strategy_id=&from_run=]   sweep form (a run's copy when from_run)
    POST /research/experiments/<id>/sweeps                     action=preview -> count; action=run -> create + start
    POST /research/experiments/<id>/sweeps/<eid>/cancel|resume
    GET  /research/experiments/<id>/runs/<cid>                 one run: snapshot, timeline, metrics, artifacts, log
    POST /research/experiments/<id>/runs/<cid>/rerun           reproduce it (a new run on its locked candidate)
    GET  /research/experiments/compare?run=<cid>&run=...&metric=   runs of any experiments side by side

The read-only registry pages (/research/, /research/runs/<backtest run id>, /research/compare?run_ids=) stay as they
are; a run links to its registry row. Every route goes through ResearchExperimentService /
ExperimentComparisonService (StrategyServices.research / .comparison); nothing runs in the web process.
"""

from __future__ import annotations

import json

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

from src.interfaces.flask.web.controllers.strategy_controller import services

research_experiments_bp = Blueprint("research_experiments", __name__, url_prefix="/research")

FORM_LISTS = ("model_type", "training_frequency", "trading_frequency", "stock_universe_id", "factor_universe_id")
FORM_FIELDS = ("name", "description", "start", "end", "initial_capital", "parameters", "reuse_models", "confirm")


def _experiment_or_404(experiment_id: int):
    try:
        return services().research.get(experiment_id)
    except LookupError:
        abort(404)


def _metric_label(name: str) -> str:
    from src.application.services.strategy.strategy_evaluation_service import metric_label
    return metric_label(name)


def _common():
    from src.application.services.research_experiments.experiment_comparison_service import (
        LOWER_IS_BETTER,
        RANKING_METRICS,
    )
    from src.domain.entities.research.experiment import EXPERIMENT_TYPE_LABELS
    return dict(metric_label=_metric_label, lower_is_better=LOWER_IS_BETTER, ranking_metrics=RANKING_METRICS,
                type_labels=EXPERIMENT_TYPE_LABELS)


@research_experiments_bp.route("/dashboard")
def dashboard():
    s = services()
    s.evaluations.recover()
    d = s.research.dashboard(metric=request.args.get("metric", "Sharpe"))
    return render_template("research_experiments/dashboard.html", d=d, **_common())


@research_experiments_bp.route("/experiments")
def experiments():
    s = services()
    metric = request.args.get("metric", "Sharpe")
    rows = s.research.summaries(experiment_type=request.args.get("type") or None,
                                status=request.args.get("status") or None, query=request.args.get("q") or None,
                                sort=request.args.get("sort", "updated"), metric=metric,
                                include_archived=request.args.get("archived") == "1")
    return render_template("research_experiments/list.html", rows=rows, args=request.args, metric=metric,
                           **_common())


@research_experiments_bp.route("/experiments/new")
def new_experiment():
    return render_template("research_experiments/edit.html", e=None, form={}, problems=[], **_common())


@research_experiments_bp.route("/experiments", methods=["POST"])
def create_experiment():
    s = services()
    form = {k: request.form.get(k, "") for k in ("name", "experiment_type", "description", "project")}
    try:
        e = s.research.create(form["name"], form["experiment_type"] or "end_to_end", description=form["description"],
                              project=form["project"])
    except ValueError as err:
        return render_template("research_experiments/edit.html", e=None, form=form, problems=[str(err)],
                               **_common()), 400
    flash(f"Experiment '{e.name}' created: add a sweep to run its first configurations.", "success")
    return redirect(url_for("research_experiments.experiment", experiment_id=e.id))


@research_experiments_bp.route("/experiments/<int:experiment_id>/edit", methods=["GET", "POST"])
def edit_experiment(experiment_id: int):
    s = services()
    e = _experiment_or_404(experiment_id)
    if request.method == "GET":
        return render_template("research_experiments/edit.html", e=e, form={}, problems=[], **_common())
    form = {k: request.form.get(k, "") for k in ("name", "experiment_type", "description", "project")}
    try:
        s.research.edit(experiment_id, **form)
    except ValueError as err:
        return render_template("research_experiments/edit.html", e=e, form=form, problems=[str(err)],
                               **_common()), 400
    flash("Experiment updated (its runs and their snapshots are unchanged).", "success")
    return redirect(url_for("research_experiments.experiment", experiment_id=experiment_id))


@research_experiments_bp.route("/experiments/<int:experiment_id>/archive", methods=["POST"])
def archive_experiment(experiment_id: int):
    _experiment_or_404(experiment_id)
    try:
        services().research.archive(experiment_id)
        flash("Experiment archived (hidden from the list; its runs are kept).", "warning")
    except ValueError as err:
        flash(str(err), "danger")
    return redirect(url_for("research_experiments.experiment", experiment_id=experiment_id))


@research_experiments_bp.route("/experiments/<int:experiment_id>")
def experiment(experiment_id: int):
    from src.application.services.research_experiments.experiment_comparison_service import rank
    from src.domain.entities.research.experiment import experiment_status
    s = services()
    s.evaluations.recover()
    e = _experiment_or_404(experiment_id)
    runs = s.research.runs(experiment_id)
    metric = request.args.get("metric", "Sharpe")
    sort = request.args.get("sort", "number")
    if sort == "metric":
        ranked = rank(runs, metric)
        order = [x["run"] for x in ranked] + [r for r in runs if r not in [x["run"] for x in ranked]]
    else:
        order = runs
    sweeps = s.research.sweeps(experiment_id)
    progress = {sw.id: s.evaluations.progress(sw.id) for sw in sweeps}
    metrics = sorted({m for r in runs for m in r["metrics"]},
                     key=lambda m: (m not in ("Sharpe", "E[Return]", "Vol.", "MDD", "Sortino", "Calmar",
                                              "Ave. Turnover"), m))
    strategies = {r["strategy"].id: r["strategy"] for r in runs if r["strategy"] is not None}
    return render_template("research_experiments/experiment.html", e=e, runs=order, sweeps=sweeps,
                           progress=progress, metric=metric, sort=sort, metrics=metrics[:8],
                           ranking=rank(runs, metric)[:5], status=experiment_status(r["status"] for r in runs),
                           overall=s.research.progress(experiment_id), strategies=list(strategies.values()),
                           **_common())


@research_experiments_bp.route("/experiments/<int:experiment_id>/status")
def experiment_status_json(experiment_id: int):
    s = services()
    _experiment_or_404(experiment_id)
    s.evaluations.recover()
    return jsonify(s.research.progress(experiment_id))


def _sweep_form():
    data = {k: request.form.getlist(k) for k in FORM_LISTS if k in request.form}
    for k in FORM_FIELDS:
        data[k] = request.form.get(k, "")
    return data


def _strategy_choices(s):
    """Strategies a sweep can target: the latest version of each non-archived strategy, evaluation candidates
    excluded."""
    candidates = s.evaluations.candidate_ids()
    latest = {}
    for st in s.strategies.list() if hasattr(s.strategies, "list") else s.strategy_repository.get_all():
        if st.id in candidates or st.status == "archived":
            continue
        if st.name not in latest or st.version > latest[st.name].version:
            latest[st.name] = st
    return sorted(latest.values(), key=lambda st: st.name.lower())


def _render_sweep_form(e, strategy_id, form, problems=(), status=200):
    s = services()
    options = s.evaluations.options(strategy_id) if strategy_id else None
    reuse = s.evaluations.reuse_parameter(options["strategy"]) if options else None
    fields = []
    if options and s.registry.has_form(options["strategy"].strategy_type):
        schema = s.registry.get(options["strategy"].strategy_type).schema()
        fields = [(f"{sec.name}.{f.name}", f.kind, f.default) for sec in schema.sections for f in sec.fields
                  if f.kind in ("int", "float", "bool", "choice", "str")]
    elif options:
        fields = [(f"{name}.{k}", type(v).__name__, v) for name, sec in options["strategy"].sections.items()
                  for k, v in sec.items() if isinstance(v, (int, float, bool, str))]
    return render_template("research_experiments/sweep_new.html", e=e, o=options, form=form, problems=list(problems),
                           strategies=_strategy_choices(s), strategy_id=strategy_id, reuse_parameter=reuse,
                           parameter_fields=fields, **_common()), status


@research_experiments_bp.route("/experiments/<int:experiment_id>/sweeps/new")
def new_sweep(experiment_id: int):
    s = services()
    e = _experiment_or_404(experiment_id)
    form, strategy_id = {}, request.args.get("strategy_id", type=int)
    from_run = request.args.get("from_run", type=int)
    if from_run:
        try:
            form = s.research.duplicate_form(experiment_id, from_run)
        except LookupError:
            abort(404)
        strategy_id = form["strategy_id"]
    if strategy_id:
        try:
            s.strategies.get(strategy_id)
        except LookupError:
            abort(404)
    return _render_sweep_form(e, strategy_id, form)


@research_experiments_bp.route("/experiments/<int:experiment_id>/sweeps", methods=["POST"])
def create_sweep(experiment_id: int):
    from src.application.services.research_experiments.research_experiment_service import SweepNeedsConfirmation
    from src.application.services.strategy.strategy_evaluation_service import EvaluationInvalid
    s = services()
    e = _experiment_or_404(experiment_id)
    strategy_id = request.form.get("strategy_id", type=int)
    if not strategy_id:
        return _render_sweep_form(e, None, {}, ["choose a strategy"], 400)
    form = _sweep_form()
    try:
        if request.form.get("action") != "run":
            preview = s.research.preview(strategy_id, form)
            return render_template("research_experiments/sweep_confirm.html", e=e, form=form, preview=preview,
                                   strategy=s.strategies.get(strategy_id), strategy_id=strategy_id,
                                   form_lists=FORM_LISTS, **_common())
        evaluation = s.research.add_sweep(experiment_id, strategy_id, form)
    except EvaluationInvalid as err:
        return _render_sweep_form(e, strategy_id, form, err.problems, 400)
    except SweepNeedsConfirmation as err:
        return _render_sweep_form(e, strategy_id, form, [str(err)], 400)
    except (ValueError, LookupError) as err:
        return _render_sweep_form(e, strategy_id, form, [str(err)], 400)
    flash(f"Sweep '{evaluation.name}' started: {evaluation.grid.count} run(s), one backtest at a time in a "
          f"background worker.", "success")
    return redirect(url_for("research_experiments.experiment", experiment_id=experiment_id))


@research_experiments_bp.route("/experiments/<int:experiment_id>/sweeps/<int:evaluation_id>/<action>",
                               methods=["POST"])
def sweep_action(experiment_id: int, evaluation_id: int, action: str):
    s = services()
    _experiment_or_404(experiment_id)
    try:
        if action == "cancel":
            s.research.cancel_sweep(experiment_id, evaluation_id)
            flash("Sweep cancelled: no further run starts (a backtest already running finishes).", "warning")
        elif action == "resume":
            s.research.resume_sweep(experiment_id, evaluation_id)
            flash("Sweep resumed: the runs left start now.", "success")
        else:
            abort(404)
    except LookupError:
        abort(404)
    except ValueError as err:
        flash(str(err), "danger")
    return redirect(url_for("research_experiments.experiment", experiment_id=experiment_id))


@research_experiments_bp.route("/experiments/<int:experiment_id>/runs/<int:configuration_id>")
def run(experiment_id: int, configuration_id: int):
    s = services()
    e = _experiment_or_404(experiment_id)
    try:
        r = s.research.run_detail(experiment_id, configuration_id)
    except LookupError:
        abort(404)
    return render_template("research_experiments/run.html", e=e, r=r,
                           snapshot_json=json.dumps(r["configuration"].snapshot, indent=2, sort_keys=True,
                                                    default=str), **_common())


@research_experiments_bp.route("/experiments/<int:experiment_id>/runs/<int:configuration_id>/rerun",
                               methods=["POST"])
def rerun(experiment_id: int, configuration_id: int):
    s = services()
    _experiment_or_404(experiment_id)
    try:
        evaluation, _ = s.research.rerun(experiment_id, configuration_id)
        flash(f"Re-run started ('{evaluation.name}'): the saved configuration on its locked candidate strategy. "
              f"The original run is kept.", "success")
    except LookupError:
        abort(404)
    except ValueError as err:
        flash(str(err), "danger")
    return redirect(url_for("research_experiments.experiment", experiment_id=experiment_id))


@research_experiments_bp.route("/experiments/compare")
def compare():
    import pandas as pd

    s = services()
    ids = [int(i) for i in request.args.getlist("run") if i.isdigit()]
    if len(ids) < 2:
        flash("Select at least two runs to compare.", "warning")
        return redirect(request.referrer or url_for("research_experiments.experiments"))
    try:
        c = s.comparison.compare(ids, metric=request.args.get("metric", "Sharpe"))
    except LookupError as err:
        flash(str(err), "danger")
        return redirect(url_for("research_experiments.experiments"))
    equity = drawdown = None
    series, notes = s.comparison.cumulative(c["runs"])
    if series:
        from src.application.services.research import research_renderer as rr
        frame = pd.DataFrame(series).sort_index()
        equity = rr.png(rr.fig_series(frame, "Cumulative return", ylabel="cumulative return"))
        wealth = 1.0 + frame.ffill()
        drawdown = rr.png(rr.fig_series(wealth / wealth.cummax() - 1.0, "Drawdown", ylabel="drawdown"))
    return render_template("research_experiments/compare.html", c=c, equity=equity, drawdown=drawdown, notes=notes,
                           ids=ids, **_common())
