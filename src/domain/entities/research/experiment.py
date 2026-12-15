"""
ResearchExperiment — a research investigation ("does a monthly-retrained CSM beat a weekly one across universes?"),
independent of any single strategy or model.

    ResearchExperiment ──< StrategyEvaluation (a sweep: one strategy over a grid of configurations)
                                  ──< StrategyEvaluationConfiguration (one EXPERIMENT RUN: request, immutable snapshot,
                                                                       status, timestamps, error)
                                          ──1 StrategyExperiment (the execution: worker process, report summary)
                                                  ──1 backtest_runs (registry: metrics, series, portfolios, models)

An experiment owns no execution state of its own: its runs are the configurations of its sweeps, and its status is
derived from theirs (``experiment_status``). A sweep can target any strategy, so one experiment can compare
different strategies, models, universes and schedules. Re-running a configuration adds a NEW run (a new sweep with
one configuration on the same locked candidate strategy); a run is never overwritten.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from src.domain.entities.entity import Entity

MODEL, STRATEGY, PORTFOLIO_CONSTRUCTION, FACTOR, END_TO_END = (
    "model", "strategy", "portfolio_construction", "factor", "end_to_end")
EXPERIMENT_TYPES = (MODEL, STRATEGY, PORTFOLIO_CONSTRUCTION, FACTOR, END_TO_END)
EXPERIMENT_TYPE_LABELS = {MODEL: "Model research", STRATEGY: "Strategy research",
                          PORTFOLIO_CONSTRUCTION: "Portfolio construction research", FACTOR: "Factor research",
                          END_TO_END: "End-to-end strategy research"}

# derived experiment statuses
DRAFT, RUNNING, COMPLETED, COMPLETED_WITH_ERRORS, FAILED, CANCELLED = (
    "draft", "running", "completed", "completed_with_errors", "failed", "cancelled")

# run (configuration) statuses, as StrategyEvaluationConfiguration names them
_ACTIVE = ("pending", "running")
_SUCCEEDED = "succeeded"
_UNSUCCESSFUL = ("failed", "invalid")


def experiment_status(run_statuses: Iterable[str]) -> str:
    """The experiment's status from its runs: draft without runs, running while one is pending or running,
    completed when every run that ended succeeded, failed when none did, cancelled when all were cancelled."""
    statuses = list(run_statuses)
    if not statuses:
        return DRAFT
    if any(s in _ACTIVE for s in statuses):
        return RUNNING
    ended = [s for s in statuses if s != "cancelled"]
    if not ended:
        return CANCELLED
    succeeded = sum(s == _SUCCEEDED for s in ended)
    if succeeded == len(ended):
        return COMPLETED
    return FAILED if succeeded == 0 else COMPLETED_WITH_ERRORS


class ResearchExperiment(Entity):

    def __init__(self, name: str, experiment_type: str = END_TO_END, description: str = "",
                 project: Optional[str] = None, id: Optional[int] = None, created_at: Optional[datetime] = None,
                 updated_at: Optional[datetime] = None, created_by: Optional[str] = None, archived: bool = False):
        super().__init__(id)
        self.name = self._name(name)
        self.experiment_type = self._type(experiment_type)
        self.description = description or ""
        self.project = (project or "").strip() or None
        self.created_at = created_at
        self.updated_at = updated_at
        self.created_by = created_by
        self.archived = bool(archived)

    @staticmethod
    def _name(name: str) -> str:
        name = (name or "").strip()
        if not name:
            raise ValueError("an experiment needs a name")
        if len(name) > 200:
            raise ValueError("an experiment name has at most 200 characters")
        return name

    @staticmethod
    def _type(experiment_type: str) -> str:
        if experiment_type not in EXPERIMENT_TYPES:
            raise ValueError(f"unknown experiment type '{experiment_type}' ({', '.join(EXPERIMENT_TYPES)})")
        return experiment_type

    @property
    def type_label(self) -> str:
        return EXPERIMENT_TYPE_LABELS[self.experiment_type]

    def edit(self, at: datetime, name: Optional[str] = None, description: Optional[str] = None,
             experiment_type: Optional[str] = None, project: Optional[str] = None) -> None:
        """Metadata only: the runs and their snapshots are never touched."""
        if name is not None:
            self.name = self._name(name)
        if experiment_type is not None:
            self.experiment_type = self._type(experiment_type)
        if description is not None:
            self.description = description
        if project is not None:
            self.project = project.strip() or None
        self.updated_at = at

    def archive(self, at: datetime) -> None:
        self.archived, self.updated_at = True, at

    def __repr__(self) -> str:
        return f"<ResearchExperiment(id={self.id}, {self.name!r}, {self.experiment_type})>"
