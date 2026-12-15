// Pure: who sees the "Organization name" card, and when it lets them save.
// The server holds the same rules: an owner or an admin, a name that is not
// blank and no longer than a new org's may be.
import type { tenancy } from "@acme/client";
import { errorMessage } from "../../app/errorMessage";

/** The longest name an org may have, as the server holds it. */
export const MAX_ORG_NAME_LENGTH = 200;

/** An owner or an admin renames an org, a personal org as a team one. */
export function mayRenameOrg(me: tenancy.MeView | undefined): boolean {
  return me?.role === "owner" || me?.role === "admin";
}

/** Why what was typed cannot be the org's name, or null when it can. */
export function nameRefusal(typed: string): string | null {
  const name = typed.trim();
  if (!name) return "Name the organization.";
  if (name.length > MAX_ORG_NAME_LENGTH) return `A name is at most ${MAX_ORG_NAME_LENGTH} characters.`;
  return null;
}

/** Whether what was typed is a name the org can take and does not have. */
export function isNewName(typed: string, current: string | undefined): boolean {
  return current !== undefined && nameRefusal(typed) === null && typed.trim() !== current;
}

export function renameRefusal(caught: unknown): string {
  return errorMessage(caught, "Renaming the organization failed.");
}
