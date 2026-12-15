"""
research_experiments — one row per research investigation (added 2026-12-14, Alembic revision 0003).

Its runs are the configurations of its sweeps: strategy_evaluations.experiment_id points here (nullable: an
evaluation made from a strategy page belongs to no experiment). Domain: src/domain/entities/research/experiment.py.
"""

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from src.infrastructure.models import ModelBase as Base


class ResearchExperimentModel(Base):
    __tablename__ = "research_experiments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False, unique=True)
    description = Column(Text, nullable=True)
    experiment_type = Column(String(40), nullable=False, index=True)
    project = Column(String(200), nullable=True, index=True)       # a project folder / strategy type, free text
    archived = Column(Boolean, nullable=False, default=False)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=True)

    def __repr__(self) -> str:
        return f"<ResearchExperimentModel(id={self.id}, {self.name!r})>"
