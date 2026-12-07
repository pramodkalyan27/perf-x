"""HAR 1.2 parser and configurable static/tracking traffic filter."""

import json
import re
from collections import Counter
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from api.correlator.models import (
    FilterConfig,
    ParsedHarResult,
    ParsedHeader,
    ParsedRequest,
)

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_INT_RE = re.compile(r"^\d+$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]{8,}$")
_TOKEN_SEG_RE = re.compile(r"^[A-Za-z0-9_-]{16,}$")

_STATIC_MIME_PREFIXES = (
    "image/",
    "text/css",
    "font/",
    "application/font",
    "application/x-font",
    "audio/",
    "video/",
    "text/javascript",
    "application/javascript",
    "application/x-javascript",
)


def normalize_url_path(path: str) -> str:
    """Replace dynamic-looking URL path segments with '{id}' for alignment."""
    if not path or path == "/":
        return "/"
    segments = path.split("/")
    normalized: list[str] = []
    for seg in segments:
        if not seg:
            normalized.append(seg)
        elif (
            _UUID_RE.match(seg)
            or _INT_RE.match(seg)
            or _HEX_RE.match(seg)
            or (_TOKEN_SEG_RE.match(seg) and any(c.isdigit() for c in seg))
        ):
            normalized.append("{id}")
        else:
            normalized.append(seg)
    return "/".join(normalized)


def _host_matches(host: str, patterns: list[str]) -> bool:
    host_l = host.lower()
    for pat in patterns:
        pat_l = pat.lower().strip()
        if not pat_l:
            continue
        if host_l == pat_l or host_l.endswith(f".{pat_l}"):
            return True
    return False


def _extract_extension(path: str) -> str:
    last = path.rsplit("/", 1)[-1]
    if "." not in last:
        return ""
    return f".{last.rsplit('.', 1)[-1].lower()}"


def _parse_cookie_header(cookie_value: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in cookie_value.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = unquote(v.strip())
    return cookies


def _parse_set_cookie_headers(headers: list[ParsedHeader]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for hdr in headers:
        if hdr.name.lower() == "set-cookie":
            first_pair = hdr.value.split(";", 1)[0].strip()
            if "=" in first_pair:
                k, v = first_pair.split("=", 1)
                cookies[k.strip()] = v.strip()
    return cookies


def _infer_resource_type(
    entry: dict[str, Any],
    path: str,
    headers: list[ParsedHeader],
    response_mime: str,
) -> str:
    raw_type = (entry.get("_resourceType") or "").strip().lower()
    if raw_type:
        return raw_type

    ext = _extract_extension(path)
    if ext in {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".avif"}:
        return "image"
    if ext in {".css", ".scss"}:
        return "stylesheet"
    if ext in {".js", ".mjs"}:
        return "script"
    if ext in {".woff", ".woff2", ".ttf", ".eot", ".otf"}:
        return "font"

    header_map = {h.name.lower(): h.value.lower() for h in headers}
    if header_map.get("x-requested-with") == "xmlhttprequest":
        return "xhr"
    if "application/json" in response_mime or "application/json" in header_map.get("accept", ""):
        return "fetch"
    if "text/html" in response_mime or "text/html" in header_map.get("accept", ""):
        return "document"
    return "other"


def _should_filter(
    host: str,
    path: str,
    resource_type: str,
    response_mime: str,
    cfg: FilterConfig,
) -> str | None:
    if cfg.include_domains and not _host_matches(host, cfg.include_domains):
        return "not_in_include_domains"
    if _host_matches(host, cfg.exclude_domains):
        return "excluded_domain"

    ext = _extract_extension(path)
    if ext and ext in {e.lower() for e in cfg.exclude_extensions}:
        return "excluded_extension"

    if resource_type not in set(cfg.keep_resource_types):
        return f"excluded_resource_type:{resource_type}"

    mime_l = response_mime.lower().split(";")[0].strip()
    if mime_l and mime_l.startswith(_STATIC_MIME_PREFIXES):
        return "excluded_mime_type"

    return None


def parse_har_data(
    har_data: dict[str, Any],
    filter_config: FilterConfig | None = None,
) -> ParsedHarResult:
    """Parse a HAR 1.2 dictionary and filter out static/tracking requests."""
    cfg = filter_config or FilterConfig()
    log = har_data.get("log")
    if not isinstance(log, dict):
        raise ValueError("Invalid HAR 1.2 payload: missing 'log' object")

    pages = {
        p["id"]: p.get("title", p["id"])
        for p in log.get("pages", [])
        if isinstance(p, dict) and "id" in p
    }
    entries = log.get("entries", [])
    if not isinstance(entries, list):
        raise ValueError("Invalid HAR 1.2 payload: 'log.entries' must be a list")

    requests: list[ParsedRequest] = []
    reasons: Counter[str] = Counter()

    for entry in entries:
        req = entry.get("request", {})
        resp = entry.get("response", {})
        url = req.get("url", "")
        method = (req.get("method") or "GET").upper()
        if not url:
            reasons["missing_url"] += 1
            continue

        split = urlsplit(url)
        if split.scheme not in ("http", "https"):
            reasons["non_http_scheme"] += 1
            continue

        host = split.hostname or ""
        port = split.port
        path = split.path or "/"

        req_headers = [
            ParsedHeader(name=h.get("name", ""), value=h.get("value", ""))
            for h in req.get("headers", [])
            if isinstance(h, dict) and h.get("name")
        ]
        resp_headers = [
            ParsedHeader(name=h.get("name", ""), value=h.get("value", ""))
            for h in resp.get("headers", [])
            if isinstance(h, dict) and h.get("name")
        ]

        content = resp.get("content") or {}
        resp_mime = (content.get("mimeType") or "").strip()
        resource_type = _infer_resource_type(entry, path, req_headers, resp_mime)

        filter_reason = _should_filter(host, path, resource_type, resp_mime, cfg)
        if filter_reason:
            reasons[filter_reason] += 1
            continue

        query_params: dict[str, list[str]] = {}
        if req.get("queryString"):
            for qp in req["queryString"]:
                name = qp.get("name", "")
                if name:
                    query_params.setdefault(name, []).append(qp.get("value", ""))
        elif split.query:
            query_params = parse_qs(split.query, keep_blank_values=True)

        cookies: dict[str, str] = {}
        for ck in req.get("cookies", []):
            if ck.get("name"):
                cookies[ck["name"]] = ck.get("value", "")
        if not cookies:
            for hdr in req_headers:
                if hdr.name.lower() == "cookie":
                    cookies.update(_parse_cookie_header(hdr.value))

        post_data = req.get("postData") or {}
        body_mime = (post_data.get("mimeType") or "").strip()
        body_text = post_data.get("text") or ""
        form_params: dict[str, str] = {}
        if post_data.get("params"):
            for p in post_data["params"]:
                if p.get("name"):
                    form_params[p["name"]] = p.get("value", "")
            if not body_text and form_params:
                body_text = "&".join(f"{k}={v}" for k, v in form_params.items())
        elif "application/x-www-form-urlencoded" in body_mime.lower() and body_text:
            parsed_form = parse_qs(body_text, keep_blank_values=True)
            form_params = {k: v[0] if v else "" for k, v in parsed_form.items()}

        json_body: Any = None
        if body_text and ("json" in body_mime.lower() or body_text.lstrip().startswith(("{", "["))):
            try:
                json_body = json.loads(body_text)
            except json.JSONDecodeError:
                json_body = None

        resp_cookies: dict[str, str] = {}
        for ck in resp.get("cookies", []):
            if ck.get("name"):
                resp_cookies[ck["name"]] = ck.get("value", "")
        resp_cookies.update(_parse_set_cookie_headers(resp_headers))

        redirect_url = resp.get("redirectURL") or ""
        if not redirect_url:
            for hdr in resp_headers:
                if hdr.name.lower() == "location":
                    redirect_url = hdr.value
                    break

        page_ref = entry.get("pageref")
        page_title = pages.get(page_ref) if page_ref else None

        requests.append(
            ParsedRequest(
                index=len(requests),
                method=method,
                url=url,
                scheme=split.scheme,
                host=host,
                port=port,
                path=path,
                normalized_path=normalize_url_path(path),
                query_params=query_params,
                headers=req_headers,
                cookies=cookies,
                body_text=body_text,
                body_mime_type=body_mime,
                form_params=form_params,
                json_body=json_body,
                page_ref=page_ref,
                page_title=page_title,
                resource_type=resource_type,
                started_date_time=entry.get("startedDateTime", ""),
                response_status=int(resp.get("status") or 200),
                response_headers=resp_headers,
                response_cookies=resp_cookies,
                response_body=content.get("text") or "",
                response_mime_type=resp_mime,
                redirect_url=redirect_url,
            )
        )

    total = len(entries)
    filtered_out = total - len(requests)
    return ParsedHarResult(
        requests=requests,
        total_entries=total,
        filtered_out_count=filtered_out,
        filtered_reasons=dict(reasons),
    )


def parse_har_json(raw_json: str | bytes, filter_config: FilterConfig | None = None) -> ParsedHarResult:
    """Parse HAR 1.2 from raw JSON string or bytes."""
    data = json.loads(raw_json)
    return parse_har_data(data, filter_config=filter_config)
