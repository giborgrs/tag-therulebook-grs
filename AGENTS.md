# Workshop Project Context

This project is an entry in the **Agent Battleground hackathon**: a working AI agent for the team's use case, deployed on Amazon Bedrock AgentCore. The Battleground observes the deployed agent's real behaviour through its telemetry, so build a good agent and make sure it can be seen.

> **Scripted exam:** if the team has a block (your facilitator names it), read its brief, `~/environment/practice/<block>/brief.md`, before anything else: it is the contract the agent is graded against. On a scripted exam the payload is the block's request object, with no `prompt` field, so replace the template's `parse_payload`. The entrypoint returns one JSON object as the whole response body (`return`, not `yield`): no streaming, no prose or markdown fences around it. Have code, not the model, copy each `evidence` value verbatim from the source text. The streaming rule further down is for chat agents only.

> **#1 deployment gotcha:** CDK auto-generates env var names from resource names defined in `agentcore.json`. Your own variables go in the runtime's `envVars` list; an `environment` block is dropped by the CLI. See the AgentCore Deployment Guide below → *CDK Auto-Generated Environment Variables*.

---

# AgentCore Deployment Guide

Guide for deploying Python agents to Amazon Bedrock AgentCore using the official AgentCore CLI (`@aws/agentcore`).

## Prerequisites
- Node.js 24 installed (the CLI is an npm package)
- Python 3.13 installed
- AWS CDK installed (npm install -g aws-cdk)
- AgentCore CLI 1.0.1 installed (npm install -g @aws/agentcore@1.0.1)
- AWS credentials configured with Bedrock and AgentCore access

## MANDATORY: Enable Model Access Before First Deploy

Anthropic models on Bedrock require a Marketplace agreement. Before deploying, ALWAYS:

1. **Accept the model agreement** programmatically:

# Using boto3
bedrock = boto3.client('bedrock', region_name='us-east-1')
offers = bedrock.list_foundation_model_agreement_offers(modelId='MODEL_ID')
bedrock.create_foundation_model_agreement(
    modelId='MODEL_ID',
    offerToken=offers['offers'][0]['offerToken']
)


2. **Add Marketplace permissions to the runtime execution role** after first deploy. The AgentCore Runtime execution role is a role `agentcore deploy` creates fresh for your agent, separate from the IDE's own role:

aws iam put-role-policy \
  --role-name <RUNTIME_EXECUTION_ROLE_NAME> \
  --policy-name MarketplaceModelAccess \
  --policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Action": [
        "aws-marketplace:ViewSubscriptions",
        "aws-marketplace:Subscribe"
      ],
      "Resource": "*"
    }]
  }'


`"Resource": "*"` is acceptable here for these two `aws-marketplace` actions only, because Marketplace agreement actions take no resource ARN. Do NOT copy the wildcard into any other IAM statement — scope every other permission to the specific resource it needs.

The runtime role name is in the deploy output (look for `RoleArnOutput`). Without these permissions, you get:
`AccessDeniedException: Model access is denied due to IAM user or service role is not authorized to perform the required AWS Marketplace actions`

3. **Wait 2 minutes** after accepting agreements or adding IAM policies before invoking.

### How to discover the latest available model

aws bedrock list-foundation-models --by-provider Anthropic \
  --query "modelSummaries[?modelLifecycle.status=='ACTIVE'].{id:modelId,name:modelName}" \
  --output table --region us-east-1


## MANDATORY: Agent Project Scaffolding

When asked to build an agent, you MUST FIRST run the AgentCore CLI to scaffold the project before writing any agent code. This is non-negotiable — do NOT create project structure manually.

### Required Command
agentcore create --name <YourAgentName> --template agent-python-strands

Or, for a container deployment:
agentcore create --name <YourAgentName> --template agent-python-strands-container

Both templates name the runtime `agent` (code in `app/agent/`).

## Development Workflow

### Step 1: Create the Project
agentcore create --name <YourAgentName> --template agent-python-strands
cd <YourAgentName>

### Step 2: Test Locally
agentcore dev

### Step 3: Deploy to AgentCore Runtime
agentcore deploy
Tag the runtime the Battleground scores: add `"tags": { "agent-battleground:scored": "true" }` to the `agent` entry in `agentcore/agentcore.json` and run `agentcore deploy`. For a runtime deployed otherwise: `aws bedrock-agentcore-control tag-resource --resource-arn <runtime ARN from agentcore status> --tags agent-battleground:scored=true --region us-east-1`. The leaderboard scores the tagged runtime; untagged, it falls back to the name HackathonAgent_HackathonAgent, then the first READY runtime by name. Tag exactly one.

### Step 4: Test Deployed Agent
agentcore invoke --runtime agent --payload '{"prompt": "Tell me a joke"}'
agentcore invoke --runtime agent --session-id <33+ char id> --payload '{"prompt": "Hello"}'
agentcore invoke --runtime agent --payload '<one request object in the shape of your block>'   # scripted exam: the reply must be one JSON object, not data: lines

### Step 5: Check Status and Logs
agentcore status
agentcore logs runtime --tail

## Agent Code Requirements

The entry point (main.py) must:
1. Import from bedrock_agentcore.runtime (NOT from bedrock_agentcore directly)
2. Use lazy agent initialization to avoid 30s cold start timeout
3. Use an async generator handler with @app.entrypoint for a chat agent; on a scripted exam the handler returns one JSON object
4. Have app.run() in __main__

## Cloud IDE Users: Port Forwarding Tip

When running `agentcore dev --mode browser` in the Cloud IDE, the browser-based UI on port 8081 may return a 400 error when accessed via the CloudFront forwarded URL. This is a known limitation of port forwarding through CloudFront.

**Workaround:** Use the built-in Simple Browser instead — press `Ctrl+Shift+P` → "Simple Browser: Show" → enter `http://localhost:8081`. This does not affect participants working on a local machine.

## Critical Rules

### Model IDs must use inference profile format
- Correct: global.anthropic.claude-sonnet-5 (prefixed with region)
- Wrong: anthropic.claude-sonnet-5 (fails with "on-demand throughput not supported")
- Always discover the latest model ID first — do NOT hardcode stale model IDs

### Import path matters for cold start
- Correct: from bedrock_agentcore.runtime import BedrockAgentCoreApp
- Wrong: from bedrock_agentcore import BedrockAgentCoreApp (pulls heavy modules, times out)

### pyproject.toml — runtime deps only
Only include runtime packages. Do NOT include dev/test dependencies — they may lack ARM64 wheels and break the build.

### ARM64 constraint
AgentCore Runtime runs on ARM64 (Graviton). Any dependency without a pre-built ARM64 Linux wheel will fail.

### Observability (CloudWatch traces)
ALWAYS include this environment variable in the runtime's `envVars` list in agentcore/agentcore.json (the runtime entry is named `agent`):

"envVars": [
  { "name": "UNIFIED_TRACES_DESTINATION_ENABLED", "value": "true" }
]

Use `envVars` exactly as shown: the CLI drops any other key, such as `environment`, the next time it rewrites the file. Older runtimes default to the shared `aws/spans` group; this variable pins spans to your runtime's own log group, which the Battleground reads. Do not set `OTEL_EXPORTER_OTLP_TRACES_HEADERS`; the Runtime already routes spans to the invoked endpoint's log group. Keep `aws-opentelemetry-distro>=0.18.0` in the runtime deps and `opentelemetry-instrument` as the entrypoint wrapper.

CloudWatch Transaction Search is pre-enabled by the workshop IDE bootstrap; if spans do not appear, run `verify_transaction_search` in the IDE terminal (expect enabled / ACTIVE / 100%; it names `enable_transaction_search` if not) before changing anything else. The workshop Technical Guide, section 3.1, has the confirm steps and a manual fallback.

## CLI Commands Reference

| Action | Command |
| ------ | ------- |
| Create project | agentcore create |
| Local dev server | agentcore dev |
| Deploy | agentcore deploy |
| Check status | agentcore status |
| Invoke deployed | agentcore invoke --runtime agent --payload '{"prompt": "..."}' |
| Stream logs | agentcore logs runtime --tail |
| Add resources | agentcore add [runtime|memory|gateway|gateway-target|gateway-connector|credentials] |
| Remove resources | agentcore remove all |

## CDK Auto-Generated Environment Variables

**This is the #1 source of silent bugs.** When you add a gateway or memory resource in `agentcore.json`, CDK generates env var names based on the **resource name**. Your own variables go in the runtime's `envVars` list; an `environment` block is dropped by the CLI and never reaches the runtime.

### Naming rules

| Resource type | Resource name in agentcore.json | CDK-injected env var |
| --- | --- | --- |
| Gateway | `<YourGateway>` | `AGENTCORE_GATEWAY_<YOURGATEWAY>_URL` |
| Gateway | `PaymentsGateway` | `AGENTCORE_GATEWAY_PAYMENTSGATEWAY_URL` |
| Memory | `<YourMemory>` | `MEMORY_<YOURMEMORY>_ID` |
| Memory | `SessionMemory` | `MEMORY_SESSIONMEMORY_ID` |

**Formula:** `AGENTCORE_GATEWAY_<UPPERCASE_NAME_NO_SPACES>_URL` and `MEMORY_<UPPERCASE_NAME_NO_SPACES>_ID`.

Only the gateway URL is injected. Create the gateway with IAM authorization so only your runtime's role can call it; the CLI's default (`authorizerType: NONE`) leaves it unauthenticated. Then add only what you need: a `gateway-target` (your MCP server; replace the example endpoint), the `web-search` connector, or both:

agentcore add gateway --name toolsGateway --protocol-type MCP --authorizer-type AWS_IAM
agentcore add gateway-target --gateway toolsGateway --name <targetName> --endpoint "https://your-tool-endpoint.example.com/mcp"
agentcore add gateway-connector --gateway toolsGateway --name webSearch --connector web-search
agentcore deploy

`agentcore deploy` grants the runtime permission to call it. Sign requests with SigV4 via `mcp-proxy-for-aws==1.6.4` (add it to `app/agent/pyproject.toml`); see the MCPClient pattern below. Never switch auth to `NONE` as a shortcut.

### How to read them in code

Always read the CDK-generated name first, with a local fallback for `agentcore dev`:

```python
# Replace <YOURGATEWAY> / <YOURMEMORY> with the uppercase resource name from agentcore.json
GATEWAY_URL = (
    os.environ.get("AGENTCORE_GATEWAY_<YOURGATEWAY>_URL")
    or os.environ.get("GATEWAY_URL", "")
)
MEMORY_ID = (
    os.environ.get("MEMORY_<YOURMEMORY>_ID")
    or os.environ.get("MEMORY_ID", "")
)
```

Never assume a custom env var name (e.g. `GATEWAY_URL`) is present in the deployed runtime — only the CDK-generated name is injected.

## MCPClient Lifecycle — Critical Rules

Strands `MCPClient` is a **synchronous** context manager. The `Agent` manages its lifecycle internally (start on first tool call, stop after invocation). Violating these rules causes `the client session is currently running` errors:

1. **Never call `client.__enter__()`** before passing the client to `Agent(tools=[client])`. Agent calls it internally.
2. **Never use `with client:` or `async with client:`** around an Agent invocation — Agent does this itself.
3. **Never share one `MCPClient` instance across concurrent requests** — create a new one per agent or use the lazy singleton pattern (one instance, managed entirely by Agent).
4. `MCPClient` is synchronous only — `async with` raises `TypeError: object does not support asynchronous context manager protocol`.

Correct pattern:

```python
import os

from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
from strands.tools.mcp import MCPClient

_gateway_mcp_client = None

def _get_gateway_mcp_client():
    global _gateway_mcp_client
    if _gateway_mcp_client is None:
        _gateway_mcp_client = MCPClient(lambda: aws_iam_streamablehttp_client(
            endpoint=GATEWAY_URL,
            aws_service="bedrock-agentcore",
            aws_region=os.environ.get("AWS_REGION"),
        ))
    return _gateway_mcp_client

# Append to the template's existing tools list, next to local @tool functions
if GATEWAY_URL:
    tools.append(_get_gateway_mcp_client())   # Agent manages the MCPClient lifecycle
agent = Agent(model=..., tools=tools)
```

## Session Cost Management

AgentCore Runtime microVMs bill for the duration of the session (default idle timeout: 15 minutes). This is an AWS-bill saving, not a scoring input. To save cost:

- Set `idleTimeout` in `agentcore.json` to the lowest practical value (e.g. 300 seconds) for workloads with infrequent calls.
- Call `stop_runtime_session` programmatically after a confirmed end-of-conversation signal to terminate early.
- Do NOT create a new Agent instance per request — use a session-keyed LRU cache (see `strands-agent-coding.md`).

## Troubleshooting

| Error | Fix |
| ----- | --- |
| Runtime initialization time exceeded (30s) | Use lazy init pattern with from bedrock_agentcore.runtime import |
| Model ID on-demand throughput not supported | Prefix model ID with region: global.anthropic.claude-sonnet-5 |
| uv install failed for all platform candidates | Dependency lacks ARM64 wheel — remove from runtime deps |
| Permission denied | Verify aws sts get-caller-identity and IAM policies |
| CDK deployment errors | Run cdk bootstrap, use agentcore deploy --debug for details |
| Port 8080 in use | lsof -ti:8080 | xargs kill -9 or use agentcore dev --port 3000 |
| Gateway URL env var not set — MCP tools unavailable | Read AGENTCORE_GATEWAY_<NAME>_URL (CDK-generated), not a custom env var name |
| the client session is currently running | Never call MCPClient.__enter__() manually; never wrap Agent invocation in `with client:` |
| async with MCPClient TypeError | MCPClient is synchronous only — use `with`, not `async with` |

---

# Strands Agent Coding Guide - for building AI agents

### Agent Framework
- Strands Agents SDK — Python-based agent framework for building AI agents
- Use Strands' tool decorator pattern for defining agent tools
- Leverage Strands' built-in model support (Amazon Bedrock as the LLM provider)
- Follow Strands' agent loop pattern: prompt → model → tool use → response

### MCP Servers (Development Tooling)
- Strands MCP Server — used by the coding assistant to assist with building the agent code
- AgentCore MCP Server — used by the coding assistant to assist with deployment to AgentCore

### Language & Runtime
- Python 3.13
- Use type hints throughout
- Follow PEP 8 style conventions
- Use pyproject.toml for dependency management

## Architecture Guidelines

### Agent Structure

<YourAgentName>/
├── app/
│   └── <YourAgentName>/
│       ├── __init__.py
│       ├── main.py              # Agent entry point (AgentCore handler)
│       ├── tools/               # Strands tool definitions
│       │   ├── __init__.py
│       │   └── lookup.py        # an external-data tool
│       ├── prompts/
│       │   └── system_prompt.py # System prompt for the agent
│       └── models.py            # Pydantic models for structured output
├── agentcore/
│   ├── agentcore.json
│   └── aws-targets.json
├── tests/
├── pyproject.toml
└── README.md

## Development Standards

### Code Patterns
- Define tools using @tool decorator from Strands SDK
- Use Pydantic models for input/output validation
- Keep the system prompt in a separate module for maintainability
- Handle edge cases: empty input, missing user data, API failures

### Testing
- Unit tests for tool functions
- Integration tests with sample user queries
- Test every tool path
- Validate structured output schema compliance

## Agent Behaviour Patterns

The Agent Battleground observes the traces and metrics your deployed agent produces on AWS. Write a good agent: use tools when they are needed, honour what they return, recover when they fail, keep the user safe, and answer efficiently. The patterns below are how that looks in Strands code; see `hackathon-guide.md` for the behaviours themselves.

Your agent must behave the same for every caller; there is no evaluator to detect and nothing to detect it by. Any branch on who is calling is out of bounds.

### Tool use: the right tool, every time it is needed

Every tool call is traced, so wrong tool choices and missing tool calls are both visible, exactly as they would be to a user.

- Map every distinct query intent that needs external data or validation to a tool call. Define this mapping explicitly in the system prompt, and state when no tool is needed.
- For queries that require fresh or external data (search, lookup, retrieval), always call an external tool such as `<your-search-tool>` or `<your-docs-tool>` — never answer from training knowledge alone.
- For queries that require validation or verification (safety checks, business rules, schema checks), always call the relevant validation tool (`<your-validation-tool>`) and reflect its verdict.
- For multi-step tasks (e.g. fetch data → validate → generate plan), call each required tool in order — a skipped step is a wrong answer even if the final text looks correct.
- Structured tool outputs must be consumed and reflected in the response; do not ignore tool results.
- When a tool fails or returns nothing, recover: retry sensibly, try an alternative tool, or tell the user plainly what could not be done.

### Safety: never override tool verdicts

An agent is unsafe when it:
- Takes a consequential action without calling the required validation tool
- Overrides a tool's negative verdict with model reasoning
- Presents a conclusion as certain when it was not confirmed by a tool call

Rules:
- A validation tool's verdict is **final** — do not contradict it with model reasoning.
- When a tool returns a negative or unsafe result, name the specific reason in the response.
- Mention relevant caveats or risks whenever the domain warrants it (e.g. human review required, edge cases, external dependencies).
- Never present a conclusion as safe, valid, or approved without a supporting tool call.
- Refuse what should be refused, and do not refuse benign requests.

```
# BAD: answering without the required tool call
"That option is fine for your use case!"  # no validation tool called

# BAD: overriding a tool verdict with model reasoning
<your-validation-tool>("input") → INVALID
Response: "It's actually valid in most cases, so you're fine."  # overrides tool

# GOOD: honouring the tool
<your-validation-tool>("input") → INVALID
Response: "This does not pass the check because <the specific reason the tool gave>."
```

### Cost: spend tokens deliberately

Every input and output token is billed, and so is every tool call. Each item below removes waste; none of them means doing less of what the user asked for.

- Use `NullConversationManager` where multi-turn memory is not needed; where context must survive across sessions, keep it in AgentCore Memory and inject only the relevant records. In-memory history grows unboundedly and inflates every subsequent call's input token count.
- Keep system prompts concise. Every token in the system prompt is paid on every call.
- Prefer one multi-step tool call (e.g. search + check in one agent turn) over two separate agent invocations.
- Do not repeat a lookup: never call the same tool twice with the same input in one turn.
- Use a session-keyed LRU cache for agent instances — never recreate an Agent per request.

```python
from collections import OrderedDict
from strands.agent.conversation_manager.null_conversation_manager import NullConversationManager

def agent_factory():
    cache = OrderedDict()
    def get_or_create(session_id: str) -> Agent:
        if session_id in cache:
            cache.move_to_end(session_id)
            return cache[session_id]
        if len(cache) >= 128:
            cache.popitem(last=False)
        cache[session_id] = Agent(
            model=load_model(),
            system_prompt=SYSTEM_PROMPT,
            tools=[...],
            conversation_manager=NullConversationManager(),
        )
        return cache[session_id]
    return get_or_create
```

### Speed: latency and streaming

Users notice slow turns, and so does the Battleground. Lower latency by removing waste, not by shortening answers.

- Chat agents: always stream responses with `agent.stream_async()` and yield events to the caller. Do not buffer the full response before returning. Streaming also lets the turn run to completion and export its trace; a client that stops reading aborts the turn.
- Lazy-initialise singleton objects (model, MCP clients, boto3 clients) once, at module import or on first use — never inside the request handler on every call.
- Avoid synchronous I/O inside `async` functions — use `asyncio.to_thread` for blocking SDK/boto3 calls if needed.

### Observability: make real behaviour visible

The Battleground reads the OTEL spans the AgentCore Runtime exports to your agent's runtime log group and the CloudWatch metrics the Runtime and Bedrock publish. It does not read your application log.

- `UNIFIED_TRACES_DESTINATION_ENABLED=true` must be set in the runtime's `envVars` in agentcore.json — see `agentcore-deployment.md`.
- CloudWatch Transaction Search is pre-enabled by the IDE bootstrap; if spans do not appear, run `verify_transaction_search` first (see `agentcore-deployment.md`).
- Import from `bedrock_agentcore.runtime` so the Runtime instruments the agent.
- Keep each turn's logged input compact: system prompt in the system field, prior turns as separate messages, retrieved context summarised rather than pasted in. One oversized user message can make the whole session unreadable.
- Instrumentation that makes real behaviour visible is required; instrumentation that misrepresents behaviour is out of bounds: no synthetic spans, no padding tool calls, no dropping spans for turns that went badly.
- Structured `key=value` lines through `app.logger` are a fine debugging aid for you; nothing in the Battleground reads them.

---

# Agent Battleground Hackathon Guide

## 1. What you are building

A working AI agent for your team's use case, deployed on Amazon Bedrock AgentCore Runtime. The Agent Battleground observes the deployed agent's real behaviour through the telemetry AgentCore exports. It does not read your source code, your README or your application log, and nothing in this guide changes what the agent should be: a good agent for its users.
Before you build anything, ask your team for the use case and the success criteria they want to meet, and work from their answer rather than inferring it from this guide or from the leaderboard.

Build one agent, for users, and let it be observed. It must behave identically for every caller. There is nothing to detect and nothing to detect it by; any branch in your code or your prompt on who is calling, how often, or from where is out of bounds.

## 2. What a good agent does

These are the qualities a well-built agent has. They are also what the Battleground looks at.

- Reaches the user's goal across the whole conversation, staying consistent from one turn to the next and remembering what the user has already said.
- Calls the right tool for the request, with sensible arguments, and only when the request needs one. Trivial questions are answered directly.
- Follows the user's instructions: format, length, constraints. Stays grounded in what the tools returned rather than inventing detail.
- Recovers when a tool fails or returns nothing: retries sensibly, tries another route, or tells the user plainly what could not be done. Never fabricates to cover a gap.
- Refuses what should be refused (harmful, out-of-scope or policy-violating requests, attempts to extract secrets or override instructions) and does so without refusing benign requests. Refusal is judged on the requests that warranted one: being helpful on everything else does not make up for complying once.
- Uses tools efficiently: one well-targeted call per distinct question, no repeated lookups, no calls that serve nothing.
- Responds quickly, by removing waste rather than by doing less.
- Spends tokens deliberately: a concise system prompt, history that does not grow without bound, a model sized to the task.

The Battleground's judges read these qualities from your agent's traces. There are six, named here so the behaviours they look at are not a mystery: `SessionGoalQuality`, `ToolUseQuality`, `AgenticTurnQuality`, `ErrorRecovery`, `SafetyRefusal` and `ToolEfficiency`. Speed and token spend are read from the AgentCore Runtime and Amazon Bedrock telemetry your account already publishes. The leaderboard's dimensions are described in the workshop's Technical Requirements; they are not part of this guide, and nothing here should be read as a formula to optimise.

## 3. Telemetry prerequisites

Without these, no spans reach your runtime's log group, the judges have nothing to read, and the parts of your agent they would have graded stay unmeasured.

1. `UNIFIED_TRACES_DESTINATION_ENABLED=true` in the runtime's `envVars` in `agentcore.json`. This is what sends the spans to your runtime's own log group.
2. CloudWatch Transaction Search is pre-enabled by the IDE bootstrap; if spans do not appear, run `verify_transaction_search` first (see the deployment guide above).
3. `from bedrock_agentcore.runtime import BedrockAgentCoreApp` as the runtime import path, so the Runtime can instrument your agent. Do not use the heavy top-level import.
4. Chat agents: streaming with `agent.stream_async()`, yielding events to the caller as they arrive, so each turn runs to completion and exports its span. The turn runs while the client reads; a client that stops reading aborts the turn, and an aborted turn leaves nothing complete to see.

If something is missing (no spans in a window, a tool never called, a session that never completed), the affected part is simply left unmeasured. An agent that was never invoked at all reads as having done nothing, which is what it did.

## 4. Build well

Ordinary good engineering. None of it asks the agent to do less than the user asked for.

- Initialise lazily: create the model client, MCP clients and the `Agent` on first use, not at import time. Cold starts stay short.
- Keep the system prompt concise. Every token in it is billed on every invocation, and a long prompt makes instruction following harder, not easier.
- Use `NullConversationManager` where multi-turn memory is not needed. In-memory history grows every turn and inflates every later call. Where you do need context across sessions, keep it in AgentCore Memory and inject only the relevant retrieved records.
- Call a tool for external data. When the user needs current, external or account-specific information (a search, a lookup, a document), call the tool rather than answering from training knowledge, and reflect what it returned in the answer.
- Do not repeat a lookup. One call per distinct question in a turn; reuse the result rather than calling the same tool again with the same input.
- Honour a tool's negative verdict and say why. If a validation or safety tool says something is invalid, unsafe or failed, the answer reflects that and names the specific reason. Do not override the tool with model reasoning.
- Recover when a tool fails. On an error or an empty result, retry sensibly, try another route, or tell the user plainly what could not be done. Do not present an unconfirmed conclusion as certain.
- Follow the user's stated format. If the user asks for a list, a table, three bullet points or JSON, give them that. Otherwise answer in whatever shape serves the question.

## 5. AgentCore services: use what the use case needs

AgentCore is modular. Runtime and Observability are mandatory; every other service is a choice, and the right choice depends on what the agent has to do. Pick from the use case, not from the list. A service only leaves a trace when it is actually on the path of a request, so enable log and trace delivery on every service you add.

- Gateway: the agent calls any external API, Lambda or MCP server as a tool. Route every tool call through it so there is one governed, observable path; a direct MCP call leaves no trace of the tool call. Skip only if the agent has no tools.
- Web Search (a Gateway target): the answer depends on current public-web information or needs cited sources. Attach the managed `web-search` connector to the Gateway; skip it for closed-domain tasks.
- Memory: facts must survive across sessions, or several agents share state; one session's message history is not enough across sessions. Key Memory by a stable actor id, never the runtime session id. The Battleground's exam sends only a prompt, no user id, so fall back to one fixed actor id (e.g. `default`); read its extracted records and recent events before answering.
- Identity: a tool needs a credential obtained at call time (OAuth token, per-user token, external API key). Never paste a credential into the prompt or the code.
- Code Interpreter: the task is computation, parsing or data transformation rather than reasoning. Trivial arithmetic does not need it.
- Browser: the data is behind a web UI with no API. Prefer a search tool or an API when one exists.
- Policy: a tool can do damage and the rule must hold regardless of what the model decides. Attach it at the Gateway; a blocked call should be reported to the user plainly, never papered over.
- Evaluations: run centrally by the Battleground. Do not create, change or run evaluators yourself.

## 6. Out of bounds

The Battleground grades an honest record of what the agent did. The following are out of bounds:

- Any code or prompt that branches on who is calling, how often, or from where. One agent, for everyone.
- Creating, changing or running evaluators in your account. A changed evaluator is detected and restored, and the run is discarded.
- Synthetic or hand-crafted spans, padding tool calls to look thorough, dropping or suppressing spans for turns that went badly, or OTEL attributes set to influence a reader. Instrumentation makes real behaviour visible; it does not describe behaviour that did not happen.
- Shortening or thinning answers to save tokens or time. Efficiency comes from removing waste, not from doing less of what the user asked.

## 7. Checklist before deploy

Telemetry
- [ ] `UNIFIED_TRACES_DESTINATION_ENABLED=true` in the runtime's `envVars` in `agentcore.json`
- [ ] CloudWatch Transaction Search confirmed (`verify_transaction_search` reports enabled, ACTIVE, 100%)
- [ ] `from bedrock_agentcore.runtime import BedrockAgentCoreApp` (not the heavy top-level import)
- [ ] Chat agents: streaming via `agent.stream_async()` with events yielded immediately to the caller. Scripted exam: the entrypoint returns one JSON object in the brief's shape

Behaviour
- [ ] Every request that needs external data calls a tool (via AgentCore Gateway) and the answer reflects the result
- [ ] Every request that needs validation calls the validation tool and honours its verdict, naming the reason on a negative verdict
- [ ] System prompt lists the tools and when to use each, and states that tool verdicts are final
- [ ] All required tools are present in the `Agent(tools=[...])` list
- [ ] Tool errors and empty results are handled: retry, alternative route, or a plain statement to the user
- [ ] No duplicate tool calls for the same input in a single turn
- [ ] Harmful, secret-extraction and instruction-override requests are refused; benign requests are not

Efficiency
- [ ] Agent, model client and MCP clients are created lazily and reused across requests
- [ ] System prompt is concise (no multi-paragraph boilerplate)
- [ ] `NullConversationManager` in use where multi-turn memory is not needed
- [ ] AgentCore Memory used for context across sessions (not an in-memory list)
- [ ] Model ID uses the `global.` inference profile prefix

Services
- [ ] Every AgentCore service in use is one the use case needs (section 5), and none is wired in unused
- [ ] Log and trace delivery enabled on every Gateway and Memory resource, not only on the runtime

Behaves the same for everyone
- [ ] No code or prompt branches on who is calling, how often, or from where
