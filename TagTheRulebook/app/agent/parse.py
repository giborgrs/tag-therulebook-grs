from typing import Optional

from pydantic import BaseModel, Field, ValidationError


class RequestContext(BaseModel):
    heading_path: list[str] = Field(default_factory=list)
    prev_unit_id: Optional[str] = None


class TagRequest(BaseModel):
    """One Tag the Rulebook batch request: one CFR section to classify against one pack."""

    task: str
    request_id: str
    pack_id: str
    doc_id: str
    unit_id: str
    text: str
    context: RequestContext = Field(default_factory=RequestContext)


def parse_payload(payload: dict) -> TagRequest:
    """Parse the batch request object. There is no `prompt` field on this exam."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    try:
        return TagRequest.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid Tag the Rulebook request: {exc}") from exc
