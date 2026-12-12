# WorkOS: the identity provider

People sign in through WorkOS AuthKit: an email code, Google, Microsoft,
Apple, GitHub, or their team's own single sign-on. WorkOS proves who the
person is; the identity, its orgs, and its auth sessions are Acme's own
([ADR 0028](../../adr/0028-sign-in-is-the-identity-providers.md)). This
page says what lives where, what is set by hand once, what a command
checks, and what to do when it breaks.

## The rule

**The key is the application's, never the environment's.** Acme signs in
through one WorkOS application, the "Acme App", and holds one API key made
on that application's own API keys tab. A key from the environment's API
Keys page belongs to the default application: WorkOS refuses it as the
Acme App's (`invalid_client`), and the API refuses to start on it
([ADR 0033](../../adr/0033-the-workos-key-is-the-applications.md)).

## Environments

| Acme environment | WorkOS environment | Client id | Key name | Callback |
|------------------|--------------------|-----------|----------|----------|
| `local` | Staging | `client_STAGING_PLACEHOLDER` | `acme-local` | `http://localhost:55173/auth/callback`, `http://localhost:5173/auth/callback` |
| `staging` | Staging | `client_STAGING_PLACEHOLDER` | `acme-staging` | `https://app.staging.acme.example/auth/callback` |
| `production` | Production | `client_PRODUCTION_PLACEHOLDER` | `acme-production` | `https://app.acme.example/auth/callback` |

The client ids are committed in `deployment/workos/environments.yaml`,
in each Terraform root (`workos_client_id`), and in `.env.example`. They
are not secrets. Local and staging share the Staging environment and its
application, and each takes only its own callback
(`ACME_SIGN_IN_REDIRECT_URIS`) and its own sign-out return
(`ACME_SIGN_OUT_RETURN_URIS`). Each holds a key of its own, so one can be
revoked without the other.

## First-time setup, once per WorkOS environment

1. **Find the Acme App.** In the dashboard, pick the environment, open
   Applications, and open "Acme App" (not the one marked Default). Its
   client id must match `environments.yaml`.
2. **Make the key.** On the Acme App's API keys tab, create `acme-<env>`
   with no expiry, and keep it in a password manager. Never take one from
   Developer, API Keys.
3. **Run the bootstrap.** It proves the key, adds the missing redirect
   URIs, checks the webhook endpoint, and prints what the dashboard alone
   sets:

   ```bash
   unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
   read -rs WORKOS_API_KEY && export WORKOS_API_KEY    # a Staging Acme App key
   uv run acme-ops workos-bootstrap --environment staging --apply
   unset WORKOS_API_KEY
   ```

   Production reads `WORKOS_PRODUCTION_API_KEY` with
   `--environment production`.
4. **Set the Redirects tab by hand**, as the bootstrap prints: the default
   redirect URI (the deployed callback), the app homepage URL
   (`<portal>`), the initiate login URI (`<portal>/login`), and the
   sign-out URIs (`<portal>/signed-out`, plus the two local ports in
   Staging), with the deployed one as the default
   ([ADR 0036](../../adr/0036-sign-out-ends-the-providers-session.md)).
   Leave the sign-up, invitation, and password reset URLs unset.
5. **Set the Sessions tab by hand**: maximum session length 30 days,
   inactivity timeout 14 days, the same bounds as Acme's own auth session
   ([ADR 0063](../../adr/0063-auth-sessions-last-weeks.md)).
6. **Set the sign-in methods by hand**, the same in every environment:
   email code, Google, Microsoft, Apple, and GitHub on, single sign-on
   per org, and Password off. Nothing in Acme takes a password, so a
   Password method left on is a door nobody guards. Production needs
   OAuth credentials of its own at Google, Microsoft, Apple, and GitHub.
7. **Set the Branding page's display name by hand**: Acme. AuthKit's
   pages and its emails name the application by it, and with none set
   they name the WorkOS team, such as "Personal".
8. **Add the webhook endpoint** (below). Until it exists and is
   enabled, the bootstrap names it as a dashboard step and fails.

Run the bootstrap again: it ends `nothing to change`.

## The webhook

WorkOS delivers its events to `https://<api host>/webhooks/identity`.
The API checks the `WorkOS-Signature` header (an HMAC over the timestamp
and the body, inside a three-minute window) before anything is queued. A
checked delivery goes onto the `webhooks` queue, and the maintenance
worker records each one whose organization names one of Acme's orgs as the
audit event `identity.event.received` in that org's stream, once per
delivery. A delivery that names no org is dropped.

1. In the WorkOS environment, open Webhooks and create an endpoint at
   `https://api.staging.acme.example/webhooks/identity` (production:
   `https://api.acme.example/webhooks/identity`).
2. Subscribe it to the organization events. Those carry the Acme org's
   id as the organization's `external_id`.
3. Copy the endpoint's signing secret, and write it into the environment
   (below). The API reads it as `ACME_WORKOS_WEBHOOK_SECRET`.

Until the secret is set, every delivery is refused with `503`, and
WorkOS retries it. A delivery whose signature does not check out is
refused with `400 webhook_signature_invalid`.

## The operators' environment

Operators sign in apart, through "Acme Operators", an application in a
WorkOS environment of its own whose users are operators alone
([ADR 0109](../../adr/0109-operators-sign-in-through-their-own-identity-project.md)).
No setting of the customers' environment reaches operator access.

| Acme environment | WorkOS environment | Client id |
|------------------|--------------------|-----------|
| `local`, `staging` | operators-staging | `client_OPERATORS_STAGING_PLACEHOLDER` |
| `production` | operators-production | `client_OPERATORS_PRODUCTION_PLACEHOLDER` |

The client id is `workos_operators_client_id` in each Terraform root and
`ACME_WORKOS_OPERATORS_CLIENT_ID` locally. Operators sign in by the
device sign-in alone, so the application holds no redirect.

1. **Make the environment and the application**, then a key on the
   application's API keys tab. The grant job alone holds it: it creates
   each operator's user there.
2. **Set its Authentication page by hand**, which no API reads or
   writes: multi-factor authentication required; the email code the one
   method, with passwords, single sign-on, and every OAuth provider off,
   since a sign-in through single sign-on skips the environment's
   multi-factor requirement; and sign-up off.
3. **Set its Sessions tab by hand**: maximum session length 1 hour, the
   life of an operator token, and inactivity timeout 1 hour. A device
   sign-in inside a live session there skips the second factor, so no
   session outlives a token.
4. **Set its Branding page's display name by hand**: Acme, as in the
   customers' environment, so an operator's sign-in email names the
   product.
5. **Add its webhook endpoint** at
   `https://<api host>/webhooks/identity/operators`, subscribed to the
   session and user events. Its signing secret is
   `ACME_WORKOS_OPERATORS_WEBHOOK_SECRET`. A revoked session ends the
   operator token it answered, and a deleted user every token of the
   operator.
6. **Run the bootstrap.** It proves the key, checks the endpoint, and
   prints the three settings and the two session bounds as checks:

   ```bash
   read -rs WORKOS_OPERATORS_API_KEY && export WORKOS_OPERATORS_API_KEY
   uv run acme-ops workos-bootstrap --environment operators-staging
   unset WORKOS_OPERATORS_API_KEY
   ```

   Production reads `WORKOS_OPERATORS_PRODUCTION_API_KEY` with
   `--environment operators-production`.

## The secrets of a deployed environment

The first deploy makes four secrets in the environment's account, each
holding `off`, which the API reads as not set:

| Secret | Setting | Read by |
|--------|---------|---------|
| `acme/<env>/workos_api_key` | `ACME_WORKOS_API_KEY` | the API and the worker |
| `acme/<env>/workos_webhook_secret` | `ACME_WORKOS_WEBHOOK_SECRET` | the API |
| `acme/<env>/workos_operators_api_key` | `ACME_WORKOS_OPERATORS_API_KEY` | the grant task |
| `acme/<env>/workos_operators_webhook_secret` | `ACME_WORKOS_OPERATORS_WEBHOOK_SECRET` | the API |

Write each value under your own sign-in, then roll the services so their
tasks start with it:

```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
aws sso login --profile acme-staging
read -rs VALUE
aws secretsmanager put-secret-value --profile acme-staging --region us-west-2 \
  --secret-id acme/staging/workos_api_key --secret-string "$VALUE"   # or workos_webhook_secret
unset VALUE
# The grant task reads its key at its next run; the services roll.
for service in api maintenance; do
  aws ecs update-service --profile acme-staging --region us-west-2 \
    --cluster acme-staging --service "$service" --force-new-deployment
done
```

Production's everyday profile only reads. Writing there takes
`acme-prod-power`, and only for a change a person authorized.

**Check.** The API's start line in `/acme/<env>/api` names
`WorkOS (https://api.workos.com, client <client id>)`. Then sign in at the
portal with an email code.

## Local development

The laptop signs in through the Staging Acme App with its `acme-local`
key, exported in the shell or set in `.env`:

```bash
read -rs ACME_WORKOS_API_KEY && export ACME_WORKOS_API_KEY
make up
```

A local person signs in as anyone does, with the same methods, and an
admin reaches the operator plane through the operators-staging
environment, with `ACME_WORKOS_OPERATORS_CLIENT_ID` and, for `make seed`'s
grant, `ACME_WORKOS_OPERATORS_API_KEY`. The seeded people are plus-addresses of your own `SEED_EMAIL`,
so each code arrives in your mailbox (`make urls` lists them). Without a
key the stack still runs and nobody signs in: a sign-in through WorkOS
answers `503`. With WorkOS, no route signs anyone in by address. The machines that
drive the local stack take a login from the local mint, `acme-api
mint-local-login`, which refuses any environment but `local` and `test`
([ADR 0104](../../adr/0104-the-local-stack-signs-in-through-the-provider-and-machines-through-a-local-mint.md)).
The tests and CI run the twin (`ACME_IDENTITY_PROVIDER=twin`), which
issues the codes, signs its own webhook deliveries, and needs no secret.
A local stack that runs it too, before its key exists, signs a browser
in through the twin's own page, by the address typed there: set
`ACME_IDENTITY_PROVIDER=twin` in `.env`, for the API on the host and
the one `make up` runs alike
([ADR 0110](../../adr/0110-where-the-twin-is-the-provider-a-browser-signs-in-through-its-own-page.md)).
A key is never committed.

## Rotation

1. Make a new key on the same tab.
2. Write it, and roll the API and the worker.
3. Check the start lines, then revoke the old key.

Both keys work until the last step, so nobody is signed out. The webhook
secret rotates the same way, from the endpoint's page, and rolls the API
alone.

## When it breaks

| What you see | Why | Where to look |
|--------------|-----|---------------|
| The API stops at start: `ACME_WORKOS_API_KEY is not the API key of the WorkOS application` | The key is the environment's, another application's, or the other environment's | Make a key on the Acme App's tab, and write it |
| Every sign-in through WorkOS answers `503` | The key is `off`, revoked, or expired, or WorkOS is down | `/acme/<env>/api`: the start line names the provider |
| AuthKit shows an invalid redirect page | The callback is not on the Redirects tab | Run the bootstrap with `--apply` |
| After a sign-out, WorkOS does not return to `/signed-out` | The page is not among the sign-out URIs | The Redirects tab |
| Signing out answers `422` | The return is not in `ACME_SIGN_OUT_RETURN_URIS` | The environment's Terraform root, or `.env` |
| Deliveries fail with `503` in the WorkOS dashboard | `acme/<env>/workos_webhook_secret` is `off` | Write it, and roll the API |
| Deliveries fail with `400` | The secret is another endpoint's | Copy it again from this endpoint's page |
| No `identity.event.received` in an org's stream | The event names no Acme org, or the worker is down | `/acme/<env>/maintenance`, and the queue's dead-letter twin |
| A deleted account's or org's work parks | The worker's key is `off`, or WorkOS is down | It goes on once WorkOS answers; see [operate.md](../operate.md) for a failed item |
| An invited person lands outside Acme | The invitation came from the WorkOS dashboard | Invite from Acme's settings |
| Every operator's sign-in answers `503` | `workos_operators_client_id` is unset | The environment's Terraform root |
| A grant is refused as unavailable | `acme/<env>/workos_operators_api_key` is `off`, or not that application's | Write the operators' application's key |
| An operator's sign-in answers `403` | No entry links that user: the grant came first in another environment | Grant again here |

## When an environment is torn down

`scripts/cloud_nuke.sh` does not touch WorkOS. The organizations and
users a staging run made stay, harmless: a new staging makes orgs with new
ids. Keep the Acme App, its tabs, and the endpoint for the next staging.
Revoke the key if the environment is not coming back.
