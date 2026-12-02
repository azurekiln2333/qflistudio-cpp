# Trellis adapter publication provenance

The read-only pre-implementation audit identified 54 generated files: 46 under
`.agents/` and eight under `.codex/`. The installed package
`@mindfoldhq/trellis` is version `0.6.17`; its installation was inspected at
`D:/AppData/Roaming/npm/node_modules/@mindfoldhq/trellis`. The repository's
`.trellis/.version` already records `0.6.17` and is unchanged.

The audit compared the candidates with the existing local generation catalog.
All 54 matched the catalog at that research checkpoint. The installed Codex
configurator generates skills, agents, hooks, `config.toml` and `hooks.json`.
An empty `.codex/skills` directory is deliberate. Windows rendering resolves
`{{PYTHON_CMD}}` and template `python3` commands to `python`. This is the declared
platform rendering difference from raw installed templates, not a new override.
The candidates are copied intact into this branch; no template regeneration or
new local executable validation is performed.

The updated catalog also contains eight `.pi/` entries. They record local
generation inventory. `.pi/` remains ignored and is not published by this task.
Other unused adapter catalog paths need not exist in this checkout. Hosted
checks examine the published files, their syntax and referenced hook paths.
They must not turn the global catalog into a mandatory installed-file list or
reject future documented customizations through blanket hash equality.

The only ignore-policy additions expose `.codex/config.toml` and
`.codex/hooks.json`; local state stays ignored. User-owned `icon/` files remain
outside this publication. Existing cloud-only project policy overrides local
validation and approval examples contained in generated templates.
