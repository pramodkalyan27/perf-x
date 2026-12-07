"""Transaction grouping and naming helpers for JMX generation."""

import re

import yaml

from api.correlator.models import SubstitutedRequest
from api.jmx_builder.models import JmxBuildConfig, TransactionMappingRule


def load_transaction_mappings_yaml(yaml_text: str | bytes | None) -> list[TransactionMappingRule]:
    """Parse transaction grouping rules from YAML text."""
    if not yaml_text:
        return []
    raw = yaml.safe_load(yaml_text) or {}
    items = raw.get("transactions", raw) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    return [TransactionMappingRule.model_validate(item) for item in items]


def _slugify_label(text: str, max_len: int = 32) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return (cleaned or "Step")[:max_len]


def _infer_tx_label(req: SubstitutedRequest) -> str:
    if req.is_oauth_token_request or "login" in req.path.lower() or "auth" in req.path.lower():
        return "Login"
    if req.page_title:
        return _slugify_label(req.page_title, max_len=24)
    segs = [s for s in req.path.split("/") if s and not s.startswith("${")]
    if segs:
        if segs[0].lower() == "api" and len(segs) > 1:
            return _slugify_label(segs[1].title(), max_len=24)
        return _slugify_label(segs[0].title(), max_len=24)
    return "Home"


def group_requests_into_transactions(
    requests: list[SubstitutedRequest],
    config: JmxBuildConfig,
) -> list[tuple[str, list[SubstitutedRequest]]]:
    """Group samplers into ordered business transactions named T01_<Label>, T02_<Label>, ..."""
    if not requests:
        return []

    raw_groups: list[tuple[str, list[SubstitutedRequest]]] = []

    if config.transaction_mappings:
        assigned: set[int] = set()
        for rule in config.transaction_mappings:
            matched: list[SubstitutedRequest] = []
            pat = re.compile(rule.url_pattern) if rule.url_pattern else None
            for req in requests:
                if req.index in assigned:
                    continue
                if req.index in rule.request_indices or (pat and pat.search(req.url)):
                    matched.append(req)
                    assigned.add(req.index)
            if matched:
                raw_groups.append((_slugify_label(rule.transaction_name, 28), matched))
        leftover = [r for r in requests if r.index not in assigned]
        if leftover:
            raw_groups.append(("Other", leftover))
    else:
        current_key: str | None = None
        current_label: str = "Home"
        current_bucket: list[SubstitutedRequest] = []

        for req in requests:
            if config.grouping_strategy == "har_page" and req.page_ref:
                group_key = f"page:{req.page_ref}"
                label = _slugify_label(req.page_title or req.page_ref, 24)
            else:
                # Auto boundary: HAR page change, document navigation, or top-level resource change
                label = _infer_tx_label(req)
                group_key = f"page:{req.page_ref}" if req.page_ref else f"label:{label}"

            if current_key is None:
                current_key = group_key
                current_label = label
                current_bucket = [req]
            elif group_key == current_key:
                current_bucket.append(req)
            else:
                raw_groups.append((current_label, current_bucket))
                current_key = group_key
                current_label = label
                current_bucket = [req]

        if current_bucket:
            raw_groups.append((current_label, current_bucket))

    # Format continuous transaction names: T01_<Label>, T02_<Label>
    numbered: list[tuple[str, list[SubstitutedRequest]]] = []
    for idx, (label, bucket) in enumerate(raw_groups, start=1):
        clean_label = re.sub(r"^T\d+_", "", label)
        numbered.append((f"T{idx:02d}_{clean_label}", bucket))
    return numbered
