---
maintainer: AI
author: DawsonLin
status: done
created: 2026-11-29
---

# Enable `command.exec` with cross-platform support

## Requirement

The Node must execute an arbitrary command line on Linux, Windows and macOS.

## Current state

`protocol.OperationCommandExec` is declared and mapped to `security.PermissionExec`,
but `Operation.Enabled()` returns false and `Dispatcher.authorize` refuses any request
carrying `argv` with `invalid_argument`. The design document records the exclusion as
a deliberate first-version decision:

> `command.exec` is excluded from the first version because a command allowlist is
> not a sandbox.

The human now requires the operation. This reverses that decision, so the principle
layer is updated in the same change rather than left contradicting the code.

## Defects found while analysing

1. **The node proof does not bind `argv`.** `security.CanonicalNodeOperation` signs
   the node id, key id, operation, scope, path, offset, length, request id, timestamp
   and nonce. It does not sign the command. Enabling exec without fixing this would
   let a party that can alter the forwarded request substitute the command while the
   signature still verifies. The Server is not trusted to authorize, but it is trusted
   to forward faithfully; the Node's whole gate is "verify what the caller asked for",
   so the command must be inside the signature.

2. **The child process would inherit the Node's secrets.** The Node's environment
   holds `CONNECTOR_NODE_TUNNEL_TOKEN`, a Server-wide credential. A child that
   inherited it would hand that secret to any command a caller runs.

3. **A timeout that kills only the direct child leaves the real work running.** A
   wrapper such as `sh -c 'sleep 100'` survives as an orphan and keeps burning CPU
   after the caller was told the request timed out.

4. **`os.Root` cannot contain a child process.** The fence bounds path resolution
   inside the Node's own process. A child runs with the Node user's privileges. This
   is not fixable and must be stated wherever `exec` is offered.

## Resolution

- `argv` is an array, executed directly with no shell, so one definition holds on all
  three platforms.
- `argv` is appended to the canonical node operation, but only for `command.exec`, so
  every existing read proof keeps its exact current form.
- The child environment is the parent environment minus every `CONNECTOR_*` variable.
- A timeout and an output cap are configurable and bounded.
- The whole process group is killed on timeout: `Setpgid` plus `kill(-pid)` on POSIX,
  `taskkill /T /F` on Windows.
- A non-zero exit status is a successful execution carrying `exit_code`; only a
  failure to start, a timeout or an internal error is a non-zero `code`.
- The containment limitation is documented in the principle document, the Node skill
  and the CLI help.

## Verification

See `.task/plan_20261129T194758_command-exec.md` for the acceptance criteria and the
adversarial cases.
