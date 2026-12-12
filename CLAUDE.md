# Workshop Project Context

This project is an entry in the **Agent Battleground hackathon**: a working AI agent for the team's use case, deployed on Amazon Bedrock AgentCore. The Battleground observes the deployed agent's real behaviour through its telemetry, so build a good agent and make sure it can be seen.

> **Scripted exam:** if the team has a block (your facilitator names it), read its brief, `~/environment/practice/<block>/brief.md`, before anything else: it is the contract the agent is graded against. On a scripted exam the payload is the block's request object, with no `prompt` field, so replace the template's `parse_payload`. The entrypoint returns one JSON object as the whole response body (`return`, not `yield`): no streaming, no prose or markdown fences around it. Have code, not the model, copy each `evidence` value verbatim from the source text. The streaming rule further down is for chat agents only.

> **#1 deployment gotcha:** CDK auto-generates env var names from resource names defined in `agentcore.json`. Your own variables go in the runtime's `envVars` list; an `environment` block is dropped by the CLI. See the AgentCore Deployment Guide below → *CDK Auto-Generated Environment Variables*.

@AGENTS.md
