"""
Ports of the strategy domain: where strategies (one row per version) and their experiments are kept.
"""

from abc import ABC, abstractmethod
from typing import List, Optional

from src.domain.entities.strategy.strategy import Strategy
from src.domain.entities.strategy.strategy_experiment import StrategyExperiment


class StrategyPort(ABC):

    @abstractmethod
    def get_by_id(self, id: int) -> Optional[Strategy]: ...

    @abstractmethod
    def get_version(self, name: str, version: int) -> Optional[Strategy]: ...

    @abstractmethod
    def get_versions(self, name: str) -> List[Strategy]: ...

    @abstractmethod
    def latest_version_number(self, name: str) -> int: ...

    @abstractmethod
    def get_by_universe(self, universe_id: int) -> List[Strategy]: ...

    @abstractmethod
    def get_all(self) -> List[Strategy]: ...

    @abstractmethod
    def add(self, entity: Strategy) -> Strategy: ...

    @abstractmethod
    def update(self, entity: Strategy) -> Strategy: ...


StrategyConfigurationPort = StrategyPort          # former name


class StrategyExperimentPort(ABC):

    @abstractmethod
    def get_by_id(self, id: int) -> Optional[StrategyExperiment]: ...

    @abstractmethod
    def get_by_strategy(self, strategy_id: int) -> List[StrategyExperiment]: ...

    @abstractmethod
    def get_by_status(self, status: str) -> List[StrategyExperiment]: ...

    @abstractmethod
    def get_all(self) -> List[StrategyExperiment]: ...

    @abstractmethod
    def add(self, entity: StrategyExperiment) -> StrategyExperiment: ...

    @abstractmethod
    def update(self, entity: StrategyExperiment) -> StrategyExperiment: ...


class StrategyEvaluationPort(ABC):
    """Evaluations of strategies and their configurations (added 2026-11-30)."""

    @abstractmethod
    def get_by_id(self, id: int): ...

    @abstractmethod
    def get_by_strategies(self, strategy_ids: List[int]) -> list: ...

    @abstractmethod
    def get_by_status(self, status: str) -> list: ...

    @abstractmethod
    def add(self, entity): ...

    @abstractmethod
    def update(self, entity): ...


class StrategyEvaluationConfigurationPort(ABC):

    @abstractmethod
    def get_by_id(self, id: int): ...

    @abstractmethod
    def get_by_evaluation(self, evaluation_id: int) -> list: ...

    @abstractmethod
    def next_pending(self, evaluation_id: int): ...

    @abstractmethod
    def status_counts(self, evaluation_id: int) -> dict: ...

    @abstractmethod
    def add_all(self, entities: list) -> int: ...

    @abstractmethod
    def update(self, entity): ...
