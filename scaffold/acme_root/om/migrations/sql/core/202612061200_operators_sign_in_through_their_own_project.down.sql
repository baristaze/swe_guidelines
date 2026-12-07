-- Takes the operators' link back out of the identities. The cleared TOTP
-- secrets and the emptied sign-in delays stay gone: an operator of the
-- release before enrols a second factor again.

DROP INDEX core.uq_identities_operator_issuer_subject;
ALTER TABLE core.identities
    DROP COLUMN operator_subject,
    DROP COLUMN operator_issuer;
