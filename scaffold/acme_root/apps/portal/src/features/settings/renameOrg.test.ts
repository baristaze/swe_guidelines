// @vitest-environment jsdom
// A rename reaches the chrome with no sign-out. The real bar, chip, card,
// queries, and push router run over a fake transport that holds the org's
// name as the server does: the tab that renames reads it again at once, and
// every other tab of the org on the push.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { tenancy } from "@acme/client";
import { AppNav } from "../../app/AppNav";
import { queryClient } from "../../app/queryClient";
import { useMe } from "../../queries/tenancy";
import { parseEnvelope } from "../../realtime/envelopes";
import { routeEnvelope } from "../../realtime/router";
import { useAuthSessionStore } from "../../store/authSession";
import { RenameOrgCard } from "./RenameOrgCard";
import { useRenameOrgVm } from "./useRenameOrgVm";

const at = "2026-09-01T00:00:00Z";
const user = { id: "u1", email: "ann@example.test", display_name: "Ann", created_at: at } as tenancy.UserView;
const orgOf = (id: string, name: string) =>
  ({ id, name, slug: id, kind: "team", created_at: at, deleted_at: null }) as tenancy.OrgView;

const server = vi.hoisted(() => ({
  role: "owner",
  names: { o1: "Ajax", o2: "Bakery" } as Record<string, string>,
  patches: [] as unknown[],
  reads: [] as string[],
}));

vi.mock("../../app/api", () => ({
  api: {
    get: (path: string) => {
      server.reads.push(path);
      if (path === "/v1/me")
        return Promise.resolve({ app: "portal", role: server.role, permissions: ["read"], user, org: orgOf("o1", server.names.o1!) });
      if (path.startsWith("/v1/auth/memberships"))
        return Promise.resolve({
          items: Object.entries(server.names).map(([id, name]) => ({ org: orgOf(id, name), user, role: server.role })),
          next_cursor: null,
        });
      return Promise.reject(new Error(`no read for ${path}`));
    },
    patch: (path: string, body: { name: string }) => {
      if (path !== "/v1/orgs/current") return Promise.reject(new Error(`no answer for ${path}`));
      server.patches.push(body);
      server.names.o1 = body.name;
      return Promise.resolve(orgOf("o1", body.name));
    },
  },
}));
vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);

function Settings() {
  const me = useMe();
  return createElement("div", null, createElement(AppNav), createElement(RenameOrgCard, { vm: useRenameOrgVm(me.data) }));
}

const container = document.createElement("div");
document.body.append(container);
let root: ReturnType<typeof createRoot>;

const settle = async () => {
  for (let turn = 0; turn < 5; turn += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
};
const chip = () => container.querySelector(".acme-org-home")!.textContent;
const field = () => container.querySelector<HTMLInputElement>("[data-rename-org] input")!;
const save = () => container.querySelector<HTMLButtonElement>("[data-rename-org] button[type='submit']")!;
const type = (value: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field(), value);
    field().dispatchEvent(new Event("input", { bubbles: true }));
  });
const places = async () => {
  await act(async () => container.querySelector<HTMLButtonElement>(".acme-org-caret")!.click());
  return container.querySelector("[role='menu'][aria-label='Organizations']")!.textContent;
};

beforeEach(async () => {
  queryClient.clear();
  server.role = "owner";
  server.names = { o1: "Ajax", o2: "Bakery" };
  server.patches.length = 0;
  useAuthSessionStore.getState().setAuthSession("ses_ajax", "ajax");
  const router = createMemoryRouter([{ path: "/settings", Component: Settings }], { initialEntries: ["/settings"] });
  root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client: queryClient }, createElement(RouterProvider, { router })));
  });
  await settle();
});
afterEach(async () => {
  await act(async () => root.render(null));
  useAuthSessionStore.getState().clear();
});

it("shows the owner the new name in the chip once they save it, in the same session", async () => {
  expect(chip()).toBe("AAjax");
  expect(field().value).toBe("Ajax");
  expect(save().disabled).toBe(true);

  await type("  Ajax Labs ");
  expect(save().disabled).toBe(false);
  await act(async () => save().click());
  await settle();

  expect(server.patches).toEqual([{ name: "Ajax Labs" }]);
  expect(chip()).toBe("AAjax Labs");
  expect(field().value).toBe("Ajax Labs");
  expect(save().disabled).toBe(true);
});

it("refuses a blank name before anything is sent", async () => {
  await type("   ");
  expect(save().disabled).toBe(true);
  await act(async () => { container.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
  expect(server.patches).toEqual([]);
  expect(container.textContent).toContain("Name the organization.");
  expect(chip()).toBe("AAjax");
});

it("shows another tab of the org the new name, and its places read again, on the push", async () => {
  // Someone else renamed this org, and another of the person's places has a
  // new name too: the push says the org changed, and both are read again.
  server.role = "member";
  await act(async () => { await queryClient.invalidateQueries(); });
  await settle();
  expect(container.querySelector("[data-rename-org]")).toBeNull();
  expect(chip()).toBe("AAjax");
  server.names = { o1: "Ajax Labs", o2: "Bakery & Co" };
  server.reads.length = 0;

  const push = parseEnvelope(
    JSON.stringify({
      type: "change_event",
      sent_at: null,
      topic: "entity_changed",
      payload: { kind: "tenancy.org.updated", target_id: "o1", seq: 7, actor_id: "u2" },
    }),
  )!;
  await act(async () => { routeEnvelope(queryClient, push); });
  await settle();

  expect(server.reads.filter((path) => path === "/v1/me")).toHaveLength(1);
  expect(chip()).toBe("AAjax Labs");
  expect(await places()).toContain("Bakery & Co");
});
