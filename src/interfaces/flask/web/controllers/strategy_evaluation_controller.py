"""
/strategies/<strategy_id>/evaluations — evaluate a strategy's model over many configurations, compare, adopt one.

    GET  /strategies/<id>/evaluations                          the strategy's evaluations
    GET  /strategies/<id>/evaluations/new                      "Evaluate model": model, training / trading
                                                               frequencies, stock / factor universes, period
    POST /strategies/<id>/evaluations                          action=preview -> the count to confirm;
                                                               action=run -> create it, start its worker, redirect
    GET  /strategies/<id>/evaluations/<eid>                    progress, filters, best configurations, matrix,
                                                               results table (sorted, paged), comparison chart
    GET  /strategies/<id>/evaluations/<eid>/status             JSON progress (polled while it runs)
    POST /strategies/<id>/evaluations/<eid>/cancel | resume
    GET  /strategies/<id>/evaluations/<eid>/configurations/<cid>        one configuration, its run, its snapshot
    GET  /strategies/<id>/evaluations/<eid>/configurations/<cid>/use    confirmation
    POST /strategies/<id>/evaluations/<eid>/configurations/<cid>/use    creates the strategy's next version

Every route goes through StrategyEvaluationService (application/services/strategy); the evaluated strategy is never
changed by an evaluation, only by an explicit "use".
"""

from __future__ import annotations

import json

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

from src.interfaces.flask.web.controllers.strategy_controller import services

strategy_evaluations_bp = Blueprint("strategy_evaluations", __name__, url_prefix="/strategies")

FORM_LISTS = ("model_type", "training_frequency", "trading_frequency", "stock_universe_id", "factor_universe_id")


def _strategy_or_404(strategy_id: int):
    try:
        return services().strategies.get(strategy_id)
    except LookupError:
        abort(404)


def _evaluation_or_404(strategy_id: int, evaluation_id: int):
    s = services()
    try:
        evaluation = s.evaluations.get(evaluation_id)
    except LookupError:
        abort(404)
    if evaluation.strategy_id != strategy_id:
        abort(404)
    return evaluation


def _form():
    data = {k: request.form.getlist(k) for k in FORM_LISTS if k in request.form}
    for k in ("name", "description", "start", "end", "initial_capital"):
        data[k] = request.form.get(k, "")
    return data


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations")
def evaluations(strategy_id: int):
    s = services()
    strategy = _strategy_or_404(strategy_id)
    s.evaluations.recover()
    return render_template("strategies/evaluations.html", c=strategy, history=s.evaluations.history(strategy))


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/new")
def new_evaluation(strategy_id: int):
    s = services()
    _strategy_or_404(strategy_id)
    return render_template("strategies/evaluation_new.html", o=s.evaluations.options(strategy_id), form={},
                           problems=[])


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations", methods=["POST"])
def create_evaluation(strategy_id: int):
    from src.application.services.strategy.strategy_evaluation_service import EvaluationInvalid
    s = services()
    _strategy_or_404(strategy_id)
    form = _form()
    try:
        grid, request_info = s.evaluations.build_request(strategy_id, form)
    except EvaluationInvalid as e:
        return render_template("strategies/evaluation_new.html", o=s.evaluations.options(strategy_id), form=form,
                               problems=e.problems), 400
    if request.form.get("action") != "run":
        o = s.evaluations.options(strategy_id)
        return render_template("strategies/evaluation_confirm.html", o=o, grid=grid, info=request_info, form=form,
                               labels=_grid_labels(o, grid))
    evaluation = s.evaluations.create(strategy_id, grid, request_info["name"], request_info["window"],
                                      description=request_info["description"])
    flash(f"Evaluation #{evaluation.id} '{evaluation.name}' started: {grid.count} configuration(s). "
          f"The strategy itself does not change.", "success")
    return redirect(url_for("strategy_evaluations.evaluation", strategy_id=strategy_id, evaluation_id=evaluation.id))


def _grid_labels(options, grid):
    """{axis: [label of each selected value]} for the confirmation page."""
    def label(choices, value):
        wanted = "" if value is None else str(value)
        for c in choices:
            if str(c["value"]) == wanted:
                return c["label"]
        return wanted or "current"
    return {"model_type": [m or "current" for m in grid.model_types],
            "training_frequency": [label(options["training"], v) for v in grid.training_frequencies],
            "trading_frequency": [label(options["trading"], v) for v in grid.trading_frequencies],
            "stock_universe_id": [label(options["stock_universes"], v) for v in grid.stock_universe_ids],
            "factor_universe_id": [label(options["factor_universes"], v) for v in grid.factor_universe_ids]}


def _filters():
    from src.domain.entities.strategy.strategy_evaluation import AXES
    return {axis: request.args.getlist(f"f_{axis}") for axis in AXES + ("status",) if request.args.getlist(f"f_{axis}")}


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/<int:evaluation_id>")
def evaluation(strategy_id: int, evaluation_id: int):
    from src.application.services.strategy.strategy_evaluation_service import LOWER_IS_BETTER, metric_label
    s = services()
    strategy = _strategy_or_404(strategy_id)
    s.evaluations.recover()
    ev = _evaluation_or_404(strategy_id, evaluation_id)
    direction = request.args.get("dir")
    results = s.evaluations.results(evaluation_id, filters=_filters(), sort=request.args.get("sort", "position"),
                                    descending=None if direction not in ("asc", "desc") else direction == "desc",
                                    page=int(request.args.get("page", "1") or 1),
                                    metric=request.args.get("metric", "Sharpe"))
    compare_ids = [int(i) for i in request.args.getlist("compare") if i.isdigit()]
    chart, chart_notes = _comparison_chart(s, evaluation_id, compare_ids) if compare_ids else (None, [])
    return render_template("strategies/evaluation.html", c=strategy, ev=ev, r=results,
                           progress=s.evaluations.progress(evaluation_id), chart=chart, chart_notes=chart_notes,
                           compare_ids=compare_ids, metric_label=metric_label, lower_is_better=LOWER_IS_BETTER,
                           describe=s.evaluations.describe, args=request.args)


def _comparison_chart(s, evaluation_id, configuration_ids):
    """(PNG base64 or None, notes): the selected configurations' cumulative returns on one chart."""
    import pandas as pd

    from src.application.services.research import research_renderer as rr
    series, notes = s.evaluations.cumulative(evaluation_id, configuration_ids)
    if not series:
        return None, notes
    frame = pd.DataFrame(series).sort_index()
    return rr.png(rr.fig_series(frame, "Cumulative return of the selected configurations",
                                ylabel="cumulative return")), notes


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/<int:evaluation_id>/status")
def evaluation_status(strategy_id: int, evaluation_id: int):
    s = services()
    _evaluation_or_404(strategy_id, evaluation_id)
    s.evaluations.recover()
    return jsonify(s.evaluations.progress(evaluation_id))


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/<int:evaluation_id>/<action>", methods=["POST"])
def evaluation_action(strategy_id: int, evaluation_id: int, action: str):
    s = services()
    _evaluation_or_404(strategy_id, evaluation_id)
    try:
        if action == "cancel":
            s.evaluations.cancel(evaluation_id)
            flash("Evaluation cancelled: no further configuration starts (a backtest already running finishes).",
                  "warning")
        elif action == "resume":
            s.evaluations.resume(evaluation_id)
            flash("Evaluation resumed: the configurations left run now.", "success")
        else:
            abort(404)
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("strategy_evaluations.evaluation", strategy_id=strategy_id, evaluation_id=evaluation_id))


def _configuration_context(strategy_id: int, evaluation_id: int, configuration_id: int):
    s = services()
    ev = _evaluation_or_404(strategy_id, evaluation_id)
    try:
        configuration = s.evaluations.get_configuration(evaluation_id, configuration_id)
    except LookupError:
        abort(404)
    experiment = s.experiments.get(configuration.experiment_id) if configuration.experiment_id else None
    labels = s.evaluations.labels(configuration)
    return dict(c=_strategy_or_404(strategy_id), ev=ev, cfg=configuration, experiment=experiment, labels=labels,
                description=s.evaluations.describe(configuration, labels),
                metrics=(experiment.summary.get("metrics") if experiment else None) or {},
                snapshot_json=json.dumps(configuration.snapshot, indent=2, sort_keys=True, default=str))


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/<int:evaluation_id>/configurations/<int:configuration_id>")
def configuration(strategy_id: int, evaluation_id: int, configuration_id: int):
    from src.application.services.strategy.strategy_evaluation_service import metric_label
    s = services()
    ctx = _configuration_context(strategy_id, evaluation_id, configuration_id)
    ctx["artifacts"] = s.experiments.artifacts(ctx["experiment"].id) if ctx["experiment"] else []
    ctx["selected_strategy"] = (s.strategies.get(ctx["cfg"].selected_strategy_id)
                                if ctx["cfg"].selected_strategy_id else None)
    return render_template("strategies/evaluation_configuration.html", metric_label=metric_label, **ctx)


@strategy_evaluations_bp.route("/<int:strategy_id>/evaluations/<int:evaluation_id>/configurations/"
                               "<int:configuration_id>/use", methods=["GET", "POST"])
def use_configuration(strategy_id: int, evaluation_id: int, configuration_id: int):
    from src.application.services.strategy.strategy_evaluation_service import metric_label
    s = services()
    ctx = _configuration_context(strategy_id, evaluation_id, configuration_id)
    if request.method == "GET":
        return render_template("strategies/evaluation_use.html", metric_label=metric_label, **ctx)
    try:
        new = s.evaluations.use(evaluation_id, configuration_id)
    except (ValueError, LookupError) as e:
        flash(str(e), "danger")
        return redirect(url_for("strategy_evaluations.configuration", strategy_id=strategy_id,
                                evaluation_id=evaluation_id, configuration_id=configuration_id))
    flash(f"'{new.name}' v{new.version} now uses configuration #{ctx['cfg'].position} of evaluation "
          f"#{evaluation_id} ({ctx['description']}). Version {ctx['c'].version} is kept as it was.", "success")
    return redirect(url_for("strategies.view", configuration_id=new.id))
