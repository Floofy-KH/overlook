# Cinderloom: agent guide

This game project is configured for Cinderloom at:

`C:\Users\Alter\src\overlook`

Cinderloom is a local, offline-first coordination tool for this game project. It
tracks declared asset needs and development tasks; it does not edit game source,
scan code to discover missing assets, or replace your normal coding workflow.
The Cinderloom MCP server is scoped to one explicit target and permission mode
when it starts. Never assume the agent's working directory selects the target.

## When and how to use Cinderloom

- At the start of a session, before using Cinderloom, call `project_info` and
  confirm its target is `C:\Users\Alter\src\overlook`. Call `doctor` for offline configuration and
  path checks. If the target is wrong, stop and ask the user to correct the MCP
  connection; do not write to another project.
- When game work reveals a concrete missing asset, ask the user for or derive a
  stable asset ID, a concise spec hint, and source usage paths. In trusted mode,
  use `need_declare`; use `needs` to review the declared backlog. Do not claim
  Cinderloom discovered needs automatically.
- Use task tools for meaningful work items or milestones when they help
  coordination. Do not create a task for every small code edit or duplicate an
  existing tracker without a reason. Claim/release tasks as appropriate, move
  finished work to `needs_review`, and leave approval/rejection to the user.
- Keep design notes in the target's `memory/` files through normal file editing.
  Preserve existing content. MCP does not read these notes into generation
  context automatically.
- Explain which Cinderloom operation you are using and summarize its result.
  If a tool is unavailable, report that limitation rather than pretending it ran.

Do not use Cinderloom as a general file editor or assume its MCP server can run
checks, inspect source files, generate assets, critique images, or expose review
UIs. Keep ordinary game development in the normal agent workflow.

## Available MCP tools

In `read-only`, available tools are `project_info`, `doctor`, `tasks`, and
`needs`. In `trusted`, Cinderloom additionally exposes `init_target`,
`task_create`, `task_transition`, `task_claim`, `task_release`, `task_approve`,
`task_reject`, and `need_declare`. `actor` is an audit label, not authentication.
The target's `permission_mode` in `cinderloom.toml` controls the tool list and
must not be changed merely to make an unavailable operation appear.

Asset generation, recipe authoring, revision, critiques, review/gallery, and run
export are not currently exposed through MCP. Cinderloom's CLI generation uses
live provider calls that may incur charges; do not invoke it unless the user
explicitly requests generation and confirms an acceptable spend limit and model.
There is no enforced spend ceiling. Ordinary MCP `doctor` is offline.

## MCP connection setup

If Cinderloom tools are already available, verify them as described above. If
not, identify the agent harness and consult its current instructions for MCP
configuration, including supported config format and reload method. Prefer a
project/workspace-local config when supported, preserve existing settings, and
configure a stdio server for this explicit target:

```text
command: cinderloom
args: ["mcp", "--project", "C:\Users\Alter\src\overlook"]
```

If running from a source checkout managed with uv, use its absolute path:

```text
command: uv
args: ["run", "--project", "<cinderloom-checkout>", "cinderloom", "mcp",
       "--project", "C:\Users\Alter\src\overlook"]
```

Reload/restart the connection using the harness-supported mechanism, then verify
with `project_info` and `doctor`. The user's instruction to initialize Cinderloom
authorizes adding the server entry, but not changing permission mode or unrelated
harness settings. If setup/reload is blocked, explain the specific blocker and
remaining step rather than claiming it succeeded.
