"""research experiments

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14

One new table and three nullable columns; existing rows are unchanged (every new column is NULL for them):
  research_experiments                        one row per research investigation (name, type, project, description)
  strategy_evaluations.experiment_id          the experiment a sweep belongs to (NULL: an evaluation made from a
                                              strategy page)
  strategy_evaluation_configurations.parameters                JSON {section.field: value} the run swept
  strategy_evaluation_configurations.source_configuration_id   the run a re-run reproduces

REVIEW BEFORE APPLYING (docs/development/DATABASE_MIGRATIONS.md).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('research_experiments',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('experiment_type', sa.String(length=40), nullable=False),
    sa.Column('project', sa.String(length=200), nullable=True),
    sa.Column('archived', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(length=200), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    with op.batch_alter_table('research_experiments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_research_experiments_experiment_type'), ['experiment_type'],
                              unique=False)
        batch_op.create_index(batch_op.f('ix_research_experiments_project'), ['project'], unique=False)

    with op.batch_alter_table('strategy_evaluations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('experiment_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_strategy_evaluations_experiment_id'), ['experiment_id'], unique=False)
        batch_op.create_foreign_key('fk_strategy_evaluations_experiment_id', 'research_experiments',
                                    ['experiment_id'], ['id'])

    with op.batch_alter_table('strategy_evaluation_configurations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('parameters', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('source_configuration_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_strategy_evaluation_configurations_source_configuration_id'),
                              ['source_configuration_id'], unique=False)
        batch_op.create_foreign_key('fk_strategy_evaluation_configurations_source', 'strategy_evaluation_configurations',
                                    ['source_configuration_id'], ['id'])


def downgrade() -> None:
    with op.batch_alter_table('strategy_evaluation_configurations', schema=None) as batch_op:
        batch_op.drop_constraint('fk_strategy_evaluation_configurations_source', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_strategy_evaluation_configurations_source_configuration_id'))
        batch_op.drop_column('source_configuration_id')
        batch_op.drop_column('parameters')
    with op.batch_alter_table('strategy_evaluations', schema=None) as batch_op:
        batch_op.drop_constraint('fk_strategy_evaluations_experiment_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_strategy_evaluations_experiment_id'))
        batch_op.drop_column('experiment_id')
    with op.batch_alter_table('research_experiments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_research_experiments_project'))
        batch_op.drop_index(batch_op.f('ix_research_experiments_experiment_type'))
    op.drop_table('research_experiments')
