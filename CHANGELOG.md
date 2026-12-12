# Changelog

The latest release is listed here; every release's notes, older ones
included, stay on its GitHub release. Releases are tagged
`vMAJOR.MINOR.PATCH`; see `CONTRIBUTING.md` for what bumps which
number.

## 0.67.1 (2026-12-12)

A copy's own gate passes where it used to fail on a valid copy: one
that has filled its deployment's names, and one checked in a tree with
no git history. Patch: tests only.

To move, a copy takes the scaffold's tests in place of any it changed
to pass with its own names.

### Fixed

- **A copy that fills its deployment's names keeps its gate green**
  (#306). The site's tests expect the links the copy's own
  `deployment/cloud/environments.json` names. The create script's
  placeholder tests, and the shipped half of its tracker test, run on a
  tree of their own holding the shipped placeholders, so a real run on
  placeholders still refuses before any command and names each. The
  WorkOS desired-state test derives each application's addresses from
  the hosts `environments.json` names, rather than pinning the shipped
  client ids and addresses.
- **The migration-inputs test passes in a tree with no git history**
  (#307). It lists the files under `om/migrations` from git where the
  tree has history, as before, and from the tree on disk where git
  cannot answer, leaving out bytecode; both listings name a migration
  file no input covers.
