"""The identity provider's twin: in-process, the same answer to the same
call, and for a local environment only (the configured root refuses it anywhere else). It speaks
the interface's shapes and keeps its own users, organizations, codes,
device sign-ins, and invitations in memory.

A test or a local process drives the person's side through the twin's own
methods: `issue_code` stands for a person finishing the hosted sign-in and
coming back with a code, `confirm_device` for a person confirming a device
sign-in, `accept_invitation` for a person following an invitation's link,
and `verify_domain` for an organization's admin proving a domain.

A browser drives it through the twin's own pages, which the API serves at
its own origin where the twin is the provider on a local or test stack
(ADR 0110). The sign-in page answers a sign-in the API started, and only
that one: `finish_sign_in` issues a code bound to the sign-in's challenge
and sends it back with its state. The sign-out page ends the twin's
session the API's sign-out named, and sends the browser back to where
that sign-out said (`sign_out`). Every id
it mints says it is the twin's (`twin_`), so a row that holds one names its
provenance, and carries a mark of the instance that minted it: two twins
over one database, two test runs or a process started again, never hand
two people the same subject.

One class stands for both projects, an instance each (`project`): the
operators' has its own issuer, its own webhook secret, and its own users and
device sign-ins, so a device code or a delivery of one project is unknown
to the other. Its users are named by their address instead of by a mark:
the grant job and the API are two processes, each with a twin of its own,
and the user the grant made must be the one the sign-in finds, as the
provider holds one user per address in a project."""

import base64
import hashlib
import itertools
import json
import secrets
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

from acme.integrations.exceptions import (
    DeviceDenied,
    DeviceExpired,
    DevicePending,
    ProviderConflict,
    ProviderRefused,
    ProviderUnavailable,
)
from acme.integrations.identity import (
    DeviceAuthorization,
    IdentityProviderInterface,
    InvitationState,
    OperatorIdentityProviderInterface,
    PortalIntent,
    ProvidedDelivery,
    ProvidedInvitation,
    ProvidedOrganization,
    ProvidedSignIn,
    ProvidedUser,
)
from acme.integrations.identity.deliveries import sign, verified

TWIN_ISSUER = "twin://identity"
TWIN_OPERATORS_ISSUER = "twin://identity/operators"
TWIN_AUTHORIZE = "/v1/identity-twin/authorize"
"""The twin's sign-in page: a path on the API's own origin, which the
browser resolves against the page that sends it there, as it does every
call the portal makes. Outside `/v1/auth`, where every route takes the
provider's code (ADR 0104)."""
TWIN_LOGOUT = "/v1/identity-twin/logout"
"""The twin's sign-out page, beside its sign-in page."""
TWIN_PORTAL = "https://identity.twin.invalid/portal"
TWIN_DEVICE = "https://identity.twin.invalid/device"
TWIN_WEBHOOK_SECRET = "twin-webhook-secret"
"""The secret the twin signs its deliveries with; never a real endpoint's."""
TWIN_OPERATORS_WEBHOOK_SECRET = "twin-operators-webhook-secret"
"""The operators' project's, which no delivery of the customers' passes."""

TwinProject = Literal["customers", "operators"]


def s256(verifier: str) -> str:
    """The PKCE S256 challenge of a verifier."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


@dataclass(frozen=True)
class StartedSignIn:
    """A sign-in the API started at the twin: where its code goes back to,
    and the challenge the code is bound to."""

    redirect_uri: str
    code_challenge: str
    sign_up: bool


def with_query(url: str, query: Mapping[str, str]) -> str:
    return f"{url}{'&' if '?' in url else '?'}{urlencode(query)}"


class IdentityTwinBrowserInterface(ABC):
    """What a browser does at the twin, through the twin's own pages: finds
    the sign-in the API started, answers it with an address, and ends a
    session a sign-out named. The twin alone has this side; a real
    provider's pages are its own."""

    @abstractmethod
    def started_sign_in(
        self, state: str, *, redirect_uri: str, code_challenge: str
    ) -> StartedSignIn | None: ...

    @abstractmethod
    def finish_sign_in(self, state: str, email: str) -> str: ...

    @abstractmethod
    def sign_out(self, session_id: str) -> str | None: ...


class IdentityProviderTwinImpl(
    IdentityProviderInterface, OperatorIdentityProviderInterface, IdentityTwinBrowserInterface
):
    def __init__(
        self, clock: type[datetime] = datetime, *, project: TwinProject = "customers"
    ) -> None:
        self._counter = itertools.count(1)
        self._mark = secrets.token_hex(4)
        self._clock = clock
        self.project = project
        self._issuer = TWIN_OPERATORS_ISSUER if project == "operators" else TWIN_ISSUER
        self._secret = (
            TWIN_OPERATORS_WEBHOOK_SECRET if project == "operators" else TWIN_WEBHOOK_SECRET
        )
        self.users: dict[str, ProvidedUser] = {}
        self.organizations: dict[str, ProvidedOrganization] = {}
        self.invitations: dict[str, ProvidedInvitation] = {}
        self.sent: list[ProvidedInvitation] = []
        """Every invitation email the twin would have sent, resends included."""
        self._codes: dict[str, ProvidedSignIn] = {}
        self._challenges: dict[str, str] = {}
        self._started: dict[str, StartedSignIn] = {}
        """Each sign-in the API started and the page has not answered, by its
        state."""
        self._sign_outs: dict[str, str | None] = {}
        """Each session a sign-out named and the browser has not ended yet,
        with where the browser goes back to."""
        self.sessions: set[str] = set()
        """The twin's sessions that no sign-out has ended."""
        self._devices: dict[str, ProvidedSignIn | Literal["pending", "denied", "expired"]] = {}
        self.deleted: list[str] = []
        """Every user the twin deleted, in order."""
        self.deleted_organizations: list[str] = []
        """Every organization the twin deleted, in order."""
        self.unavailable_for = 0
        """How many of the next deletions, or users the grant creates, answer
        as a provider that is down, for a test of the retry."""

    def _id(self, kind: str) -> str:
        return f"twin_{kind}_{self._mark}_{next(self._counter):06d}"

    def _now(self) -> datetime:
        return self._clock.now(UTC)

    def _user_id(self, email: str) -> str:
        if self.project == "operators":
            digest = hashlib.sha256(email.lower().encode()).hexdigest()[:20]
            return f"twin_operator_{digest}"
        return self._id("user")

    def _session(self) -> str:
        session_id = self._id("session")
        self.sessions.add(session_id)
        return session_id

    # The person's side, driven by a test or a local process.

    def user(
        self,
        email: str,
        *,
        first_name: str | None = None,
        last_name: str | None = None,
        email_verified: bool = True,
    ) -> ProvidedUser:
        """The twin's user for the address, made the first time it is named."""
        for existing in self.users.values():
            if existing.email == email:
                return existing
        made = ProvidedUser(
            id=self._user_id(email),
            email=email,
            email_verified=email_verified,
            first_name=first_name,
            last_name=last_name,
        )
        self.users[made.id] = made
        return made

    def issue_code(
        self,
        email: str,
        *,
        first_name: str | None = None,
        last_name: str | None = None,
        email_verified: bool = True,
        organization_id: str | None = None,
        via_sso: bool = False,
        code_challenge: str | None = None,
    ) -> str:
        """A person finished the hosted sign-in: the code the browser brings
        back, and the twin's session in that browser, which the sign-in names.
        With `code_challenge`, the exchange must present its verifier."""
        person = self.user(
            email, first_name=first_name, last_name=last_name, email_verified=email_verified
        )
        code = self._id("code")
        self._codes[code] = ProvidedSignIn(
            user=person,
            organization_id=organization_id,
            via_sso=via_sso,
            session_id=self._session(),
        )
        if code_challenge is not None:
            self._challenges[code] = code_challenge
        return code

    def started_sign_in(
        self, state: str, *, redirect_uri: str, code_challenge: str
    ) -> StartedSignIn | None:
        """The sign-in the API started with this state, when the page's
        address names the redirect and the challenge it was started with;
        else None, and the page answers nothing for it."""
        started = self._started.get(state)
        if started is None or (started.redirect_uri, started.code_challenge) != (
            redirect_uri,
            code_challenge,
        ):
            return None
        return started

    def finish_sign_in(self, state: str, email: str) -> str:
        """A person gave an address on the twin's sign-in page: where the
        browser goes back to, with a code bound to the sign-in's challenge
        and with its state. The sign-in is spent, so it answers once."""
        started = self._started.pop(state, None)
        if started is None:
            raise ProviderRefused("no sign-in waits under that state")
        code = self.issue_code(email, code_challenge=started.code_challenge)
        return with_query(started.redirect_uri, {"code": code, "state": state})

    def sign_out(self, session_id: str) -> str | None:
        """The browser reached the twin's sign-out page: the session ends,
        and the answer is where the API's sign-out said the browser goes
        back to, or None when it named nowhere."""
        if session_id not in self._sign_outs:
            raise ProviderRefused("no sign-out names that session")
        self.sessions.discard(session_id)
        return self._sign_outs.pop(session_id)

    def confirm_device(self, user_code: str, email: str, *, deny: bool = False) -> str | None:
        """A person confirmed (or declined) the device sign-in shown as
        `user_code`: the twin's session the sign-in started, which a
        `session.revoked` event names, or None when they declined."""
        for device_code in self._devices:
            if device_code.endswith(user_code):
                if deny:
                    self._devices[device_code] = "denied"
                    return None
                session_id = self._session()
                self._devices[device_code] = ProvidedSignIn(
                    user=self.user(email), session_id=session_id
                )
                return session_id
        raise KeyError(user_code)

    def expire_device(self, user_code: str) -> None:
        for device_code in self._devices:
            if device_code.endswith(user_code):
                self._devices[device_code] = "expired"
                return
        raise KeyError(user_code)

    def accept_invitation(self, invitation_id: str, email: str | None = None) -> str:
        """A person followed the invitation's link and signed in: the invitation
        is accepted by them and the code the browser brings back names its
        organization."""
        invitation = self.invitations[invitation_id]
        person = self.user(email or invitation.email)
        self.invitations[invitation_id] = invitation.model_copy(
            update={"state": InvitationState.ACCEPTED, "accepted_user_id": person.id}
        )
        code = self._id("code")
        self._codes[code] = ProvidedSignIn(
            user=person, organization_id=invitation.organization_id, session_id=self._session()
        )
        return code

    def verify_domain(self, organization_id: str, domain: str) -> None:
        org = self.organizations[organization_id]
        self.organizations[organization_id] = org.model_copy(
            update={"verified_domains": (*org.verified_domains, domain.lower())}
        )

    # The interface.

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def configured(self) -> bool:
        return True

    def authorization_url(
        self,
        *,
        redirect_uri: str,
        state: str,
        code_challenge: str,
        invitation_token: str | None = None,
        screen_hint: Literal["sign-in", "sign-up"] | None = None,
    ) -> str:
        query: dict[str, str] = {
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if invitation_token is not None:
            query["invitation_token"] = invitation_token
        if screen_hint is not None:
            query["screen_hint"] = screen_hint
        # The redirect is one the API already checked against this
        # environment's callbacks, so the page sends a code nowhere else.
        self._started[state] = StartedSignIn(
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            sign_up=screen_hint == "sign-up",
        )
        return f"{TWIN_AUTHORIZE}?{urlencode(query)}"

    def logout_url(self, *, session_id: str, return_to: str | None) -> str:
        query = {"session_id": session_id}
        if return_to is not None:
            query["return_to"] = return_to
        # The return is one the API already checked, and the page sends the
        # browser there whatever its address says.
        self._sign_outs[session_id] = return_to
        return f"{TWIN_LOGOUT}?{urlencode(query)}"

    async def authenticate_code(
        self,
        code: str,
        *,
        code_verifier: str | None,
        invitation_token: str | None = None,
        deadline: datetime | None = None,
    ) -> ProvidedSignIn:
        signed_in = self._codes.pop(code, None)
        if signed_in is None:
            raise ProviderRefused("the code is spent, expired, or was never issued")
        challenge = self._challenges.pop(code, None)
        if challenge is not None and (code_verifier is None or s256(code_verifier) != challenge):
            raise ProviderRefused("the verifier does not match the sign-in's challenge")
        return signed_in

    async def start_device(self, *, deadline: datetime | None = None) -> DeviceAuthorization:
        user_code = f"{next(self._counter):04d}-TWIN"
        device_code = f"{self._id('device')}:{user_code}"
        self._devices[device_code] = "pending"
        return DeviceAuthorization(
            device_code=device_code,
            user_code=user_code,
            verification_uri=TWIN_DEVICE,
            verification_uri_complete=f"{TWIN_DEVICE}?user_code={user_code}",
            expires_in=300,
            interval=5,
        )

    async def authenticate_device(
        self, device_code: str, *, deadline: datetime | None = None
    ) -> ProvidedSignIn:
        state = self._devices.get(device_code)
        if state is None:
            raise ProviderRefused("unknown device code")
        if state == "pending":
            raise DevicePending("the person has not confirmed the sign-in yet")
        if state == "denied":
            raise DeviceDenied("the person declined the sign-in")
        if state == "expired":
            raise DeviceExpired("the device code expired")
        del self._devices[device_code]
        return state

    async def ensure_user(self, *, email: str, external_id: str) -> ProvidedUser:
        if self.unavailable_for > 0:
            self.unavailable_for -= 1
            raise ProviderUnavailable("creating the user: the twin is down")
        return self.user(email)

    async def ensure_organization(
        self, *, external_id: str, name: str, deadline: datetime | None = None
    ) -> ProvidedOrganization:
        for org in self.organizations.values():
            if org.external_id == external_id:
                return org
        made = ProvidedOrganization(id=self._id("org"), name=name, external_id=external_id)
        self.organizations[made.id] = made
        return made

    async def rename_organization(
        self, organization_id: str, name: str, *, deadline: datetime | None = None
    ) -> ProvidedOrganization:
        if self.unavailable_for > 0:
            self.unavailable_for -= 1
            raise ProviderUnavailable("renaming the organization: the twin is down")
        org = self.organizations.get(organization_id)
        if org is None:
            raise ProviderRefused(f"no organization {organization_id}")
        renamed = org.model_copy(update={"name": name})
        self.organizations[organization_id] = renamed
        return renamed

    async def get_organization(
        self, organization_id: str, *, deadline: datetime | None = None
    ) -> ProvidedOrganization:
        org = self.organizations.get(organization_id)
        if org is None:
            raise ProviderRefused(f"no organization {organization_id}")
        return org

    async def send_invitation(
        self,
        *,
        email: str,
        organization_id: str,
        expires_in_days: int,
        deadline: datetime | None = None,
    ) -> ProvidedInvitation:
        if organization_id not in self.organizations:
            raise ProviderRefused(f"no organization {organization_id}")
        if await self.find_pending_invitation(email=email, organization_id=organization_id):
            raise ProviderConflict("an invitation for this address is pending")
        invitation = ProvidedInvitation(
            id=self._id("invitation"),
            email=email,
            state=InvitationState.PENDING,
            expires_at=self._now() + timedelta(days=expires_in_days),
            organization_id=organization_id,
        )
        self.invitations[invitation.id] = invitation
        self.sent.append(invitation)
        return invitation

    async def find_pending_invitation(
        self, *, email: str, organization_id: str, deadline: datetime | None = None
    ) -> ProvidedInvitation | None:
        for invitation in self.invitations.values():
            if (
                invitation.email == email
                and invitation.organization_id == organization_id
                and invitation.state is InvitationState.PENDING
            ):
                return invitation
        return None

    async def resend_invitation(
        self, invitation_id: str, *, deadline: datetime | None = None
    ) -> ProvidedInvitation:
        invitation = self.invitations.get(invitation_id)
        if invitation is None or invitation.state is InvitationState.ACCEPTED:
            raise ProviderRefused("the invitation cannot be sent again")
        resent = invitation.model_copy(
            update={
                "state": InvitationState.PENDING,
                "expires_at": self._now() + timedelta(days=7),
            }
        )
        self.invitations[invitation_id] = resent
        self.sent.append(resent)
        return resent

    async def revoke_invitation(
        self, invitation_id: str, *, deadline: datetime | None = None
    ) -> ProvidedInvitation:
        invitation = self.invitations.get(invitation_id)
        if invitation is None or invitation.state is not InvitationState.PENDING:
            raise ProviderRefused("only a pending invitation is revoked")
        revoked = invitation.model_copy(update={"state": InvitationState.REVOKED})
        self.invitations[invitation_id] = revoked
        return revoked

    async def accepted_invitation(
        self,
        *,
        organization_id: str,
        user_id: str,
        email: str,
        deadline: datetime | None = None,
    ) -> ProvidedInvitation | None:
        # The record of who accepted decides, whatever address it was sent to.
        for invitation in self.invitations.values():
            if (
                invitation.organization_id == organization_id
                and invitation.accepted_user_id == user_id
                and invitation.state is InvitationState.ACCEPTED
            ):
                return invitation
        return None

    async def portal_link(
        self,
        *,
        organization_id: str,
        intent: PortalIntent,
        return_url: str,
        deadline: datetime | None = None,
    ) -> str:
        if organization_id not in self.organizations:
            raise ProviderRefused(f"no organization {organization_id}")
        query = urlencode(
            {"organization": organization_id, "intent": intent, "return_url": return_url}
        )
        return f"{TWIN_PORTAL}?{query}"

    async def delete_user(self, user_id: str) -> None:
        if self.unavailable_for > 0:
            self.unavailable_for -= 1
            raise ProviderUnavailable("deleting the user: the twin is down")
        if self.users.pop(user_id, None) is not None:
            self.deleted.append(user_id)

    async def delete_organization(self, organization_id: str) -> None:
        if self.unavailable_for > 0:
            self.unavailable_for -= 1
            raise ProviderUnavailable("deleting the organization: the twin is down")
        if self.organizations.pop(organization_id, None) is not None:
            self.deleted_organizations.append(organization_id)
            for invitation_id, invitation in list(self.invitations.items()):
                if invitation.organization_id == organization_id:
                    del self.invitations[invitation_id]

    def signed_event(
        self, event_type: str, data: Mapping[str, object], event_id: str | None = None
    ) -> tuple[bytes, str]:
        """An event as the provider would deliver it: the body, and the
        signature header over it. The same `event_id` is the same delivery."""
        event = {
            "id": event_id or f"event_{next(self._counter)}",
            "event": event_type,
            "data": dict(data),
            "created_at": self._clock.now(UTC).isoformat(),
        }
        payload = json.dumps(event).encode()
        return payload, sign(payload, self._secret)

    def verify_delivery(self, payload: bytes, signature: str | None) -> ProvidedDelivery:
        return verified(payload, signature, self._secret, self._issuer)

    def describe(self) -> str:
        return f"identity provider, the {self.project}' project: the twin (in-process, local only)"

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None
