# Becoming an operator

The operator plane reads every tenant, and writes them for a `write`
entry. Getting onto it takes three steps, in order: an identity, a grant,
and a token. A person does all three. An agent does none, and works from
the token the last step writes
([ADR 0018](../adr/0018-the-operator-allowlist-carries-a-role.md)).

Operators sign in apart from customers, through an identity-provider
project of their own: Acme Operators, in a WorkOS environment whose users
are operators alone. It asks an email code and a second factor at every
sign-in, and enrolls the factor at the first. The app asks no factor of
its own ([ADR 0109](../adr/0109-operators-sign-in-through-their-own-identity-project.md)).

Staging is below. Production is `https://api.acme.example`, and its
grant runs on `release` behind the deploy's reviewer.

```bash
API=https://api.staging.acme.example
```

## An identity

Open the environment's portal and sign in through the identity provider
with the address you will operate with. A first sign-in is the sign-up:
it makes your identity and your personal org.

## The grant

```bash
gh workflow run grant-operator.yml --ref main -f environment=staging \
  -f email=<your email> -f permission=read          # or write
```

`read` is enough to investigate. `write` changes a tenant's rows, and a
person uses it for one named step, such as `acme-ops work requeue`. The
grant also creates your user in the operators' environment and links it
to your identity. A sign-in finds you by that link alone, never by your
address.

## The token

```bash
uv run acme-ops token --env staging --identity operator
```

It prints a code and an address. Open the address, confirm the code, and
sign in there with the email code, then the second factor; the first
time, the page enrolls it. The command writes `ACME_OPERATOR_TOKEN` into
`~/.config/acme/ops/staging.env` (mode 600), and prints the token's id.
The token is all the sign-in leaves. It lasts an hour, and carries `read`
whatever the entry grants; run the command again when it runs out. Every
ops skill reads that file.

## On the local stack

The grant is the command the grant job runs, and the sign-in is the
same calls the command line makes, against the API on its local port.
A person's grant needs `ACME_WORKOS_OPERATORS_CLIENT_ID` and
`ACME_WORKOS_OPERATORS_API_KEY` in `.env`, the operators-staging
environment's ([the WorkOS runbook](providers/workos.md)); without the
client id it writes the entry unlinked, and nobody signs in on it.

```bash
API=http://127.0.0.1:8000
uv run acme-api grant-operator --email <your email> --permission read
json() { python3 -c "import json,sys; print(json.load(sys.stdin).get('$1', ''))"; }
d=$(curl -s -X POST "$API/v1/auth/operator/device")
printf 'open %s\n' "$(echo "$d" | json verification_uri_complete)"
body="{\"device_code\":\"$(echo "$d" | json device_code)\",\"permission\":\"read\"}"
TOKEN=
while [ -z "$TOKEN" ]; do   # pending until you confirm it
  sleep 5
  TOKEN=$(curl -s "$API/v1/auth/operator/device/token" \
    -H 'Content-Type: application/json' -d "$body" | json token)
done
curl -s -o /dev/null -w '%{http_code}\n' "$API/v1/admin/orgs" -H "Authorization: Bearer $TOKEN"
```

Expect `200`. A customer's session, or a device code of the customers'
sign-in, at the same calls is refused with `401`. The tests run these
calls through the twin, which confirms the sign-in itself. The local
operators that `make seed` makes never sign in: `acme-ops token --env
local` writes their token, minted by the grant command.

## Ending tokens

One token, now ([ADR 0068](../adr/0068-an-operator-credential-ends-by-itself.md)):

```bash
uv run acme-ops token --env staging --list
uv run acme-ops token --env staging --revoke <id>
```

Both run under the file's token. You end your own tokens only; another
operator's answer `404`. The sign-out ends the token it is given, which
is how a machine identity's token ends early:

```bash
curl -s -X POST "$API/v1/auth/logout" -H "Authorization: Bearer <the token to end>"
```

All of an operator's credentials, at once:

```bash
gh workflow run grant-operator.yml --ref main -f environment=staging \
  -f email=<email> -f permission=none -f disable=true
```

The entry goes, and every operator token the identity holds ends in the
same commit. A later grant revives none of them. The identity keeps its
tenant account. At the provider, revoking a session in the operators'
environment ends the token that sign-in answered, and deleting the user
ends every token of the operator.

## After the release that moved operators to their own project

An entry written before it links no user in the operators' project, so
its operator cannot sign in. Grant each operator again, once, as The
grant says: the grant makes the user and links it.

## When it fails

- **`401` on every plane call.** The token ran out or was revoked. Write
  a fresh one, as The token says.
- **`401 sign_in_refused` at the sign-in.** The code expired, the sign-in
  was declined, or it was confirmed at another project's page: run the
  command again.
- **`403 not_authorized` at the sign-in.** No entry here: the grant comes
  first, and a recreated environment needs it again.
- **A lost second factor.** Its reset is the provider's, by whoever
  administers the operators' environment; the app holds no factor to
  reset.
- **`403` on a write.** The entry is `read`. A `write` step is a grant
  of its own.
