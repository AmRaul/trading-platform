"""bots.exchange_account_id — бот на счёте Bitget (exchange_accounts)

Revision ID: e5f6a7b8c9d1
Revises: d4e5f6a7b8c0
Create Date: 2026-12-10 21:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e5f6a7b8c9d1'
down_revision: Union[str, None] = 'd4e5f6a7b8c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bots', sa.Column('exchange_account_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_bots_exchange_account_id', 'bots', 'exchange_accounts',
                          ['exchange_account_id'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_bots_exchange_account_id', 'bots', type_='foreignkey')
    op.drop_column('bots', 'exchange_account_id')
