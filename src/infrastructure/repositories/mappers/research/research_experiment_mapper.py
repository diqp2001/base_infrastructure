"""ResearchExperiment <-> research_experiments."""

from src.domain.entities.research.experiment import ResearchExperiment


class ResearchExperimentMapper:

    FIELDS = ("name", "description", "experiment_type", "project", "archived", "created_by", "created_at",
              "updated_at")

    @staticmethod
    def to_domain(orm):
        if orm is None:
            return None
        return ResearchExperiment(id=orm.id, **{f: getattr(orm, f) for f in ResearchExperimentMapper.FIELDS})

    @staticmethod
    def copy_to_orm(entity, orm):
        for f in ResearchExperimentMapper.FIELDS:
            setattr(orm, f, getattr(entity, f))
        return orm
