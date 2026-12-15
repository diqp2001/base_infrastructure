"""
StrategyServices — wires the strategy use cases onto a database (what the Flask routes and the worker use).

``from_database()`` connects to the configured database (SQL Server base_infra by default; new tables are created on
connection). Tests build it on an in-memory SQLite session with ``StrategyServices(session=...)``.
"""

from __future__ import annotations

from typing import Callable, Optional

from src.application.services.strategy.strategy_service import StrategyService
from src.application.services.strategy.experiment_service import ExperimentService, JobRunner
from src.application.services.strategy.project_adapters import ProjectRegistry


class StrategyServices:

    def __init__(self, session, database_service=None, registry: Optional[ProjectRegistry] = None,
                 runner: Optional[JobRunner] = None, session_factory: Optional[Callable] = None, **experiment_kwargs):
        from src.infrastructure.repositories.local_repo.ml.model_artifact_repository import ModelArtifactRepository
        from src.infrastructure.repositories.local_repo.strategy.strategy_repositories import (
            StrategyExperimentRepository,
            StrategyRepository,
        )
        self.session = session
        self.database_service = database_service
        self.session_factory = session_factory
        self.registry = registry or ProjectRegistry()
        self.strategy_repository = StrategyRepository(session)
        self.configuration_repository = self.strategy_repository      # former name
        self.experiment_repository = StrategyExperimentRepository(session)
        self.strategies = StrategyService(self.strategy_repository, self.registry)
        self.configurations = self.strategies                          # former name
        from types import SimpleNamespace

        from src.application.services.strategy.strategy_design_service import StrategyDesignService
        from src.infrastructure.repositories.local_repo.universe.universe_membership_repositories import (
            UniverseFactorRepository,
        )
        from src.infrastructure.repositories.local_repo.universe.universe_repository import UniverseRepository
        self.design = StrategyDesignService(
            SimpleNamespace(strategy_local_repo=self.strategy_repository,
                            universe_local_repo=UniverseRepository(session),
                            universe_factor_local_repo=UniverseFactorRepository(session)),
            strategy_service=self.strategies)
        evaluation_kwargs = {k: experiment_kwargs.pop(k) for k in ("evaluation_runner", "sleep", "poll_seconds")
                             if k in experiment_kwargs}
        self.experiments = ExperimentService(self.experiment_repository, self.strategies, runner=runner,
                                             artifact_repository=ModelArtifactRepository(session),
                                             **experiment_kwargs)
        self.evaluations = self._evaluation_service(session, **evaluation_kwargs)
        self.research = self._research_service(session)

    def _research_service(self, session):
        """Research experiments (investigations grouping sweeps of any strategies) and their comparison."""
        from src.application.services.research_experiments.experiment_comparison_service import (
            ExperimentComparisonService,
        )
        from src.application.services.research_experiments.research_experiment_service import (
            ResearchExperimentService,
        )
        from src.infrastructure.repositories.local_repo.backtest.backtest_run_repository import (
            BacktestRunModelLinkRepository,
            BacktestRunRepository,
        )
        from src.infrastructure.repositories.local_repo.research.research_experiment_repository import (
            ResearchExperimentRepository,
        )
        research = ResearchExperimentService(ResearchExperimentRepository(session), self.evaluations,
                                             backtest_runs=BacktestRunRepository(session),
                                             model_links=BacktestRunModelLinkRepository(session),
                                             clock=self.experiments.clock)
        self.comparison = ExperimentComparisonService(research)
        return research

    def _evaluation_service(self, session, evaluation_runner=None, **kwargs):
        """StrategyEvaluationService on the same session: its own worker process per evaluation, the experiments
        above for the runs, the designer for the candidate strategies."""
        from src.application.services.strategy.strategy_evaluation_service import (
            DEFAULT_EVALUATIONS_ROOT,
            StrategyEvaluationService,
        )
        from src.infrastructure.repositories.local_repo.strategy.strategy_repositories import (
            StrategyEvaluationConfigurationRepository,
            StrategyEvaluationRepository,
        )
        e = self.experiments
        root = (e.results_root.parent / "strategy_evaluations"
                if e.results_root.name != "strategy_experiments" else DEFAULT_EVALUATIONS_ROOT)
        return StrategyEvaluationService(
            StrategyEvaluationRepository(session), StrategyEvaluationConfigurationRepository(session),
            self.strategies, self.design, e, self.registry, runner=evaluation_runner, results_root=root,
            clock=e.clock, is_alive=e.is_alive, host=e.host, refresh=session.expire_all, **kwargs)

    def new_experiment_repository(self):
        """A repository on its OWN session (the worker's heartbeat thread must not share the run's session)."""
        from src.infrastructure.repositories.local_repo.strategy.strategy_repositories import (
            StrategyExperimentRepository,
        )
        if self.session_factory is None:
            raise RuntimeError("no session factory: heartbeats need their own database session")
        return StrategyExperimentRepository(self.session_factory())

    @classmethod
    def from_database(cls, db_type: str = "sql_server", **kwargs) -> "StrategyServices":
        from sqlalchemy.orm import sessionmaker

        from src.application.services.database_service.database_service import DatabaseService
        database_service = DatabaseService(db_type)
        database_service.set_ext_db()
        engine = database_service.session.get_bind()
        return cls(database_service.session, database_service=database_service,
                   session_factory=sessionmaker(bind=engine), **kwargs)
