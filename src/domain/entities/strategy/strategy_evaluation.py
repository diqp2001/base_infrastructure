"""
StrategyEvaluation — a research experiment on a strategy: one model tried over many combinations of training
frequency, trading frequency, stock universe and factor universe, compared, and (only on request) one adopted.

    Strategy ──< StrategyEvaluation ──< StrategyEvaluationConfiguration ──1 StrategyExperiment (the execution run)

* An evaluation never changes its strategy. Each configuration runs on its OWN candidate strategy (a copy of the
  evaluated strategy with the configuration's settings, locked by its experiment); the execution run is the existing
  StrategyExperiment of that candidate (results folder, provenance, backtest_runs row).
* Adopting a configuration ("use") creates the strategy's next version with the configuration's settings and records
  it on the configuration (``selected_strategy_id``); the evaluated version is untouched.
* ``EvaluationGrid`` is the Cartesian product of the selected options. ``None`` in an axis means "the strategy's
  current setting" (e.g. a project whose trading frequency is not a setting).

Statuses
  evaluation      pending -> running -> completed | completed_with_errors | failed;  pending / running -> cancelled
  configuration   pending -> running -> succeeded | failed;  pending -> invalid (cannot be built) | cancelled
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.domain.entities.entity import Entity
from src.domain.entities.strategy.frequency import Frequency

# evaluation statuses
PENDING, RUNNING, COMPLETED, COMPLETED_WITH_ERRORS, FAILED, CANCELLED = (
    "pending", "running", "completed", "completed_with_errors", "failed", "cancelled")
EVALUATION_STATUSES = (PENDING, RUNNING, COMPLETED, COMPLETED_WITH_ERRORS, FAILED, CANCELLED)
EVALUATION_FINISHED = (COMPLETED, COMPLETED_WITH_ERRORS, FAILED, CANCELLED)

# configuration statuses
SUCCEEDED, INVALID = "succeeded", "invalid"
CONFIGURATION_STATUSES = (PENDING, RUNNING, SUCCEEDED, FAILED, INVALID, CANCELLED)
CONFIGURATION_FINISHED = (SUCCEEDED, FAILED, INVALID, CANCELLED)

AXES = ("model_type", "training_frequency", "trading_frequency", "stock_universe_id", "factor_universe_id")
MAX_CONFIGURATIONS = 1000


def _frequency_token(value: Optional[str], what: str) -> Optional[str]:
    if value in (None, ""):
        return None
    frequency = Frequency.parse(str(value))
    if frequency is None:
        raise ValueError(f"{what}: '{value}' is not a frequency ('1d', '2w', '1mo', '10m', ...)")
    return frequency.token


def _universe_id(value: Any, what: str) -> Optional[int]:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{what}: {value!r} is not a universe id")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: {value!r} is not a universe id")
    if number < 1:
        raise ValueError(f"{what}: {value!r} is not a universe id")
    return number


def _unique(values: Sequence[Any], what: str) -> Tuple[Any, ...]:
    if not values:
        raise ValueError(f"select at least one {what}")
    out = []
    for v in values:
        if v in out:
            raise ValueError(f"{what}: {v if v is not None else 'current'} is selected twice")
        out.append(v)
    return tuple(out)


@dataclass(frozen=True)
class EvaluationGrid:
    """The selected options of each axis (None = keep the strategy's current setting)."""
    model_types: Tuple[Optional[str], ...] = (None,)
    training_frequencies: Tuple[Optional[str], ...] = (None,)
    trading_frequencies: Tuple[Optional[str], ...] = (None,)
    stock_universe_ids: Tuple[Optional[int], ...] = (None,)
    factor_universe_ids: Tuple[Optional[int], ...] = (None,)

    @classmethod
    def of(cls, model_types=(None,), training_frequencies=(None,), trading_frequencies=(None,),
           stock_universe_ids=(None,), factor_universe_ids=(None,)) -> "EvaluationGrid":
        """Normalised and checked: frequency tokens, universe ids, no empty axis, no duplicate."""
        return cls(
            model_types=_unique([(str(m).strip() or None) if m is not None else None for m in model_types], "model"),
            training_frequencies=_unique([_frequency_token(f, "Training frequency") for f in training_frequencies],
                                         "training frequency"),
            trading_frequencies=_unique([_frequency_token(f, "Trading frequency") for f in trading_frequencies],
                                        "trading frequency"),
            stock_universe_ids=_unique([_universe_id(u, "Stock universe") for u in stock_universe_ids],
                                       "stock universe"),
            factor_universe_ids=_unique([_universe_id(u, "Factor universe") for u in factor_universe_ids],
                                        "factor universe"),
        )

    @property
    def sizes(self) -> Dict[str, int]:
        return {"model_type": len(self.model_types), "training_frequency": len(self.training_frequencies),
                "trading_frequency": len(self.trading_frequencies), "stock_universe_id": len(self.stock_universe_ids),
                "factor_universe_id": len(self.factor_universe_ids)}

    @property
    def count(self) -> int:
        n = 1
        for size in self.sizes.values():
            n *= size
        return n

    def combinations(self) -> List[Dict[str, Any]]:
        """Every combination, in a fixed order (model, training, trading, stock universe, factor universe)."""
        return [dict(zip(AXES, values)) for values in itertools.product(
            self.model_types, self.training_frequencies, self.trading_frequencies, self.stock_universe_ids,
            self.factor_universe_ids)]

    def to_dict(self) -> Dict[str, List[Any]]:
        return {"model_types": list(self.model_types), "training_frequencies": list(self.training_frequencies),
                "trading_frequencies": list(self.trading_frequencies),
                "stock_universe_ids": list(self.stock_universe_ids),
                "factor_universe_ids": list(self.factor_universe_ids)}

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "EvaluationGrid":
        data = data or {}
        return cls.of(**{k: data.get(k) or [None] for k in (
            "model_types", "training_frequencies", "trading_frequencies", "stock_universe_ids",
            "factor_universe_ids")})


class StrategyEvaluation(Entity):

    def __init__(self, strategy_id: int, name: str, evaluation_start: date, evaluation_end: date,
                 initial_capital: float, grid: Optional[EvaluationGrid] = None, id: Optional[int] = None,
                 description: str = "", status: str = PENDING, created_at: Optional[datetime] = None,
                 started_at: Optional[datetime] = None, completed_at: Optional[datetime] = None,
                 pid: Optional[int] = None, host: Optional[str] = None, log_path: Optional[str] = None,
                 heartbeat_at: Optional[datetime] = None, error: Optional[str] = None):
        super().__init__(id)
        if not (name or "").strip():
            raise ValueError("an evaluation needs a name")
        if status not in EVALUATION_STATUSES:
            raise ValueError(f"unknown evaluation status '{status}'")
        if evaluation_start is None or evaluation_end is None or evaluation_end <= evaluation_start:
            raise ValueError(f"the evaluation end {evaluation_end} must be after its start {evaluation_start}")
        if not initial_capital or float(initial_capital) <= 0:
            raise ValueError("the starting capital must be positive")
        self.strategy_id = strategy_id
        self.name = name.strip()
        self.description = description or ""
        self.evaluation_start = evaluation_start
        self.evaluation_end = evaluation_end
        self.initial_capital = float(initial_capital)
        self.grid = grid or EvaluationGrid()
        self.status = status
        self.created_at = created_at
        self.started_at = started_at
        self.completed_at = completed_at
        self.pid = pid
        self.host = host
        self.log_path = log_path
        self.heartbeat_at = heartbeat_at
        self.error = error

    @property
    def is_finished(self) -> bool:
        return self.status in EVALUATION_FINISHED

    def start(self, pid: int, host: str, at: datetime) -> None:
        """A worker takes it (again: a resumed evaluation goes back to running)."""
        if self.status not in (PENDING, RUNNING, FAILED):
            raise ValueError(f"evaluation {self.id} cannot start from status '{self.status}'")
        self.status, self.pid, self.host, self.heartbeat_at, self.error = RUNNING, pid, host, at, None
        self.started_at = self.started_at or at
        self.completed_at = None

    def beat(self, at: datetime) -> None:
        self.heartbeat_at = at

    def finish(self, at: datetime, statuses: Sequence[str]) -> None:
        """Every configuration ended: completed when all succeeded, failed when none did, else with errors."""
        if self.status == CANCELLED:
            return
        statuses = list(statuses)
        if any(s not in CONFIGURATION_FINISHED for s in statuses):
            raise ValueError("an evaluation finishes when every configuration has ended")
        succeeded = sum(s == SUCCEEDED for s in statuses)
        if statuses and succeeded == len(statuses):
            self.status = COMPLETED
        elif succeeded == 0:
            self.status = FAILED
            self.error = self.error or "no configuration succeeded"
        else:
            self.status = COMPLETED_WITH_ERRORS
        self.completed_at = at

    def fail(self, at: datetime, error: str) -> None:
        if self.status in (COMPLETED, COMPLETED_WITH_ERRORS, CANCELLED):
            raise ValueError(f"evaluation {self.id} is already {self.status}")
        self.status, self.completed_at, self.error = FAILED, at, error

    def cancel(self, at: datetime) -> None:
        if self.status in (COMPLETED, COMPLETED_WITH_ERRORS, CANCELLED):
            raise ValueError(f"evaluation {self.id} is already {self.status}")
        self.status, self.completed_at = CANCELLED, at

    def __repr__(self) -> str:
        return f"<StrategyEvaluation(id={self.id}, strategy={self.strategy_id}, {self.name!r}, {self.status})>"


class StrategyEvaluationConfiguration(Entity):
    """One combination of an evaluation. ``request`` = the combination as selected; ``snapshot`` = what exactly ran
    (candidate strategy definition and sections, window, code commit), written when it is built."""

    def __init__(self, evaluation_id: int, position: int, model_type: Optional[str] = None,
                 training_frequency: Optional[str] = None, trading_frequency: Optional[str] = None,
                 stock_universe_id: Optional[int] = None, factor_universe_id: Optional[int] = None,
                 id: Optional[int] = None, status: str = PENDING, snapshot: Optional[Dict[str, Any]] = None,
                 candidate_strategy_id: Optional[int] = None, experiment_id: Optional[int] = None,
                 started_at: Optional[datetime] = None, completed_at: Optional[datetime] = None,
                 error: Optional[str] = None, selected_strategy_id: Optional[int] = None,
                 selected_at: Optional[datetime] = None):
        super().__init__(id)
        if status not in CONFIGURATION_STATUSES:
            raise ValueError(f"unknown configuration status '{status}'")
        if int(position) < 1:
            raise ValueError("a configuration position starts at 1")
        self.evaluation_id = evaluation_id
        self.position = int(position)
        self.model_type = model_type
        self.training_frequency = _frequency_token(training_frequency, "Training frequency")
        self.trading_frequency = _frequency_token(trading_frequency, "Trading frequency")
        self.stock_universe_id = _universe_id(stock_universe_id, "Stock universe")
        self.factor_universe_id = _universe_id(factor_universe_id, "Factor universe")
        self.status = status
        self.snapshot: Dict[str, Any] = dict(snapshot or {})
        self.candidate_strategy_id = candidate_strategy_id
        self.experiment_id = experiment_id
        self.started_at = started_at
        self.completed_at = completed_at
        self.error = error
        self.selected_strategy_id = selected_strategy_id
        self.selected_at = selected_at

    @property
    def request(self) -> Dict[str, Any]:
        return {axis: getattr(self, axis) for axis in AXES}

    @property
    def is_finished(self) -> bool:
        return self.status in CONFIGURATION_FINISHED

    def start(self, at: datetime, candidate_strategy_id: int, snapshot: Dict[str, Any]) -> None:
        if self.status not in (PENDING, RUNNING):
            raise ValueError(f"configuration {self.id} cannot start from status '{self.status}'")
        self.status, self.started_at = RUNNING, self.started_at or at
        self.candidate_strategy_id = candidate_strategy_id
        self.snapshot = dict(snapshot)

    def attach_run(self, experiment_id: int) -> None:
        if self.status != RUNNING:
            raise ValueError(f"configuration {self.id} is {self.status}: no run to attach")
        self.experiment_id = experiment_id

    def succeed(self, at: datetime) -> None:
        self._end(SUCCEEDED, at, None)

    def fail(self, at: datetime, error: str) -> None:
        self._end(FAILED, at, error)

    def invalidate(self, at: datetime, error: str) -> None:
        """It cannot be built or validated (e.g. a factor universe with no candidate of the model)."""
        self._end(INVALID, at, error)

    def cancel(self, at: datetime) -> None:
        if self.status != PENDING:
            raise ValueError(f"configuration {self.id} is {self.status}: only a pending one is cancelled")
        self._end(CANCELLED, at, None)

    def _end(self, status: str, at: datetime, error: Optional[str]) -> None:
        if self.is_finished:
            raise ValueError(f"configuration {self.id} is already {self.status}")
        self.status, self.completed_at, self.error = status, at, error

    def mark_selected(self, strategy_id: int, at: datetime) -> None:
        if self.status != SUCCEEDED:
            raise ValueError(f"configuration {self.id} is {self.status}: only a succeeded configuration can be used")
        self.selected_strategy_id, self.selected_at = strategy_id, at

    def __repr__(self) -> str:
        return f"<StrategyEvaluationConfiguration(id={self.id}, evaluation={self.evaluation_id}, " \
               f"#{self.position}, {self.status})>"
