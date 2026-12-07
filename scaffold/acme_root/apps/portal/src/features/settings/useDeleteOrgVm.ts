import { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { tenancy } from "@acme/client";
import { adoptAuthSession } from "../../app/adoptAuthSession";
import { forgetAuthSession, holdAuthSession } from "../../app/forgetAuthSession";
import { useDeleteOrg, useRetention } from "../../queries/tenancy";
import { useNoticesStore } from "../../store/notices";
import { deleteOrg } from "./deleteOrg";
import { confirmsName, mayDeleteOrg, orgGoneLine } from "./deleteOrgModel";

/** The "Delete this organization" card: an owner of a team org opens it,
 * types the org's name, and confirms. Everyone in the org loses it at once;
 * the owner lands in their personal org, told what went. */
export function useDeleteOrgVm(me: tenancy.MeView | undefined) {
  const navigate = useNavigate();
  const remove = useDeleteOrg();
  const gone = orgGoneLine(useRetention().data);
  const notify = useNoticesStore((s) => s.notify);
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [refusal, setRefusal] = useState<string | null>(null);
  const name = me?.org.name;

  const confirm = async () => {
    if (!confirmsName(typed, name)) return;
    setRefusal(null);
    const outcome = await deleteOrg({
      remove: () => remove.mutateAsync({ name: typed }),
      hold: holdAuthSession,
      adopt: adoptAuthSession,
      forget: forgetAuthSession,
      land: (where) => {
        if (where === "home") {
          if (name) notify(`${name} is deleted.`);
          navigate("/", { replace: true });
        } else {
          navigate("/login", { replace: true });
        }
      },
    });
    if (!outcome.deleted && outcome.refusal) setRefusal(outcome.refusal);
  };

  return {
    shown: mayDeleteOrg(me),
    name,
    gone,
    open,
    start: () => setOpen(true),
    cancel: () => {
      setOpen(false);
      setTyped("");
      setRefusal(null);
    },
    typed,
    setTyped,
    mayConfirm: confirmsName(typed, name) && !remove.isPending,
    deleting: remove.isPending,
    confirm,
    refusal,
  };
}

export type DeleteOrgVm = ReturnType<typeof useDeleteOrgVm>;
