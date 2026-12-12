# Security

## Trust model

spec-loop constrains honest coding agents, not malicious ones. Hooks, scope checks and the Stop gate reduce mistakes and self-certification; they are not a sandbox. A model or user with shell access can still edit state files or bypass best-effort command checks.

## What is stored

- Project state lives in `<git root>/.claude/state/spec-loop/` and is ignored by git.
- The review bundle contains the requirement statement, contract, diff, changed-file list and test evidence. It is sent to the reviewer model; it is not uploaded anywhere else.
- User-level error logs live in `~/.claude/spec-loop/errors.log`.

## Reporting

Open a GitHub issue at https://github.com/HowieKwok/spec-loop for security-relevant bugs. Do not include secrets, tokens or private repository contents in the report.

## Non-goals

- No sandbox, no privilege separation, no protection against a malicious agent.
- No remote service, no telemetry, no automatic commit or push.
