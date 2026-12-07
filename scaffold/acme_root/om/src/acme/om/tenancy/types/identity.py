from typing import ClassVar

from acme.om.base import Identifiable, Trackable
from acme.om.context import OperatorRole


class Identity(Identifiable, Trackable):
    """A person, across every tenant. Global by nature: a user is this identity inside one org.

    Acme keeps no password. The identity provider proves the email and hands
    back an issuer and a subject, which this row holds once the person has
    signed in through it; the row, its id, and everything hung on it are
    Acme's own."""

    MANAGER_OWNED_FIELDS: ClassVar[tuple[str, ...]] = (
        "issuer",
        "subject",
        "operator_role",
        "operator_issuer",
        "operator_subject",
        "time_zone",
    )
    """The link to the provider, the allowlist entry, the link to the
    operators' project, and the time zone: set by the manager's own
    operations, never copied from a caller."""

    email: str
    # The provider's name for this person: the issuer and the subject under
    # it, unique together. None until the person first signs in through the
    # provider (a person the seeding or the operator plane made is linked
    # then, by the verified email).
    issuer: str | None = None
    subject: str | None = None
    # The operator allowlist is this field: a person whose entry is set may be
    # admitted to the operator plane, and the entry says what they may do there.
    operator_role: OperatorRole | None = None
    # The person's user in the operators' identity-provider project, which
    # the grant job created and linked in the commit that wrote the entry:
    # its issuer and its subject, unique together. The operators' sign-in
    # finds an operator by these alone, never by the email, so a customer's
    # account never becomes an operator by sharing an address (ADR 0109).
    # None for an identity never granted, and for the system's own, which
    # never sign in.
    operator_issuer: str | None = None
    operator_subject: str | None = None
    # Where the person is, as an IANA name ("Europe/Istanbul"): the portal
    # sends the browser's own when the person signs in, and a product reads
    # the person's day in it. None until first sent.
    time_zone: str | None = None
