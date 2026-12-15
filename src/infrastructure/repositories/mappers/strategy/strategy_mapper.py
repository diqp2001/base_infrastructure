"""
Mappers between the strategy domain (Strategy, StrategyExperiment) and its ORM models (JSON text <-> dicts).
"""

import json
from typing import Optional

from src.domain.entities.strategy.strategy import DEFINITION_FIELDS, Strategy
from src.domain.entities.strategy.strategy_experiment import StrategyExperiment
from src.infrastructure.models.strategy.strategy import StrategyExperimentModel, StrategyModel


def _dumps(value) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _loads(text: Optional[str]) -> dict:
    if not text:
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class StrategyMapper:
    """The strategies row holds identity / status; the parameters (sections + typed definition) come from the
    strategy_parameter_values rows (StrategyRepository reads and writes them)."""

    @staticmethod
    def to_domain(orm: Optional[StrategyModel], sections: Optional[dict] = None,
                  definition: Optional[dict] = None) -> Optional[Strategy]:
        if orm is None:
            return None
        definition = definition or {}
        return Strategy(
            id=orm.id, name=orm.name, strategy_type=orm.strategy_type, sections=sections or {},
            description=orm.description or "", version=orm.version, parent_id=orm.parent_id, status=orm.status,
            universe_id=orm.universe_id, created_at=orm.created_at, validated_at=orm.validated_at,
            locked_at=orm.locked_at, **{f: definition.get(f) for f in DEFINITION_FIELDS},
        )

    @staticmethod
    def copy_to_orm(entity: Strategy, orm: StrategyModel) -> StrategyModel:
        orm.name = entity.name
        orm.version = entity.version
        orm.parent_id = entity.parent_id
        orm.strategy_type = entity.strategy_type
        orm.description = entity.description
        orm.status = entity.status
        orm.content_hash = entity.content_hash
        orm.universe_id = entity.universe_id
        orm.created_at = entity.created_at
        orm.validated_at = entity.validated_at
        orm.locked_at = entity.locked_at
        return orm


StrategyConfigurationMapper = StrategyMapper      # former name


class StrategyExperimentMapper:

    FIELDS = ("strategy_id", "strategy_hash", "strategy_type", "kind", "status", "results_dir", "log_path",
              "pid", "host", "created_at", "started_at", "finished_at", "heartbeat_at", "error",
              "backtest_start", "backtest_end", "initial_capital")

    @staticmethod
    def to_domain(orm: Optional[StrategyExperimentModel]) -> Optional[StrategyExperiment]:
        if orm is None:
            return None
        return StrategyExperiment(
            id=orm.id, provenance=_loads(orm.provenance), summary=_loads(orm.summary),
            **{f: getattr(orm, f) for f in StrategyExperimentMapper.FIELDS},
        )

    @staticmethod
    def copy_to_orm(entity: StrategyExperiment, orm: StrategyExperimentModel) -> StrategyExperimentModel:
        for f in StrategyExperimentMapper.FIELDS:
            setattr(orm, f, getattr(entity, f))
        orm.provenance = _dumps(entity.provenance)
        orm.summary = _dumps(entity.summary)
        return orm


class StrategyEvaluationMapper:

    FIELDS = ("strategy_id", "name", "description", "status", "evaluation_start", "evaluation_end",
              "initial_capital", "created_at", "started_at", "completed_at", "pid", "host", "log_path",
              "heartbeat_at", "error", "experiment_id")

    @staticmethod
    def to_domain(orm):
        if orm is None:
            return None
        from src.domain.entities.strategy.strategy_evaluation import EvaluationGrid, StrategyEvaluation
        return StrategyEvaluation(id=orm.id, grid=EvaluationGrid.from_dict(_loads(orm.grid)),
                                  **{f: getattr(orm, f) for f in StrategyEvaluationMapper.FIELDS})

    @staticmethod
    def copy_to_orm(entity, orm):
        for f in StrategyEvaluationMapper.FIELDS:
            setattr(orm, f, getattr(entity, f))
        orm.grid = _dumps(entity.grid.to_dict())
        return orm


class StrategyEvaluationConfigurationMapper:

    FIELDS = ("evaluation_id", "position", "model_type", "training_frequency", "trading_frequency",
              "stock_universe_id", "factor_universe_id", "status", "candidate_strategy_id", "experiment_id",
              "started_at", "completed_at", "error", "selected_strategy_id", "selected_at",
              "source_configuration_id")

    @staticmethod
    def to_domain(orm):
        if orm is None:
            return None
        from src.domain.entities.strategy.strategy_evaluation import StrategyEvaluationConfiguration
        return StrategyEvaluationConfiguration(
            id=orm.id, snapshot=_loads(orm.snapshot), parameters=_loads(orm.parameters),
            **{f: getattr(orm, f) for f in StrategyEvaluationConfigurationMapper.FIELDS})

    @staticmethod
    def copy_to_orm(entity, orm):
        for f in StrategyEvaluationConfigurationMapper.FIELDS:
            setattr(orm, f, getattr(entity, f))
        orm.snapshot = _dumps(entity.snapshot)
        orm.parameters = _dumps(entity.parameters) if entity.parameters else None
        return orm
