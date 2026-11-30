"""client self-registration

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('clients', sa.Column('password_hash', sa.String(length=255), nullable=True))
    op.add_column('clients', sa.Column('registered_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('clients', sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('uq_clients_login_email', 'clients', [sa.text('lower(email)')], unique=True,
                    postgresql_where=sa.text('password_hash IS NOT NULL'))
    # Client codes follow the new app name (IMB-00001 -> IBR-00001).
    op.execute("UPDATE clients SET code = 'IBR-' || substr(code, 5) WHERE code LIKE 'IMB-%'")


def downgrade() -> None:
    op.execute("UPDATE clients SET code = 'IMB-' || substr(code, 5) WHERE code LIKE 'IBR-%'")
    op.drop_index('uq_clients_login_email', table_name='clients')
    op.drop_column('clients', 'last_login_at')
    op.drop_column('clients', 'registered_at')
    op.drop_column('clients', 'password_hash')
