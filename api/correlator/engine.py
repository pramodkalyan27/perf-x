"""Core HAR correlation engine: diffing, response lookup, OAuth 2.0, overrides, AI fallback."""

import copy
import json
import logging
import re
from typing import Any
from urllib.parse import quote, urlencode

import yaml

from api.ai.provider import LLMProvider, NoOpProvider
from api.correlator.aligner import align_requests
from api.correlator.extractor_utils import (
    eval_extractor,
    flatten_json,
    verify_extractor_pair,
)
from api.correlator.har_parser import parse_har_data
from api.correlator.models import (
    AlignedPair,
    CorrelationReport,
    CorrelationRule,
    ExtractorType,
    FilterConfig,
    ManualOverrideConfig,
    OAuthFlowSection,
    ParsedHeader,
    ParsedRequest,
    SourceLocation,
    SubstitutedRequest,
    TargetUsage,
    UncorrelatedValue,
)

logger = logging.getLogger(__name__)

# Transport/client headers that vary naturally per browser/run and should not be correlated
_VOLATILE_HEADERS = {
    "host",
    "connection",
    "content-length",
    "user-agent",
    "accept",
    "accept-encoding",
    "accept-language",
    "cache-control",
    "pragma",
    "upgrade-insecure-requests",
    "origin",
    "referer",
    "date",
    "cookie",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "sec-fetch-user",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
}

_SENSITIVE_CREDENTIAL_FIELDS = {"username", "user", "email", "password", "pass", "passwd"}


def _sanitize_var_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"var_{cleaned}"
    return cleaned


def _make_request_label(req: ParsedRequest) -> str:
    return f"{req.method} {req.normalized_path}"


def _extract_bearer_token(value: str) -> tuple[bool, str]:
    if value.lower().startswith("bearer "):
        return True, value[7:].strip()
    return False, value


def _diff_aligned_pair(
    pair: AlignedPair,
    ignore_fields: set[str],
    ignore_values: set[str],
) -> list[tuple[str, str, str, str]]:
    """Return diffs as (location, field_name, val1, val2) for one aligned pair."""
    r1, r2 = pair.req1, pair.req2
    diffs: list[tuple[str, str, str, str]] = []

    def _should_skip(field_name: str, v1: str, v2: str) -> bool:
        if v1 == v2:
            return True
        if not v1 and not v2:
            return True
        if field_name.lower() in ignore_fields:
            return True
        return bool(v1 in ignore_values or v2 in ignore_values)

    # 1. URL path segments
    segs1 = [s for s in r1.path.split("/") if s]
    segs2 = [s for s in r2.path.split("/") if s]
    if len(segs1) == len(segs2):
        for idx, (s1, s2) in enumerate(zip(segs1, segs2, strict=True)):
            fname = f"path_seg_{idx}"
            if not _should_skip(fname, s1, s2):
                prev_seg = segs1[idx - 1] if idx > 0 else "path"
                diffs.append(("path", f"{prev_seg}_id", s1, s2))

    # 2. Query parameters
    for key, vals1 in r1.query_params.items():
        vals2 = r2.query_params.get(key, [])
        if vals1 and vals2 and not _should_skip(key, vals1[0], vals2[0]):
            diffs.append(("query", key, vals1[0], vals2[0]))

    # 3. Headers (Authorization, CSRF, custom auth headers)
    hmap1 = {h.name.lower(): (h.name, h.value) for h in r1.headers}
    hmap2 = {h.name.lower(): (h.name, h.value) for h in r2.headers}
    for lname, (orig_name, val1) in hmap1.items():
        if lname in _VOLATILE_HEADERS or lname.startswith("sec-"):
            continue
        if lname in hmap2:
            val2 = hmap2[lname][1]
            if lname == "authorization":
                is_b1, tok1 = _extract_bearer_token(val1)
                is_b2, tok2 = _extract_bearer_token(val2)
                if is_b1 and is_b2 and not _should_skip("authorization", tok1, tok2):
                    diffs.append(("header", "Authorization", tok1, tok2))
                    continue
            if not _should_skip(orig_name, val1, val2):
                diffs.append(("header", orig_name, val1, val2))

    # 4. Cookies
    for ck_name, ck_val1 in r1.cookies.items():
        if ck_name in r2.cookies:
            ck_val2 = r2.cookies[ck_name]
            if not _should_skip(ck_name, ck_val1, ck_val2):
                diffs.append(("cookie", ck_name, ck_val1, ck_val2))

    # 5. Form body
    for f_name, f_val1 in r1.form_params.items():
        if f_name in r2.form_params:
            f_val2 = r2.form_params[f_name]
            if not _should_skip(f_name, f_val1, f_val2):
                diffs.append(("form_body", f_name, f_val1, f_val2))

    # 6. JSON body
    if r1.json_body is not None and r2.json_body is not None:
        flat1 = dict(flatten_json(r1.json_body))
        flat2 = dict(flatten_json(r2.json_body))
        for jpath, jval1 in flat1.items():
            if jpath in flat2:
                jval2 = flat2[jpath]
                leaf_name = jpath.rsplit(".", 1)[-1].split("[")[0]
                if not _should_skip(jpath, jval1, jval2) and not _should_skip(
                    leaf_name, jval1, jval2
                ):
                    diffs.append(("json_body", jpath, jval1, jval2))

    return diffs


def _build_html_text_extractor(
    body1: str, body2: str, v1: str, v2: str, field_hint: str
) -> tuple[ExtractorType, str, str | None, str | None] | None:
    """Find a clean Boundary or Regex extractor in HTML/text responses."""
    idx1 = body1.find(v1)
    idx2 = body2.find(v2)
    if idx1 == -1 or idx2 == -1:
        return None

    # Take up to 40 chars left and 25 chars right and find longest common prefix/suffix
    raw_left1 = body1[max(0, idx1 - 40) : idx1]
    raw_left2 = body2[max(0, idx2 - 40) : idx2]
    # Common suffix of left context
    common_left = ""
    for c1, c2 in zip(reversed(raw_left1), reversed(raw_left2), strict=False):
        if c1 == c2:
            common_left = c1 + common_left
        else:
            break

    raw_right1 = body1[idx1 + len(v1) : idx1 + len(v1) + 25]
    raw_right2 = body2[idx2 + len(v2) : idx2 + len(v2) + 25]
    common_right = ""
    for c1, c2 in zip(raw_right1, raw_right2, strict=False):
        if c1 == c2:
            common_right += c1
        else:
            break

    # Trim common_left to a clean boundary start (e.g. quote, tag, =, space)
    if len(common_left) >= 3 and len(common_right) >= 1:
        # Prefer BoundaryExtractor when boundaries are clean and concise
        lb = common_left[-28:]
        rb = common_right[:12]
        if "\n" not in lb and "\r" not in lb and "\n" not in rb and "\r" not in rb:
            return (ExtractorType.BOUNDARY, f"{lb}(.*?){rb}", lb, rb)

    # Fallback to a regex with escaped short context
    if len(common_left) >= 2 and len(common_right) >= 1:
        regex = f"{re.escape(common_left[-20:])}(.+?){re.escape(common_right[:8])}"
        return (ExtractorType.REGEX, regex, None, None)

    # Named attribute fallback e.g. name="csrf_token" value="..."
    attr_pat = re.compile(
        rf"{re.escape(field_hint)}[^>]{{0,60}}value=[\"']({re.escape(v1)})[\"']",
        flags=re.IGNORECASE,
    )
    if attr_pat.search(body1):
        regex = rf"{re.escape(field_hint)}[^>]{{0,60}}value=[\"']([^\"']+)[\"']"
        return (ExtractorType.REGEX, regex, None, None)

    return None


def _find_earliest_source(
    pairs: list[AlignedPair],
    target_idx: int,
    field_hint: str,
    v1: str,
    v2: str,
) -> tuple[int, SourceLocation, ExtractorType, str, str | None, str | None] | None:
    """Search pairs[0..target_idx-1] for the earliest response containing both v1 and v2."""
    for src_idx in range(target_idx):
        src_pair = pairs[src_idx]
        s1, s2 = src_pair.req1, src_pair.req2

        # 1. JSON response body
        if s1.response_body and s2.response_body:
            try:
                j1 = json.loads(s1.response_body)
                j2 = json.loads(s2.response_body)
                flat1 = flatten_json(j1)
                flat2_dict = dict(flatten_json(j2))
                for jpath, jval1 in flat1:
                    if (
                        jval1 == v1
                        and flat2_dict.get(jpath) == v2
                        and verify_extractor_pair(
                            s1, s2, v1, v2, SourceLocation.BODY, ExtractorType.JSON, jpath
                        )
                    ):
                        return (src_idx, SourceLocation.BODY, ExtractorType.JSON, jpath, None, None)
            except json.JSONDecodeError:
                pass

        # 2. Set-Cookie headers
        for ck_name, ck_val1 in s1.response_cookies.items():
            if ck_val1 == v1 and s2.response_cookies.get(ck_name) == v2:
                regex = rf"(?i)^Set-Cookie:\s*{re.escape(ck_name)}=([^;\r\n]+)"
                if verify_extractor_pair(
                    s1, s2, v1, v2, SourceLocation.HEADERS, ExtractorType.REGEX, regex
                ):
                    return (src_idx, SourceLocation.HEADERS, ExtractorType.REGEX, regex, None, None)

        # 3. Redirect Location URL / query parameter
        if s1.redirect_url and s2.redirect_url and v1 in s1.redirect_url and v2 in s2.redirect_url:
            clean_field = field_hint.rsplit(".", 1)[-1]
            q_regex = rf"[?&]{re.escape(clean_field)}=([^&\r\n#]+)"
            if verify_extractor_pair(
                s1, s2, v1, v2, SourceLocation.URL, ExtractorType.REGEX, q_regex
            ):
                return (src_idx, SourceLocation.URL, ExtractorType.REGEX, q_regex, None, None)
            # Generic boundary on redirect URL
            res = _build_html_text_extractor(s1.redirect_url, s2.redirect_url, v1, v2, clean_field)
            if res:
                ext_type, expr, lb, rb = res
                if verify_extractor_pair(
                    s1, s2, v1, v2, SourceLocation.URL, ext_type, expr, lb, rb
                ):
                    return (src_idx, SourceLocation.URL, ext_type, expr, lb, rb)

        # 4. Response headers (e.g. X-CSRF-Token, Location, custom headers)
        for h1 in s1.response_headers:
            if h1.name.lower() == "set-cookie":
                continue
            if v1 in h1.value:
                for h2 in s2.response_headers:
                    if h2.name.lower() == h1.name.lower() and v2 in h2.value:
                        if h1.value == v1 and h2.value == v2:
                            regex = rf"(?i)^{re.escape(h1.name)}:\s*(.+?)$"
                        else:
                            regex = rf"(?i)^{re.escape(h1.name)}:.*?([A-Za-z0-9._-]+)"
                        if verify_extractor_pair(
                            s1, s2, v1, v2, SourceLocation.HEADERS, ExtractorType.REGEX, regex
                        ):
                            return (
                                src_idx,
                                SourceLocation.HEADERS,
                                ExtractorType.REGEX,
                                regex,
                                None,
                                None,
                            )

        # 5. HTML / Text response body
        if s1.response_body and s2.response_body and v1 in s1.response_body and v2 in s2.response_body:
            clean_field = field_hint.rsplit(".", 1)[-1]
            res = _build_html_text_extractor(s1.response_body, s2.response_body, v1, v2, clean_field)
            if res:
                ext_type, expr, lb, rb = res
                if verify_extractor_pair(
                    s1, s2, v1, v2, SourceLocation.BODY, ext_type, expr, lb, rb
                ):
                    return (src_idx, SourceLocation.BODY, ext_type, expr, lb, rb)

    return None


def _detect_oauth_flow(pairs: list[AlignedPair]) -> tuple[OAuthFlowSection, list[CorrelationRule]]:
    """Detect OAuth 2.0 token responses and create reusable extraction rules."""
    oauth_rules: list[CorrelationRule] = []
    for idx, pair in enumerate(pairs):
        r1, r2 = pair.req1, pair.req2
        if not r1.response_body:
            continue
        try:
            j1 = json.loads(r1.response_body)
        except json.JSONDecodeError:
            continue
        if not isinstance(j1, dict) or "access_token" not in j1:
            continue

        try:
            j2 = json.loads(r2.response_body) if r2.response_body else {}
        except json.JSONDecodeError:
            j2 = {}
        if not isinstance(j2, dict) or "access_token" not in j2:
            continue

        grant_type = r1.form_params.get("grant_type") or (
            r1.json_body.get("grant_type") if isinstance(r1.json_body, dict) else None
        )
        extracted_vars: list[str] = []
        for token_key in ("access_token", "refresh_token", "expires_in"):
            if token_key in j1 and token_key in j2:
                extracted_vars.append(token_key)
                oauth_rules.append(
                    CorrelationRule(
                        variable_name=token_key,
                        source_request_index=idx,
                        source_request_name=_make_request_label(r1),
                        source_location=SourceLocation.BODY,
                        extractor_type=ExtractorType.JSON,
                        expression=f"$.{token_key}",
                        is_oauth=True,
                    )
                )

        section = OAuthFlowSection(
            detected=True,
            token_request_index=idx,
            token_request_name=_make_request_label(r1),
            token_url=r1.url,
            grant_type=str(grant_type) if grant_type else None,
            extracted_variables=extracted_vars,
        )
        return section, oauth_rules

    return OAuthFlowSection(detected=False), []


def _ask_ai_for_candidate(
    llm: LLMProvider,
    pairs: list[AlignedPair],
    target_idx: int,
    field_name: str,
    v1: str,
    v2: str,
) -> tuple[int, SourceLocation, ExtractorType, str, str | None, str | None] | None:
    """Query LLM for a correlation candidate and verify it against both HARs."""
    if not llm.is_enabled or target_idx <= 0:
        return None

    context_items = []
    for i in range(target_idx):
        r1 = pairs[i].req1
        snippet = (r1.response_body or "")[:600]
        hdrs = "; ".join(f"{h.name}={h.value}" for h in r1.response_headers[:10])
        context_items.append(
            f"[{i}] {r1.method} {r1.path} status={r1.response_status} headers=({hdrs}) body={snippet}"
        )

    system_prompt = (
        "You are a JMeter correlation expert. Given prior HTTP responses and a dynamic value pair "
        "(har1_value, har2_value), reply ONLY with JSON: "
        '{"source_request_index": int, "source_location": "body|headers|url", '
        '"extractor_type": "json|regex|boundary", "expression": str, '
        '"left_boundary": str|null, "right_boundary": str|null}.'
    )
    user_prompt = (
        f"Field: {field_name}\n"
        f"HAR1 value: {v1}\nHAR2 value: {v2}\n"
        f"Prior responses:\n" + "\n".join(context_items)
    )
    try:
        raw = llm.complete(system_prompt, user_prompt)
        match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not match:
            return None
        candidate = json.loads(match.group(0))
        src_idx = int(candidate["source_request_index"])
        if not (0 <= src_idx < target_idx):
            return None
        loc = SourceLocation(candidate["source_location"])
        ext = ExtractorType(candidate["extractor_type"])
        expr = str(candidate.get("expression", ""))
        lb = candidate.get("left_boundary")
        rb = candidate.get("right_boundary")
        src_pair = pairs[src_idx]
        if verify_extractor_pair(
            src_pair.req1, src_pair.req2, v1, v2, loc, ext, expr, lb, rb
        ):
            return (src_idx, loc, ext, expr, lb, rb)
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI fallback candidate rejected due to error: %s", exc)
    return None


def _replace_in_json(obj: Any, target_val: str, replacement: str) -> Any:
    if isinstance(obj, dict):
        return {k: _replace_in_json(v, target_val, replacement) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_replace_in_json(v, target_val, replacement) for v in obj]
    if obj is not None and str(obj) == target_val:
        return replacement
    return obj


def _build_substituted_requests(
    pairs: list[AlignedPair],
    rules: list[CorrelationRule],
    oauth_section: OAuthFlowSection,
) -> list[SubstitutedRequest]:
    """Produce request models with dynamic values replaced by ${var}."""
    subs: list[SubstitutedRequest] = []
    # Map request_index -> list of (rule, TargetUsage)
    usages_by_req: dict[int, list[tuple[CorrelationRule, TargetUsage]]] = {}
    for rule in rules:
        for usage in rule.usages:
            usages_by_req.setdefault(usage.request_index, []).append((rule, usage))

    for idx, pair in enumerate(pairs):
        r1 = pair.req1
        path = r1.path
        query_params = copy.deepcopy(r1.query_params)
        headers = [ParsedHeader(name=h.name, value=h.value) for h in r1.headers]
        cookies = copy.deepcopy(r1.cookies)
        form_params = copy.deepcopy(r1.form_params)
        json_body = copy.deepcopy(r1.json_body)
        body_text = r1.body_text

        for rule, usage in usages_by_req.get(idx, []):
            var_ref = f"${{{rule.variable_name}}}"
            val = usage.sample_value_har1
            if usage.location == "path":
                segs = [var_ref if s == val else s for s in path.strip("/").split("/") if s]
                path = "/" + "/".join(segs)
            elif usage.location == "query":
                if usage.field_name in query_params:
                    query_params[usage.field_name] = [
                        var_ref if v == val else v for v in query_params[usage.field_name]
                    ]
            elif usage.location == "header":
                for hdr in headers:
                    if hdr.name.lower() == usage.field_name.lower():
                        hdr.value = hdr.value.replace(val, var_ref)
            elif usage.location == "cookie":
                if cookies.get(usage.field_name) == val:
                    cookies[usage.field_name] = var_ref
            elif usage.location == "form_body":
                if form_params.get(usage.field_name) == val:
                    form_params[usage.field_name] = var_ref
            elif usage.location == "json_body" and json_body is not None:
                json_body = _replace_in_json(json_body, val, var_ref)

        if form_params:
            # Keep ${var} unencoded for readability in JMeter params
            body_text = "&".join(
                f"{quote(k)}={v if v.startswith('${') else quote(v)}"
                for k, v in form_params.items()
            )
        elif json_body is not None:
            body_text = json.dumps(json_body)

        query_str = ""
        if query_params:
            parts = []
            for k, vals in query_params.items():
                for v in vals:
                    parts.append(f"{quote(k)}={v if v.startswith('${') else quote(v)}")
            query_str = "?" + "&".join(parts)
        port_part = f":{r1.port}" if r1.port else ""
        rebuilt_url = f"{r1.scheme}://{r1.host}{port_part}{path}{query_str}"

        # Normalize header Cookie string if cookies were substituted
        if cookies:
            cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
            for hdr in headers:
                if hdr.name.lower() == "cookie":
                    hdr.value = cookie_str

        # Keep valid urlencode import used if needed
        _ = urlencode

        subs.append(
            SubstitutedRequest(
                index=idx,
                name=_make_request_label(r1),
                method=r1.method,
                url=rebuilt_url,
                scheme=r1.scheme,
                host=r1.host,
                port=r1.port,
                path=path,
                query_params=query_params,
                headers=headers,
                cookies=cookies,
                body_text=body_text,
                body_mime_type=r1.body_mime_type,
                form_params=form_params,
                json_body=json_body,
                page_ref=r1.page_ref,
                page_title=r1.page_title,
                response_status=r1.response_status,
                response_body=r1.response_body,
                response_mime_type=r1.response_mime_type,
                is_oauth_token_request=(
                    oauth_section.detected and oauth_section.token_request_index == idx
                ),
            )
        )
    return subs


def load_overrides_yaml(yaml_text: str | bytes | None) -> ManualOverrideConfig:
    """Parse manual override rules from YAML text."""
    if not yaml_text:
        return ManualOverrideConfig()
    data = yaml.safe_load(yaml_text) or {}
    return ManualOverrideConfig.model_validate(data)


def correlate_hars(
    har1_data: dict[str, Any],
    har2_data: dict[str, Any],
    filter_config: FilterConfig | None = None,
    overrides: ManualOverrideConfig | None = None,
    llm_provider: LLMProvider | None = None,
    ai_fallback_enabled: bool = False,
) -> CorrelationReport:
    """Run full HAR parsing, alignment, dynamic diffing, correlation, and substitution."""
    ov = overrides or ManualOverrideConfig()
    llm = llm_provider or NoOpProvider()

    parsed1 = parse_har_data(har1_data, filter_config=filter_config)
    parsed2 = parse_har_data(har2_data, filter_config=filter_config)
    aligned = align_requests(parsed1.requests, parsed2.requests)

    warnings: list[str] = []
    if len(parsed1.requests) != len(aligned) or len(parsed2.requests) != len(aligned):
        warnings.append(
            f"HAR alignment dropped unmatched requests: HAR1={len(parsed1.requests)}, "
            f"HAR2={len(parsed2.requests)}, aligned={len(aligned)}"
        )

    oauth_section, oauth_rules = _detect_oauth_flow(aligned)

    # Keyed by (source_idx, location, extractor_type, expression) to reuse variables
    rule_index: dict[tuple[int, SourceLocation, ExtractorType, str], CorrelationRule] = {}
    used_var_names: set[str] = set()

    for rule in oauth_rules:
        key = (rule.source_request_index, rule.source_location, rule.extractor_type, rule.expression)
        rule_index[key] = rule
        used_var_names.add(rule.variable_name)

    # Apply manual extra_rules first
    for extra in ov.extra_rules:
        src_idx = extra.source_request_index
        if src_idx is None and extra.source_url_pattern:
            pat = re.compile(extra.source_url_pattern)
            for idx, pair in enumerate(aligned):
                if pat.search(pair.req1.url):
                    src_idx = idx
                    break
        if src_idx is None or not (0 <= src_idx < len(aligned)):
            warnings.append(f"Manual rule '{extra.variable_name}' could not resolve source request.")
            continue
        src_pair = aligned[src_idx]
        v1 = eval_extractor(
            src_pair.req1,
            extra.source_location,
            extra.extractor_type,
            extra.expression,
            extra.left_boundary,
            extra.right_boundary,
            extra.match_number,
        )
        v2 = eval_extractor(
            src_pair.req2,
            extra.source_location,
            extra.extractor_type,
            extra.expression,
            extra.left_boundary,
            extra.right_boundary,
            extra.match_number,
        )
        rule = CorrelationRule(
            variable_name=extra.variable_name,
            source_request_index=src_idx,
            source_request_name=_make_request_label(src_pair.req1),
            source_location=extra.source_location,
            extractor_type=extra.extractor_type,
            expression=extra.expression,
            left_boundary=extra.left_boundary,
            right_boundary=extra.right_boundary,
            match_number=extra.match_number,
            default_value=extra.default_value or f"{extra.variable_name}_NotFound",
        )
        key = (src_idx, extra.source_location, extra.extractor_type, extra.expression)
        rule_index[key] = rule
        used_var_names.add(rule.variable_name)
        if v1 is None or v2 is None:
            warnings.append(
                f"Manual rule '{extra.variable_name}' did not extract values from both HARs."
            )

    ignore_fields = {f.lower() for f in ov.ignore_fields}
    ignore_values = set(ov.ignore_values)
    uncorrelated: list[UncorrelatedValue] = []

    def _allocate_var_name(field_name: str, is_oauth_bearer: bool = False) -> str:
        if is_oauth_bearer and "access_token" in used_var_names:
            return "access_token"
        base = _sanitize_var_name(field_name.rsplit(".", 1)[-1])
        candidate = base
        counter = 2
        while candidate in used_var_names:
            candidate = f"{base}_{counter}"
            counter += 1
        used_var_names.add(candidate)
        return candidate

    for target_idx, pair in enumerate(aligned):
        diffs = _diff_aligned_pair(pair, ignore_fields, ignore_values)
        for loc, field_name, v1, v2 in diffs:
            # Skip credential inputs here (handled by JMX CSV parameterization in Phase 2)
            leaf_lower = field_name.rsplit(".", 1)[-1].lower()
            if leaf_lower in _SENSITIVE_CREDENTIAL_FIELDS:
                continue

            # Check if an existing rule (e.g., OAuth access_token or manual rule) already produces v1 & v2
            matched_existing: CorrelationRule | None = None
            for existing_rule in rule_index.values():
                if existing_rule.source_request_index >= target_idx:
                    continue
                src_p = aligned[existing_rule.source_request_index]
                if verify_extractor_pair(
                    src_p.req1,
                    src_p.req2,
                    v1,
                    v2,
                    existing_rule.source_location,
                    existing_rule.extractor_type,
                    existing_rule.expression,
                    existing_rule.left_boundary,
                    existing_rule.right_boundary,
                    existing_rule.match_number,
                ):
                    matched_existing = existing_rule
                    break

            if matched_existing is not None:
                matched_existing.usages.append(
                    TargetUsage(
                        request_index=target_idx,
                        request_name=_make_request_label(pair.req1),
                        location=loc,
                        field_name=field_name,
                        sample_value_har1=v1,
                        sample_value_har2=v2,
                    )
                )
                continue

            found = _find_earliest_source(aligned, target_idx, field_name, v1, v2)
            ai_used = False
            if found is None and ai_fallback_enabled:
                found = _ask_ai_for_candidate(llm, aligned, target_idx, field_name, v1, v2)
                ai_used = found is not None

            if found is None:
                uncorrelated.append(
                    UncorrelatedValue(
                        request_index=target_idx,
                        request_name=_make_request_label(pair.req1),
                        location=loc,
                        field_name=field_name,
                        value_har1=v1,
                        value_har2=v2,
                    )
                )
                continue

            src_idx, src_loc, ext_type, expr, lb, rb = found
            key = (src_idx, src_loc, ext_type, expr)
            if key not in rule_index:
                var_name = _allocate_var_name(field_name)
                rule_index[key] = CorrelationRule(
                    variable_name=var_name,
                    source_request_index=src_idx,
                    source_request_name=_make_request_label(aligned[src_idx].req1),
                    source_location=src_loc,
                    extractor_type=ext_type,
                    expression=expr,
                    left_boundary=lb,
                    right_boundary=rb,
                    ai_assisted=ai_used,
                )

            rule_index[key].usages.append(
                TargetUsage(
                    request_index=target_idx,
                    request_name=_make_request_label(pair.req1),
                    location=loc,
                    field_name=field_name,
                    sample_value_har1=v1,
                    sample_value_har2=v2,
                )
            )

    rules = sorted(rule_index.values(), key=lambda r: (r.source_request_index, r.variable_name))
    substituted = _build_substituted_requests(aligned, rules, oauth_section)

    return CorrelationReport(
        har1_total_entries=parsed1.total_entries,
        har2_total_entries=parsed2.total_entries,
        har1_filtered_out=parsed1.filtered_out_count,
        har2_filtered_out=parsed2.filtered_out_count,
        aligned_request_count=len(aligned),
        rules=rules,
        oauth_flow=oauth_section,
        uncorrelated_values=uncorrelated,
        substituted_requests=substituted,
        warnings=warnings,
    )
