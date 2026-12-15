"""
Local SQLAlchemy repository of research experiments. Like the strategy repositories it raises on failure (after
rolling back): an experiment that was not saved must never look saved.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from src.domain.ports.research.research_experiment_port import ResearchExperimentPort
from src.infrastructure.models.research.research_experiment import ResearchExperimentModel
from src.infrastructure.repositories.mappers.research.research_experiment_mapper import ResearchExperimentMapper


class ResearchExperimentRepository(ResearchExperimentPort):

    def __init__(self, session: Session, factory=None):
        self.session = session
        self.factory = factory

    def _row(self, id: int):
        return self.session.query(ResearchExperimentModel).filter(ResearchExperimentModel.id == id).one_or_none()

    def _save(self, entity, orm):
        try:
            ResearchExperimentMapper.copy_to_orm(entity, orm)
            self.session.add(orm)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        entity.id = orm.id
        return entity

    def get_by_id(self, id: int):
        return ResearchExperimentMapper.to_domain(self._row(id))

    def get_by_name(self, name: str):
        return ResearchExperimentMapper.to_domain(self.session.query(ResearchExperimentModel)
                                                  .filter(ResearchExperimentModel.name == name).one_or_none())

    def get_all(self, include_archived: bool = False) -> list:
        query = self.session.query(ResearchExperimentModel)
        if not include_archived:
            query = query.filter(ResearchExperimentModel.archived == False)  # noqa: E712  (IS 0 is invalid on SQL Server)
        return [ResearchExperimentMapper.to_domain(r) for r in query.order_by(ResearchExperimentModel.id.desc())]

    def add(self, entity):
        if entity.created_at is None:
            entity.created_at = datetime.utcnow()
        entity.updated_at = entity.updated_at or entity.created_at
        return self._save(entity, ResearchExperimentModel())

    def update(self, entity):
        orm = self._row(entity.id) if entity.id is not None else None
        if orm is None:
            raise LookupError(f"research experiment {entity.id} does not exist")
        return self._save(entity, orm)
