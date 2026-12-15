import { Button, Card, ErrorText, Muted, TextField } from "../../design/kit";
import { tokens } from "../../design/tokens";
import type { RenameOrgVm } from "./useRenameOrgVm";

/** An owner or an admin gives the org a new name. Everyone in it sees the
 * name change where the org is shown, with no sign-out. */
export function RenameOrgCard({ vm }: { vm: RenameOrgVm }) {
  if (!vm.shown) return null;
  return (
    <Card title="Organization name" id="organization-name">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void vm.save();
        }}
        style={{ display: "grid", gap: tokens.space.sm }}
        data-rename-org
      >
        <Muted>Everyone in the organization sees the new name at once. Its short name stays as it is.</Muted>
        <div style={{ display: "flex", flexWrap: "wrap", gap: tokens.space.sm, alignItems: "end" }}>
          <TextField label="Name" autoComplete="off" value={vm.typed} onChange={vm.setTyped} />
          <Button type="submit" disabled={!vm.maySave}>
            {vm.saving ? "Saving…" : "Save"}
          </Button>
        </div>
        {vm.refusal ? <ErrorText>{vm.refusal}</ErrorText> : null}
      </form>
    </Card>
  );
}
