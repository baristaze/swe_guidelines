-- An identity's link to its user in the operators' identity-provider
-- project: the issuer and the subject the operators' sign-in finds an
-- operator by, never the email (ADR 0109). The grant job writes it with the
-- allowlist entry; an existing row names none until it is granted again.

ALTER TABLE core.identities
    ADD COLUMN operator_issuer text NULL,
    ADD COLUMN operator_subject text NULL;
CREATE UNIQUE INDEX uq_identities_operator_issuer_subject
    ON core.identities (operator_issuer, operator_subject)
    WHERE operator_subject IS NOT NULL;

-- The in-app second factor is gone. Its secrets are cleared in this
-- release, since a secret is never kept for the release its column waits
-- in; the columns, the sign-in's mark, and the table drop a release later
-- (ADR 0038).

UPDATE core.identities
SET totp_secret = NULL, totp_confirmed_at = NULL, totp_last_step = NULL
WHERE totp_secret IS NOT NULL OR totp_confirmed_at IS NOT NULL OR totp_last_step IS NOT NULL;

DELETE FROM core.sign_in_delays;
