from datetime import datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped

from acme.om.storage.tables.base import Base, GlobalIdentifiableMixin


class SignInDelays(GlobalIdentifiableMixin, Base):
    """The wrong-code delays of the in-app second factor, dead: no statement
    names the table, its rows are gone, and it drops a release later, so the
    schema check still compares it until then (ADR 0038)."""

    __tablename__ = "sign_in_delays"
    __table_args__ = (Index("uq_sign_in_delays_email_digest", "email_digest", unique=True),)
    email_digest: Mapped[str]
    failures: Mapped[int]
    last_failed_at: Mapped[datetime]
