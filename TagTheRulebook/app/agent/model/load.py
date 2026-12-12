from strands.models import CacheConfig
from strands.models.bedrock import BedrockModel


def load_model() -> BedrockModel:
    """Get Bedrock model client using IAM credentials."""
    # The answer schema + system prompt (~1.6K tokens) are identical on every request, so cache them;
    # each request is a fresh one-turn conversation, so there are no messages worth caching.
    return BedrockModel(
        model_id="global.anthropic.claude-sonnet-5-5",
        cache_config=CacheConfig(tools_ttl=True, messages_ttl=False),
    )
