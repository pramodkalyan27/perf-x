"""Programmatic extractor evaluation and verification against HAR responses."""

import json
import re
from typing import Any

from api.correlator.models import ExtractorType, ParsedRequest, SourceLocation


def flatten_json(data: Any, prefix: str = "$") -> list[tuple[str, str]]:
    """Flatten JSON object/array into (jsonpath, string_value) pairs."""
    items: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for key, val in data.items():
            safe_key = key if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(key)) else f"['{key}']"
            path = f"{prefix}.{safe_key}" if safe_key[0] != "[" else f"{prefix}{safe_key}"
            items.extend(flatten_json(val, path))
    elif isinstance(data, list):
        for idx, val in enumerate(data):
            items.extend(flatten_json(val, f"{prefix}[{idx}]"))
    elif data is not None and isinstance(data, (str, int, float, bool)):
        items.append((prefix, str(data)))
    return items


def eval_jsonpath(body_text: str, expression: str) -> str | None:
    """Evaluate a simple JMeter-style JSONPath expression like $.data.token or $.items[0].id."""
    if not body_text or not expression.startswith("$"):
        return None
    try:
        data = json.loads(body_text)
    except json.JSONDecodeError:
        return None

    # Tokenize $.a.b[0]['c-d'] into steps
    cursor: Any = data
    rest = expression[1:]
    token_re = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]|\[['\"]([^'\"]+)['\"]\]")
    pos = 0
    while pos < len(rest):
        match = token_re.match(rest, pos)
        if not match:
            return None
        key_dot, idx_str, key_bracket = match.groups()
        pos = match.end()
        if key_dot is not None:
            if not isinstance(cursor, dict) or key_dot not in cursor:
                return None
            cursor = cursor[key_dot]
        elif idx_str is not None:
            idx = int(idx_str)
            if not isinstance(cursor, list) or idx >= len(cursor):
                return None
            cursor = cursor[idx]
        elif key_bracket is not None:
            if not isinstance(cursor, dict) or key_bracket not in cursor:
                return None
            cursor = cursor[key_bracket]
    if cursor is None or isinstance(cursor, (dict, list)):
        return None
    return str(cursor)


def _get_target_text(req: ParsedRequest, location: SourceLocation) -> str:
    if location == SourceLocation.BODY:
        return req.response_body or ""
    if location == SourceLocation.HEADERS:
        return "\n".join(f"{h.name}: {h.value}" for h in req.response_headers)
    if location == SourceLocation.URL:
        return req.redirect_url or req.url
    return ""


def eval_extractor(
    req: ParsedRequest,
    location: SourceLocation,
    extractor_type: ExtractorType,
    expression: str,
    left_boundary: str | None = None,
    right_boundary: str | None = None,
    match_number: int = 1,
) -> str | None:
    """Run JSON, Regex, or Boundary extraction against a ParsedRequest's response."""
    text = _get_target_text(req, location)
    if not text:
        return None

    if extractor_type == ExtractorType.JSON:
        return eval_jsonpath(text, expression)

    if extractor_type == ExtractorType.REGEX:
        try:
            matches = re.findall(expression, text, flags=re.MULTILINE)
        except re.error:
            return None
        if not matches:
            return None
        idx = max(0, match_number - 1)
        if idx >= len(matches):
            return None
        hit = matches[idx]
        if isinstance(hit, tuple):
            return hit[0] if hit else None
        return str(hit)

    if extractor_type == ExtractorType.BOUNDARY:
        lb = left_boundary or ""
        rb = right_boundary or ""
        if not lb or not rb:
            return None
        pattern = re.escape(lb) + r"(.*?)" + re.escape(rb)
        matches = re.findall(pattern, text, flags=re.DOTALL)
        if not matches:
            return None
        idx = max(0, match_number - 1)
        return str(matches[idx]) if idx < len(matches) else None

    return None


def verify_extractor_pair(
    req1: ParsedRequest,
    req2: ParsedRequest,
    expected_v1: str,
    expected_v2: str,
    location: SourceLocation,
    extractor_type: ExtractorType,
    expression: str,
    left_boundary: str | None = None,
    right_boundary: str | None = None,
    match_number: int = 1,
) -> bool:
    """Verify an extractor yields expected_v1 on req1 and expected_v2 on req2."""
    got1 = eval_extractor(
        req1, location, extractor_type, expression, left_boundary, right_boundary, match_number
    )
    got2 = eval_extractor(
        req2, location, extractor_type, expression, left_boundary, right_boundary, match_number
    )
    return got1 == expected_v1 and got2 == expected_v2
