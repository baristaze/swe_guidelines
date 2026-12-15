"""The sign-in duty of the tenancy manager: a person proves who they are, a
sign-in becomes a session in one org, and a credential ends."""

from abc import ABC, abstractmethod
from uuid import UUID

from acme.integrations.identity import DeviceAuthorization
from acme.om.context import IdentityContext, OperatorRole, RequestContext, transition
from acme.om.tenancy.types.issued import (
    IssuedAuthSession,
    IssuedLogin,
    IssuedOperatorToken,
    OrgMembership,
    SignedOut,
    SignInStart,
)
from acme.om.tenancy.types.page import OrgMembershipPage, ReceivedInvitationPage


class TenancySignInManagerInterface(ABC):
    """A delegate of `TenancyManagerInterface`, reached as `tenancy.sign_in`.
    Every operation is system-internal and runs before a tenant is chosen:
    it takes the request stage, or the identity stage the manager's
    `authenticate_login` produces. None constructs a stage."""

    @abstractmethod
    @transition
    async def sign_in_url(
        self,
        rctx: RequestContext,
        redirect_uri: str,
        state: str,
        *,
        invitation_token: str | None = None,
        sign_up: bool = False,
    ) -> SignInStart:
        """System-internal: where a browser goes to sign in at the identity
        provider, and the PKCE verifier the caller keeps and hands back with
        the code. It comes back to `redirect_uri` with a code and `state` as
        it was handed; the state is the caller's, which binds the round trip
        to the tab that started it. A redirect this environment does not name as
        its own is refused (ValidationFailed): a deployed environment never
        sends a code anywhere else. Unavailable when no provider is
        configured."""
        ...

    @abstractmethod
    @transition
    async def sign_in_with_code(
        self,
        rctx: RequestContext,
        code: str,
        invitation_token: str | None = None,
        *,
        code_verifier: str | None = None,
    ) -> IssuedLogin:
        """System-internal: the identity provider's sign-in, finished. The code
        the browser brought back is exchanged with the provider, server-side,
        with the verifier the sign-in started with, for the person it vouches
        for: an issuer, a subject, and a verified
        email. The identity is found by the issuer and the subject; else by
        the email, and linked to the subject from then on (a person the
        seeding or the operator plane made); else made, with their personal
        org, in one commit: a first sign-in is a sign-up.
        A sign-in that accepted an invitation lands the membership it names,
        and one through an org's single sign-on lands a membership when the
        person's address is in a domain the org verified (`sso_joins`). The
        answer is a login and the places, as every sign-in's.

        SignInRefused for a code the provider will not exchange;
        EmailNotVerified when the provider has not verified the address;
        Unavailable when the provider cannot be reached or is not
        configured."""
        ...

    @abstractmethod
    @transition
    async def start_device_sign_in(self, rctx: RequestContext) -> DeviceAuthorization:
        """System-internal: a sign-in for a device with no browser of its own,
        the command line. The person confirms the code the answer names at the
        provider's address, in any browser; the device keeps the device code
        and finishes with it."""
        ...

    @abstractmethod
    @transition
    async def finish_device_sign_in(self, rctx: RequestContext, device_code: str) -> IssuedLogin:
        """System-internal: asks whether the person confirmed the device
        sign-in. When they did, it is finished as `sign_in_with_code` finishes
        a browser's, and keeps no provider session, since a terminal has no
        browser to send to the logout. SignInPending (or SignInSlowDown) while
        they have not; SignInRefused when they declined or the code expired."""
        ...

    @abstractmethod
    @transition
    async def start_operator_sign_in(self, rctx: RequestContext) -> DeviceAuthorization:
        """System-internal: the operators' sign-in, the one way a person's
        operator token is minted. A device sign-in at the operators'
        identity-provider project, which holds operators alone and asks its
        second factor at every sign-in (ADR 0109); the person confirms the
        code at its address, and the caller polls with the device code.
        Unavailable when this process has no operators' project."""
        ...

    @abstractmethod
    @transition
    async def finish_operator_sign_in(
        self, rctx: RequestContext, device_code: str, operator_role: OperatorRole
    ) -> IssuedOperatorToken:
        """System-internal: the poll of the operators' sign-in. When the
        person confirmed it, the answer is their operator token, with no step
        of the app's own between: one permission, `operator_role`, never
        wider than the allowlist entry (NotAuthorized otherwise), expiring
        within the hour, stored as its digest, and recording the operators'
        project's session that minted it, so that session's revocation ends
        it. The operator is the identity linked to the user the operators'
        project answered, by its issuer and subject alone, never by an email
        (NotAnOperator when none is, or its entry is gone). A device code of
        the customers' project is unknown there, and refused (SignInRefused).
        SignInPending (or SignInSlowDown) while the person has not confirmed;
        SignInRefused when they declined or the code expired."""
        ...

    @abstractmethod
    @transition
    async def mint_local_login(
        self, rctx: RequestContext, email: str, display_name: str = ""
    ) -> IssuedLogin:
        """System-internal, local and test only: the local mint, a login
        for an address on the local database, with no provider. It is
        behind `acme-api mint-local-login` alone, never a route or a
        page, for the machines with no browser or mailbox that need a
        seeded person: the traffic generator and its stress runs, the
        browser checks, and the demo recorders. The identity is found by
        the email or made with its personal org, as a first sign-in makes
        one. NotFound unless the process was built with `local_login_mint`
        on, which a deployed environment refuses at boot."""
        ...

    @abstractmethod
    @transition
    async def exchange_login(self, ictx: IdentityContext, org_id: UUID) -> IssuedAuthSession:
        """System-internal: exchanges the verified identity for a tenant-scoped
        session token; NotAuthorized when the identity is not a member of
        `org_id`, and the credential presented still stands. A sign-in is
        exchanged once: it ends in the same write that lands the session, so
        one sign-in makes one session. A second exchange of it, a retry after
        a lost answer among them, is refused with CredentialExpired, and the
        person signs in again; of two exchanges at once, one lands. An
        identity proven by a session is a switch: that session
        ends in the same write that lands the new one, announced as any
        revocation is, so its socket closes and a tab never holds two live
        sessions. A session another write already ended is refused with
        CredentialExpired and nothing lands. An operator token never enters a
        tenant (InvalidCredential)."""
        ...

    @abstractmethod
    @transition
    async def get_identity_memberships(
        self, ictx: IdentityContext, after: UUID | None, limit: int
    ) -> OrgMembershipPage:
        """System-internal: no tenant is chosen, so the list is the identity's.
        The places the verified identity holds, each its org, its user, and its
        role, the same choice a sign-in answers with; by user id, a page at a
        time as `TenancyMembersManagerInterface.get_users` pages. Deleted orgs
        and ended memberships are not listed. An operator token lists nothing (InvalidCredential)."""
        ...

    @abstractmethod
    @transition
    async def get_identity_invitations(
        self, ictx: IdentityContext, after: UUID | None, limit: int
    ) -> ReceivedInvitationPage:
        """System-internal: no tenant is chosen, so the list is the identity's.
        The open invitations sent to the address the sign-in behind the
        calling credential proved, in any org: each its org's name, its
        role, and who invited the person, newest first, a page at a time as
        `TenancyMembersManagerInterface.get_invitations` pages. Only the open
        ones: pending, not expired, of a living org. The address is the one
        the provider verified at that sign-in, read off the credential and
        never taken from the caller or from the identity, so an invitation
        sent to another address is never listed, the address the identity
        was made with included once the person no longer holds it. A
        credential that proved no address (the local mint's) lists nothing.
        An operator token lists nothing (InvalidCredential)."""
        ...

    @abstractmethod
    @transition
    async def accept_invitation(self, ictx: IdentityContext, invitation_id: UUID) -> OrgMembership:
        """System-internal: no tenant is chosen, and the invitation names one.
        The person accepts an invitation sent to the address their sign-in
        proved, signed in, with no link. The membership lands as a sign-in
        through the link lands it, through the same create and the org's
        gate: with the invitation's role, recorded as the inviter's, and the
        invitation accepted in the same commit. A person who is a member
        already keeps their place and the invitation closes. The provider's
        link is revoked after. The answer is the place, which
        `exchange_login` enters.

        Accepting it again answers the place it made and writes nothing.
        NotFound for an invitation sent to another address, for any
        invitation when the calling credential proved no address, and for
        one of a deleted org; InvitationClosed for one revoked, expired, or
        accepted into a place that ended, and for one closed while the
        accept ran, which lands nothing; MembershipLimitReached for a
        person at their own bound of orgs, and the invitation stays pending.
        An operator token accepts nothing (InvalidCredential)."""
        ...

    @abstractmethod
    @transition
    async def logout(self, ictx: IdentityContext, return_to: str | None = None) -> SignedOut:
        """System-internal: ending its own sign-in is an operation of the
        identity stage. Ends the credential the stage came from, whichever
        it is: a session, announced so the socket it opened closes; a
        sign-in; an operator token, which is the operator's sign-out. It answers where the browser goes to end the
        identity provider's session behind it, when the sign-in left one
        there. `return_to` is where the provider sends the browser after: one
        of `sign_out_return_uris`, else refused; None leaves it to the
        provider's default. An api key has no sign-out: it is never an
        identity stage, and its holder revokes it."""
        ...
