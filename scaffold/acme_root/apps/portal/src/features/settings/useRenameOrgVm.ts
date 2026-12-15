import { useState } from "react";
import type { tenancy } from "@acme/client";
import { useRenameOrg } from "../../queries/tenancy";
import { useNoticesStore } from "../../store/notices";
import { isNewName, mayRenameOrg, nameRefusal, renameRefusal } from "./renameOrgModel";

/** The "Organization name" card: an owner or an admin types a new name and
 * saves it. The field holds the org's name until they type, so a rename
 * made in another tab shows here too. */
export function useRenameOrgVm(me: tenancy.MeView | undefined) {
  const rename = useRenameOrg();
  const notify = useNoticesStore((s) => s.notify);
  const [draft, setDraft] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const current = me?.org.name;
  const typed = draft ?? current ?? "";

  const save = async () => {
    if (!isNewName(typed, current)) {
      setRefusal(nameRefusal(typed));
      return;
    }
    setRefusal(null);
    try {
      const renamed = await rename.mutateAsync({ name: typed.trim() });
      setDraft(null);
      notify(`This organization is now ${renamed.name}.`);
    } catch (caught) {
      setRefusal(renameRefusal(caught));
    }
  };

  return {
    shown: mayRenameOrg(me),
    typed,
    setTyped: (value: string) => {
      setDraft(value);
      setRefusal(null);
    },
    maySave: isNewName(typed, current) && !rename.isPending,
    saving: rename.isPending,
    save,
    refusal,
  };
}

export type RenameOrgVm = ReturnType<typeof useRenameOrgVm>;
