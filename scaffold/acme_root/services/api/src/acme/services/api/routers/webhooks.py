"""Inbound calls from providers, outside /v1: the version of their shape is
the provider's. A route takes no credential and no rate limit; it is
authenticated by the provider's signature over the body and its timestamp,
checked before anything is queued, and a worker does what the call means.

The identity provider delivers its events to `/webhooks/identity`, and its
operators' project, under a signing secret of its own, to
`/webhooks/identity/operators` (ADR 0109). A route's tag names the namespace
whose provider delivers to it, so its operation is in that namespace's
document."""

from fastapi import APIRouter

from acme.services.api.gateway.auth import Rctx
from acme.services.api.gateway.resolve import WebhooksService
from acme.services.api.gateway.webhooks import IdentityDelivery
from acme.services.api.types.common import DeliveryReceivedView

router = APIRouter(prefix="/webhooks")


@router.post("/identity", response_model=DeliveryReceivedView, tags=["tenancy"])
async def identity_delivery(
    rctx: Rctx, webhooks: WebhooksService, delivery: IdentityDelivery
) -> DeliveryReceivedView:
    return await webhooks.receive_identity(rctx, delivery)


@router.post("/identity/operators", response_model=DeliveryReceivedView, tags=["tenancy"])
async def operator_identity_delivery(
    rctx: Rctx, webhooks: WebhooksService, delivery: IdentityDelivery
) -> DeliveryReceivedView:
    """The operators' project's events, checked with its own secret, so a
    delivery the customers' project signed is refused here. A revoked
    session ends the operator token it minted; a deleted user every token
    of the identity linked to it."""
    return await webhooks.receive_operator_identity(rctx, delivery)
