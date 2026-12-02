"""Accedi con Mamify: clients log in only through their Mamify account

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('clients', sa.Column('mamify_id', sa.String(64), nullable=True))
    op.add_column('clients', sa.Column('mamify_invite_code', sa.String(64), nullable=False, server_default=''))
    op.add_column('clients', sa.Column('mamify_email_verified', sa.Boolean(), nullable=False, server_default='false'))
    op.create_index('uq_clients_mamify_id', 'clients', ['mamify_id'], unique=True,
                    postgresql_where=sa.text('mamify_id IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('uq_clients_mamify_id', table_name='clients')
    op.drop_column('clients', 'mamify_email_verified')
    op.drop_column('clients', 'mamify_invite_code')
    op.drop_column('clients', 'mamify_id')
