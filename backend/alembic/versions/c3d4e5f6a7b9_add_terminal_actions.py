"""terminal_actions — журнал ручных действий терминала

Revision ID: c3d4e5f6a7b9
Revises: b1c2d3e4f5a7
Create Date: 2026-12-10 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c3d4e5f6a7b9'
down_revision: Union[str, None] = 'b1c2d3e4f5a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'terminal_actions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('exchange', sa.String(), nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('account_name', sa.String(), nullable=True),
        sa.Column('action', sa.String(), nullable=False),
        sa.Column('symbol', sa.String(), nullable=True),
        sa.Column('side', sa.String(), nullable=True),
        sa.Column('order_type', sa.String(), nullable=True),
        sa.Column('amount_usdt', sa.Float(), nullable=True),
        sa.Column('price', sa.Float(), nullable=True),
        sa.Column('leverage', sa.Integer(), nullable=True),
        sa.Column('stop_loss', sa.Float(), nullable=True),
        sa.Column('take_profit', sa.Float(), nullable=True),
        sa.Column('fraction', sa.Float(), nullable=True),
        sa.Column('order_id', sa.String(), nullable=True),
        sa.Column('client_id', sa.String(), nullable=True),
        sa.Column('success', sa.Boolean(), nullable=False),
        sa.Column('error', sa.String(), nullable=True),
        sa.Column('request', sa.JSON(), nullable=True),
        sa.Column('response', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_terminal_actions_id', 'terminal_actions', ['id'])
    op.create_index('ix_terminal_actions_user_id', 'terminal_actions', ['user_id'])
    op.create_index('ix_terminal_actions_symbol', 'terminal_actions', ['symbol'])
    op.create_index('ix_terminal_actions_created_at', 'terminal_actions', ['created_at'])


def downgrade() -> None:
    for ix in ('created_at', 'symbol', 'user_id', 'id'):
        op.drop_index(f'ix_terminal_actions_{ix}', table_name='terminal_actions')
    op.drop_table('terminal_actions')
