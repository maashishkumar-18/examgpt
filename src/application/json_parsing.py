"""
Shared JSON-array response parsing for LLM-generated structured content.

Multiple controllers ask the LLM to return a strict JSON array (topic
extraction, quiz generation) and need identical handling of markdown-
fence-wrapped output and malformed JSON. Centralized here to avoid
re-implementing the same fence-stripping/parse logic per controller.
"""

import json
import re
from typing import Any, Dict, List, Optional


def parse_json_array_response(raw: str) -> Optional[List[Dict[str, Any]]]:
    """
    Parse an LLM response expected to be a JSON array, stripping markdown
    code fences the model may add despite instructions not to (```json
    ... ``` wrappers break json.loads outright).

    Returns None — rather than raising or returning [] — on any parse
    failure, so callers can distinguish "invalid JSON, worth retrying"
    from "validly parsed to an empty list".
    """
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None

    return parsed if isinstance(parsed, list) else None
