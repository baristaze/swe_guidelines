"""A person reads the open invitations sent to the address their sign-in
proved, across tenants: the index that read walks, and the proven address on
the credential a sign-in issues.

Revision ID: 202612151500
Revises: 202612061200
"""

from acme.om.storage.migrate import run_sql
from acme.om.storage.roles import DatabaseRole

revision = "202612151500"
down_revision = "202612061200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(DatabaseRole.CORE, "202612151500_a_person_reads_their_open_invitations.up.sql")


def downgrade() -> None:
    run_sql(DatabaseRole.CORE, "202612151500_a_person_reads_their_open_invitations.down.sql")
