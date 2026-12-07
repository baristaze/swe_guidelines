import json

from acme.infra.queues import Queues, QueuesInterface
from acme.integrations.identity import IdentityProjectInterface, IdentityProviderInterface
from acme.om.context import RequestContext
from acme.services.api.services.webhooks import SignedDelivery, WebhooksServiceInterface
from acme.services.api.types.common import DeliveryReceivedView


class WebhooksServiceImpl(WebhooksServiceInterface):
    """The edge of an outside producer: the check, then the queue. What the
    delivery means is the worker's to apply: under the org it names, or, for
    the operators' project, under the system scope."""

    def __init__(
        self,
        identity: IdentityProviderInterface,
        operator_identity: IdentityProjectInterface,
        queues: QueuesInterface,
    ) -> None:
        self._identity = identity
        self._operators = operator_identity
        self._queues = queues

    async def receive_identity(
        self, rctx: RequestContext, delivery: SignedDelivery
    ) -> DeliveryReceivedView:
        return await self._queue(rctx, self._identity, "identity", delivery)

    async def receive_operator_identity(
        self, rctx: RequestContext, delivery: SignedDelivery
    ) -> DeliveryReceivedView:
        return await self._queue(rctx, self._operators, "operator_identity", delivery)

    async def _queue(
        self,
        rctx: RequestContext,
        project: IdentityProjectInterface,
        provider: str,
        delivery: SignedDelivery,
    ) -> DeliveryReceivedView:
        verified = project.verify_delivery(delivery.payload, delivery.signature)
        body = {
            "idempotency_key": str(verified.key),
            "provider": provider,
            "delivery": verified.model_dump(mode="json"),
        }
        await self._queues.send(
            Queues.WEBHOOKS, json.dumps(body).encode("utf-8"), deadline=rctx.deadline
        )
        return DeliveryReceivedView(received=True)
