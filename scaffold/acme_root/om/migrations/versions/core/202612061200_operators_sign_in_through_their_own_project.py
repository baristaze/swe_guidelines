"""Operators sign in through an identity-provider project of their own, and
the app keeps no second factor: an identity links to its user in that
project, the TOTP secrets are cleared, and the sign-in delays are emptied.
The dead columns and table drop a release later (ADR 0038, ADR 0109).

Revision ID: 202612061200
Revises: 202610221532
"""

from acme.om.storage.migrate import run_sql
from acme.om.storage.roles import DatabaseRole

revision = "202612061200"
down_revision = "202610221532"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(DatabaseRole.CORE, "202612061200_operators_sign_in_through_their_own_project.up.sql")


def downgrade() -> None:
    run_sql(DatabaseRole.CORE, "202612061200_operators_sign_in_through_their_own_project.down.sql")
