// Pure: who sees the "Delete this organization" card, what it says, and when
// it lets the owner go on. The owner types the org's name to say they mean
// it; the server checks the same, forgiving surrounding space and nothing else.
import type { tenancy } from "@acme/client";
import { days } from "./deleteAccountModel";

/** What happens to an org's data, said before it is deleted. Both numbers
 * are the server's, read from the API; until they come it says nothing. */
export function orgGoneLine(retention: tenancy.RetentionView | undefined): string {
  if (!retention) return "";
  const kept = `Its data is kept for ${days(retention.org_days)}, then purged`;
  const backups = retention.backup_days;
  return backups ? `${kept}, and gone from backups ${days(backups)} after that.` : `${kept}.`;
}

/** Only an owner deletes an org, and only a team org: a personal org goes
 * with its person's account. */
export function mayDeleteOrg(me: tenancy.MeView | undefined): boolean {
  return me?.role === "owner" && me.org.kind === "team";
}

/** Whether what was typed is the org's name, spelled as it is. */
export function confirmsName(typed: string, name: string | undefined): boolean {
  if (!name) return false;
  return typed.trim() === name.trim();
}
