"""
Worker process of one strategy evaluation:  python -m src.application.services.strategy.strategy_evaluation_worker <id>

Runs the evaluation's configurations one after the other (StrategyEvaluationService.run): each one's candidate
strategy is built and validated, then backtested as an ordinary strategy experiment (its own worker process). It
ends the evaluation COMPLETED, COMPLETED_WITH_ERRORS or FAILED; an unexpected error fails it with the error (the
configurations left can be resumed from the page).
"""

from __future__ import annotations

import logging
import sys
import traceback


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or not argv[0].isdigit():
        print("usage: python -m src.application.services.strategy.strategy_evaluation_worker <evaluation id>")
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from src.application.services.strategy.strategy_services import StrategyServices
    services = StrategyServices.from_database()
    evaluation_id = int(argv[0])
    try:
        result = services.evaluations.run(evaluation_id)
    except BaseException as e:                    # never leave it RUNNING
        services.session.rollback()
        evaluation = services.evaluations.get(evaluation_id)
        if not evaluation.is_finished:
            evaluation.fail(services.evaluations.clock(),
                            f"{type(e).__name__}: {e}\n{traceback.format_exc()[-4000:]}")
            services.evaluations.evaluations.update(evaluation)
        if not isinstance(e, Exception):
            raise
        print(f"evaluation {evaluation_id}: failed — {e}")
        return 1
    print(f"evaluation {result.id}: {result.status}")
    return 0 if result.status in ("completed", "completed_with_errors", "cancelled") else 1


if __name__ == "__main__":
    raise SystemExit(main())
