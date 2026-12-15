-- The open invitations of one address, across tenants: a signed-in person
-- reads the ones sent to the address their sign-in proved, before they hold
-- a place in any of those orgs. The tenant leads the other index on the
-- address, so this read has one of its own.

CREATE INDEX ix_invitations_email ON core.invitations (email);
