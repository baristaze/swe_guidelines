import { describe, expect, it } from "vitest";
import { ApiError, type tenancy } from "@acme/client";
import { isNewName, MAX_ORG_NAME_LENGTH, mayRenameOrg, nameRefusal, renameRefusal } from "./renameOrgModel";

const owner: tenancy.MeView = {
  user: { id: "u1", email: "ann@example.test", display_name: "Ann", created_at: "2026-09-01T00:00:00Z" },
  org: { id: "o1", name: "Ajax", slug: "ajax", kind: "team", created_at: "2026-09-01T00:00:00Z" },
  role: "owner",
  permissions: ["read", "write", "manage_members", "manage_keys"],
  app: "portal",
};

describe("rename org model", () => {
  it("shows the card to an owner and an admin, of a personal org too, and to nobody else", () => {
    expect(mayRenameOrg(owner)).toBe(true);
    expect(mayRenameOrg({ ...owner, role: "admin" })).toBe(true);
    expect(mayRenameOrg({ ...owner, org: { ...owner.org, kind: "personal" } })).toBe(true);
    expect(mayRenameOrg({ ...owner, role: "member" })).toBe(false);
    expect(mayRenameOrg({ ...owner, role: "viewer" })).toBe(false);
    expect(mayRenameOrg(undefined)).toBe(false);
  });

  it("refuses a blank name and one longer than an org's may be", () => {
    expect(nameRefusal("")).toBe("Name the organization.");
    expect(nameRefusal("   ")).toBe("Name the organization.");
    expect(nameRefusal("x".repeat(MAX_ORG_NAME_LENGTH + 1))).toContain("at most 200");
    expect(nameRefusal("x".repeat(MAX_ORG_NAME_LENGTH))).toBeNull();
    expect(nameRefusal(" Ajax Labs ")).toBeNull();
  });

  it("saves only a name the org can take and does not have", () => {
    expect(isNewName("Ajax Labs", "Ajax")).toBe(true);
    expect(isNewName("ajax", "Ajax")).toBe(true);
    expect(isNewName(" Ajax ", "Ajax")).toBe(false);
    expect(isNewName("", "Ajax")).toBe(false);
    expect(isNewName("Ajax Labs", undefined)).toBe(false);
  });

  it("says the server's refusal as a sentence", () => {
    const refused = new ApiError(403, "not_authorized", "missing permission: manage_members", "req-1");
    expect(renameRefusal(refused)).toBe("Missing permission: manage_members.");
    expect(renameRefusal(null)).toBe("Renaming the organization failed.");
  });
});
