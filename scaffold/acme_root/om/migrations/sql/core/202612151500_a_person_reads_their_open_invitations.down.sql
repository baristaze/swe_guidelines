-- Takes the index of the open invitations of one address back out, and the
-- address a sign-in proved off its credentials.

DROP INDEX core.ix_invitations_email;
ALTER TABLE core.auth_sessions DROP COLUMN proven_email;
