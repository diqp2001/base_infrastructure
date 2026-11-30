"""strategy evaluations

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-30

Two new tables, nothing else changes:
  strategy_evaluations                 one row per evaluation of a strategy (research over many configurations)
  strategy_evaluation_configurations   one row per combination: request, snapshot, candidate strategy, its run
                                       (strategy_experiments) and, once adopted, the strategy version created from it

REVIEW BEFORE APPLYING (docs/development/DATABASE_MIGRATIONS.md).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('strategy_evaluations',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('strategy_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('evaluation_start', sa.Date(), nullable=False),
    sa.Column('evaluation_end', sa.Date(), nullable=False),
    sa.Column('initial_capital', sa.Float(), nullable=False),
    sa.Column('grid', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('pid', sa.Integer(), nullable=True),
    sa.Column('host', sa.String(length=200), nullable=True),
    sa.Column('log_path', sa.String(length=500), nullable=True),
    sa.Column('heartbeat_at', sa.DateTime(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['strategy_id'], ['strategies.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('strategy_evaluations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_strategy_evaluations_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_strategy_evaluations_strategy_id'), ['strategy_id'], unique=False)

    op.create_table('strategy_evaluation_configurations',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('evaluation_id', sa.Integer(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('model_type', sa.String(length=100), nullable=True),
    sa.Column('training_frequency', sa.String(length=10), nullable=True),
    sa.Column('trading_frequency', sa.String(length=10), nullable=True),
    sa.Column('stock_universe_id', sa.Integer(), nullable=True),
    sa.Column('factor_universe_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('snapshot', sa.Text(), nullable=True),
    sa.Column('candidate_strategy_id', sa.Integer(), nullable=True),
    sa.Column('experiment_id', sa.Integer(), nullable=True),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('selected_strategy_id', sa.Integer(), nullable=True),
    sa.Column('selected_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['evaluation_id'], ['strategy_evaluations.id'], ),
    sa.ForeignKeyConstraint(['stock_universe_id'], ['universes.id'], ),
    sa.ForeignKeyConstraint(['factor_universe_id'], ['universes.id'], ),
    sa.ForeignKeyConstraint(['candidate_strategy_id'], ['strategies.id'], ),
    sa.ForeignKeyConstraint(['experiment_id'], ['strategy_experiments.id'], ),
    sa.ForeignKeyConstraint(['selected_strategy_id'], ['strategies.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('evaluation_id', 'position', name='uq_strategy_evaluation_position')
    )
    with op.batch_alter_table('strategy_evaluation_configurations', schema=None) as batch_op:
        for column in ('evaluation_id', 'stock_universe_id', 'factor_universe_id', 'status', 'candidate_strategy_id',
                       'experiment_id', 'selected_strategy_id'):
            batch_op.create_index(batch_op.f(f'ix_strategy_evaluation_configurations_{column}'), [column],
                                  unique=False)


def downgrade() -> None:
    with op.batch_alter_table('strategy_evaluation_configurations', schema=None) as batch_op:
        for column in ('selected_strategy_id', 'experiment_id', 'candidate_strategy_id', 'status',
                       'factor_universe_id', 'stock_universe_id', 'evaluation_id'):
            batch_op.drop_index(batch_op.f(f'ix_strategy_evaluation_configurations_{column}'))
    op.drop_table('strategy_evaluation_configurations')
    with op.batch_alter_table('strategy_evaluations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_strategy_evaluations_strategy_id'))
        batch_op.drop_index(batch_op.f('ix_strategy_evaluations_status'))
    op.drop_table('strategy_evaluations')
