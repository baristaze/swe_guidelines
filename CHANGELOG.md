# Changelog

The latest release is listed here; every release's notes, older ones
included, stay on its GitHub release. Releases are tagged
`vMAJOR.MINOR.PATCH`; see `CONTRIBUTING.md` for what bumps which
number.

## 0.68.0 (2026-12-13)

The scaffold's type check runs ty in place of pyright: on a fresh copy
it checks the same files in about 0.2 s where pyright took about 6.4 s,
at about a quarter of the memory, with no Node runtime. Minor: the
workspace's type checker and its configuration file change.

To move, a copy ports its own `pyrightconfig.json` entries into
`ty.toml`, and each of its own `# pyright: ignore[...]` and
`# type: ignore[...]` comments to a `# ty: ignore[<rule>]` where ty
still flags its line, removing the rest: an unused one fails the check.

### Changed

- **The type check runs ty** (#310). `make typecheck` runs `ty check`,
  pinned at ty 1.4.0 in the root dev group. `ty.toml` holds the files in
  scope, the Python version, and the search paths, and
  `pyrightconfig.json` goes. Each suppression names its ty rule, and a
  probe set in `infra/tests/type_probes/` holds that each rule the
  suppressions name still refuses its kind of defect. The Layout
  Conventions and `arch-scaffold-service` name `ty.toml`, and DEL-11
  knows ty's table and file.
- **The WorkOS runbook sets each environment's display name** (#309), on
  the Branding page, for the customers' environment and the operators'.
  AuthKit's pages and its emails show it.

### Fixed

- **The buckets interface's annotations name the built-in list** (#310).
  Its own `list` method shadowed `list` in its class's annotations,
  which fail to evaluate at run time on Python 3.14.
- **Context managers return `Generator` and `AsyncGenerator`** (#310),
  where they returned the iterator form ty flags as deprecated.
