"""Promptfoo custom provider: bridges Promptfoo -> the agent's entrypoint handler.

Configured in promptfooconfig.yaml as `file://promptfoo_provider.py`.
"""

import asyncio
import json
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "app" / "agent"
sys.path.insert(0, str(AGENT_DIR))

import main  # noqa: E402


def _invoke(request: dict) -> dict:
    handler = main.app.handlers["main"]
    return asyncio.run(handler(request, None))


def call_api(prompt: str, options: dict, context: dict) -> dict:
    try:
        request = json.loads(prompt)
    except json.JSONDecodeError as exc:
        return {"error": f"prompt is not a valid JSON request: {exc}"}

    try:
        result = _invoke(request)
    except Exception as exc:  # surface the failure to Promptfoo rather than swallowing it
        return {"error": f"invoke failed: {exc!r}"}

    return {"output": json.dumps(result)}
