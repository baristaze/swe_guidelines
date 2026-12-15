-- The open invitations of one address, across tenants: a signed-in person
-- reads the ones sent to the address their sign-in proved, before they hold
-- a place in any of those orgs. The tenant leads the other index on the
-- address, so this read has one of its own.

CREATE INDEX ix_invitations_email ON core.invitations (email);

-- The address a sign-in proved, kept on the credential it issues and on
-- every session exchanged from it: the provider verified it at that sign-in,
-- which the identity's own address does not say once the person changes
-- theirs at the provider. NULL on a credential issued before this column,
-- which reads and accepts no invitation until the next sign-in.

ALTER TABLE core.auth_sessions ADD COLUMN proven_email text NULL;
