# Project Memory

Rules the human explicitly required, approved, or rejected for this project.

## Deliver a message to a running member over the control channel

### Rule

A message for a running pool task must be sent to the member agent over its
control channel, using the `call_instruction` action with the `ctx.btw`
instruction. Do not deliver it by writing to an Agent2LLM inject file.

### Why

The human rejected the inject-file implementation directly: the message belongs
to the agent, so it must reach the agent through the control channel. The inject
file is how a task result reaches the manager, and it is only consumed at an LLM
call boundary, so it is the wrong transport for a live instruction.

### Applies to

Any future feature that needs to reach a running member agent, not only `btw`.

## Reuse one parameter name for the same meaning

When actions expose the same timeout concept, use `timeout_seconds` consistently rather than adding another spelling or compatibility alias. Reuse an existing parameter for equivalent meanings unless a distinct parameter is necessary; this prevents avoidable tool-call errors.
