---
name: cinderloom
description: Use Cinderloom MCP to coordinate meaningful game-development tasks and record concrete asset needs. Activate when work involves Cinderloom, task tracking, or declaring/reviewing asset needs; not for ordinary coding or asset generation.
---

# Cinderloom game coordination

Use this skill only when a Cinderloom operation is relevant. Keep ordinary game development in the normal workflow; Cinderloom is not a general file editor, code scanner, test runner, asset generator, or review UI.

## Before using Cinderloom

- If this session has not verified the Cinderloom connection, call `project_info` and confirm the selected target is the user's game project. Use the reported permission mode to determine which operations are available. Never infer the target from the working directory.
- If the target is wrong or ambiguous, stop and ask the user to correct the MCP configuration. Do not write to another target.
- Read the target project's `CINDERLOOM.md` when project-specific details, tool semantics, setup, or limitations are needed. Preserve other project instructions and design notes.
- If an MCP operation is unavailable, explain that instead of pretending it ran or silently switching to a different target.

## Choose a useful operation

- **Asset need:** When work reveals a concrete missing asset, use `need_declare` only if available in the configured permission mode. Provide a stable asset ID, concise spec hint, and source usage paths. Use `needs` to inspect declared needs. Cinderloom does not discover missing assets by scanning code.
- **Development task:** Use task tools for meaningful work items or milestones when they improve coordination, not for every small edit or as a duplicate of another tracker without reason. Use the available task tools to inspect, create, claim/release, or transition tasks as appropriate. Move completed work to `needs_review`; leave approval/rejection to the user.
- **Design notes:** Keep project decisions in the target's `memory/` files using normal file-editing tools. Preserve existing content; MCP does not edit those files or load them automatically.
- Explain meaningful Cinderloom actions and summarize their results. Ask the user when a needed ID, scope, or decision is unclear.

## Boundaries

- Read-only mode exposes `project_info`, `doctor`, `tasks`, and `needs`. Trusted mode may additionally expose `init_target`, task write/claim/approval tools, and `need_declare`; the MCP server's permissions are fixed at launch. Never change permission mode just to make a tool available.
- Generation and critique can involve live provider calls and charges; they are not MCP operations. There is no enforced spend ceiling. Do not invoke provider-backed generation unless the user explicitly requests it and confirms model and acceptable spend limit.
- For first-time installation or MCP setup, follow the Cinderloom checkout's `SETUP.md`. Do not alter MCP configuration or project instructions as part of ordinary task/need tracking.
