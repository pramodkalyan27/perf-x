"""Standardised JMeter 5.6.3 JMX XML builder."""

import copy
import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from urllib.parse import quote

from api.correlator.models import (
    CorrelationReport,
    CorrelationRule,
    ExtractorType,
    SourceLocation,
    SubstitutedRequest,
)
from api.jmx_builder.grouping import group_requests_into_transactions
from api.jmx_builder.models import (
    JmxBuildConfig,
    JmxBuildResult,
    StandardisationChange,
    StandardisationReport,
)

_CREDENTIAL_FIELDS = {"username", "user", "email", "password", "pass", "passwd"}
_COMMON_HEADER_CANDIDATES = {"accept", "accept-language", "user-agent"}
_IGNORED_RECORDER_HEADERS = {"cookie", "host", "content-length", "connection", "accept-encoding"}


def _prop(parent: ET.Element, tag: str, name: str, text: str) -> ET.Element:
    el = ET.SubElement(parent, tag, {"name": name})
    el.text = text
    return el


def _append_kv_element(
    collection: ET.Element,
    element_type: str,
    name: str,
    fields: dict[str, str],
) -> ET.Element:
    ep = ET.SubElement(collection, "elementProp", {"name": name, "elementType": element_type})
    for k, v in fields.items():
        _prop(ep, "stringProp", k, v)
    return ep


def _extract_csv_credentials(
    requests: list[SubstitutedRequest],
) -> tuple[list[SubstitutedRequest], list[str], str, list[StandardisationChange]]:
    """Detect user-specific credential fields, replace with ${col}, and build CSV content."""
    updated = [copy.deepcopy(r) for r in requests]
    observed_rows: dict[str, list[str]] = {}
    changes: list[StandardisationChange] = []

    for req in updated:
        # Form params
        for key in list(req.form_params.keys()):
            if key.lower() in _CREDENTIAL_FIELDS:
                val = req.form_params[key]
                if not val.startswith("${"):
                    col = key.lower()
                    observed_rows.setdefault(col, []).append(val)
                    req.form_params[key] = f"${{{col}}}"
                    changes.append(
                        StandardisationChange(
                            category="parameterised",
                            component=f"Request[{req.index}] {req.method} {req.path}",
                            detail=f"Replaced form field '{key}' with '${{{col}}}' via CSV Data Set",
                        )
                    )
        if req.form_params:
            req.body_text = "&".join(
                f"{quote(k)}={v if v.startswith('${') else quote(v)}"
                for k, v in req.form_params.items()
            )

        # JSON body top-level or nested keys
        if isinstance(req.json_body, dict):
            changed_json = False
            for key in list(req.json_body.keys()):
                if key.lower() in _CREDENTIAL_FIELDS and isinstance(
                    req.json_body[key], (str, int, float)
                ):
                    val = str(req.json_body[key])
                    if not val.startswith("${"):
                        col = key.lower()
                        observed_rows.setdefault(col, []).append(val)
                        req.json_body[key] = f"${{{col}}}"
                        changed_json = True
                        changes.append(
                            StandardisationChange(
                                category="parameterised",
                                component=f"Request[{req.index}] {req.method} {req.path}",
                                detail=f"Replaced JSON field '{key}' with '${{{col}}}' via CSV Data Set",
                            )
                        )
            if changed_json:
                req.body_text = json.dumps(req.json_body)

        # Query params
        for key in list(req.query_params.keys()):
            if key.lower() in _CREDENTIAL_FIELDS and req.query_params[key]:
                val = req.query_params[key][0]
                if not val.startswith("${"):
                    col = key.lower()
                    observed_rows.setdefault(col, []).append(val)
                    req.query_params[key] = [f"${{{col}}}"]
                    changes.append(
                        StandardisationChange(
                            category="parameterised",
                            component=f"Request[{req.index}] {req.method} {req.path}",
                            detail=f"Replaced query param '{key}' with '${{{col}}}' via CSV Data Set",
                        )
                    )

    columns = list(observed_rows.keys())
    csv_text = ""
    if columns:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(columns)
        max_rows = max(len(v) for v in observed_rows.values())
        for row_idx in range(max_rows):
            writer.writerow(
                [
                    observed_rows[col][row_idx]
                    if row_idx < len(observed_rows[col])
                    else observed_rows[col][0]
                    for col in columns
                ]
            )
        csv_text = buf.getvalue()

    return updated, columns, csv_text, changes


def _clean_headers(
    requests: list[SubstitutedRequest],
) -> tuple[dict[str, str], dict[int, list[tuple[str, str]]], list[StandardisationChange]]:
    """Separate common headers from per-sampler headers and drop duplicate cookies/empty headers."""
    removed: list[StandardisationChange] = []
    header_counts: Counter[tuple[str, str]] = Counter()
    cleaned_per_req: dict[int, list[tuple[str, str]]] = {}

    for req in requests:
        kept: list[tuple[str, str]] = []
        for hdr in req.headers:
            lname = hdr.name.lower().strip()
            val = hdr.value.strip()
            if not lname or not val:
                removed.append(
                    StandardisationChange(
                        category="removed",
                        component=f"Request[{req.index}] Header",
                        detail=f"Removed empty header '{hdr.name}'",
                    )
                )
                continue
            if lname in _IGNORED_RECORDER_HEADERS:
                removed.append(
                    StandardisationChange(
                        category="removed",
                        component=f"Request[{req.index}] Header '{hdr.name}'",
                        detail="Removed transport/duplicate Cookie header (managed by Cookie Manager)",
                    )
                )
                continue
            kept.append((hdr.name, val))
            if lname in _COMMON_HEADER_CANDIDATES:
                header_counts[(hdr.name, val)] += 1
        cleaned_per_req[req.index] = kept

    common_headers: dict[str, str] = {}
    threshold = max(2, len(requests) // 2) if len(requests) > 1 else 1
    for (hname, hval), count in header_counts.items():
        if count >= threshold and hname.lower() not in {k.lower() for k in common_headers}:
            common_headers[hname] = hval

    common_lower = {k.lower(): v for k, v in common_headers.items()}
    final_per_req: dict[int, list[tuple[str, str]]] = {}
    for req_idx, pairs in cleaned_per_req.items():
        final_per_req[req_idx] = [
            (k, v)
            for k, v in pairs
            if not (k.lower() in common_lower and common_lower[k.lower()] == v)
        ]

    return common_headers, final_per_req, removed


def _build_sampler_name(seq_num: int, tx_label: str, req: SubstitutedRequest) -> str:
    clean_tx = re.sub(r"^T\d+_", "", tx_label)
    clean_path = re.sub(r"[^A-Za-z0-9_/${}-]+", "_", req.path)
    return f"{seq_num:03d}_{clean_tx}_{req.method}_{clean_path}"


def _derive_content_assertion(req: SubstitutedRequest) -> str | None:
    if not req.response_body:
        return None
    if "json" in req.response_mime_type.lower():
        try:
            parsed = json.loads(req.response_body)
            if isinstance(parsed, dict) and parsed:
                first_key = next(iter(parsed.keys()))
                return f'"{first_key}"'
        except json.JSONDecodeError:
            return None
    m = re.search(r"<title>(.*?)</title>", req.response_body, flags=re.IGNORECASE | re.DOTALL)
    if m and m.group(1).strip():
        return m.group(1).strip()[:40]
    return None


def _append_extractor(parent_tree: ET.Element, rule: CorrelationRule) -> None:
    if rule.extractor_type == ExtractorType.JSON:
        ext = ET.SubElement(
            parent_tree,
            "JSONPostProcessor",
            {
                "guiclass": "JSONPostProcessorGui",
                "testclass": "JSONPostProcessor",
                "testname": f"JSON_Extractor_{rule.variable_name}",
                "enabled": "true",
            },
        )
        _prop(ext, "stringProp", "JSONPostProcessor.referenceNames", rule.variable_name)
        _prop(ext, "stringProp", "JSONPostProcessor.jsonPathExprs", rule.expression)
        _prop(ext, "stringProp", "JSONPostProcessor.match_numbers", str(rule.match_number))
        _prop(ext, "stringProp", "JSONPostProcessor.defaultValues", rule.default_value)
        ET.SubElement(parent_tree, "hashTree")
        return

    use_headers = "false"
    if rule.source_location == SourceLocation.HEADERS:
        use_headers = "true"
    elif rule.source_location == SourceLocation.URL:
        use_headers = "URL"

    if rule.extractor_type == ExtractorType.BOUNDARY and rule.left_boundary and rule.right_boundary:
        ext = ET.SubElement(
            parent_tree,
            "BoundaryExtractor",
            {
                "guiclass": "BoundaryExtractorGui",
                "testclass": "BoundaryExtractor",
                "testname": f"Boundary_Extractor_{rule.variable_name}",
                "enabled": "true",
            },
        )
        _prop(ext, "stringProp", "BoundaryExtractor.useHeaders", use_headers)
        _prop(ext, "stringProp", "BoundaryExtractor.refname", rule.variable_name)
        _prop(ext, "stringProp", "BoundaryExtractor.lboundary", rule.left_boundary)
        _prop(ext, "stringProp", "BoundaryExtractor.rboundary", rule.right_boundary)
        _prop(ext, "stringProp", "BoundaryExtractor.default", rule.default_value)
        _prop(ext, "stringProp", "BoundaryExtractor.match_number", str(rule.match_number))
        ET.SubElement(parent_tree, "hashTree")
        return

    ext = ET.SubElement(
        parent_tree,
        "RegexExtractor",
        {
            "guiclass": "RegexExtractorGui",
            "testclass": "RegexExtractor",
            "testname": f"Regex_Extractor_{rule.variable_name}",
            "enabled": "true",
        },
    )
    _prop(ext, "stringProp", "RegexExtractor.useHeaders", use_headers)
    _prop(ext, "stringProp", "RegexExtractor.refname", rule.variable_name)
    _prop(ext, "stringProp", "RegexExtractor.regex", rule.expression)
    _prop(ext, "stringProp", "RegexExtractor.template", rule.template)
    _prop(ext, "stringProp", "RegexExtractor.default", rule.default_value)
    _prop(ext, "stringProp", "RegexExtractor.match_number", str(rule.match_number))
    ET.SubElement(parent_tree, "hashTree")


def _append_response_assertion(
    parent_tree: ET.Element,
    testname: str,
    test_field: str,
    expected_pattern: str,
    test_type: int = 8,  # 8=Equals, 16=Substring
) -> None:
    ra = ET.SubElement(
        parent_tree,
        "ResponseAssertion",
        {
            "guiclass": "AssertionGui",
            "testclass": "ResponseAssertion",
            "testname": testname,
            "enabled": "true",
        },
    )
    coll = ET.SubElement(ra, "collectionProp", {"name": "Asserion.test_strings"})
    _prop(coll, "stringProp", str(abs(hash(expected_pattern)) % 100000), expected_pattern)
    _prop(ra, "stringProp", "Assertion.custom_message", "")
    _prop(ra, "stringProp", "Assertion.test_field", test_field)
    _prop(ra, "boolProp", "Assertion.assume_success", "false")
    _prop(ra, "intProp", "Assertion.test_type", str(test_type))
    ET.SubElement(parent_tree, "hashTree")


def _append_simple_data_writer(parent_tree: ET.Element, jtl_filename: str) -> None:
    rc = ET.SubElement(
        parent_tree,
        "ResultCollector",
        {
            "guiclass": "SimpleDataWriter",
            "testclass": "ResultCollector",
            "testname": "Simple Data Writer",
            "enabled": "true",
        },
    )
    _prop(rc, "boolProp", "ResultCollector.error_logging", "false")
    obj_prop = ET.SubElement(rc, "objProp")
    name_el = ET.SubElement(obj_prop, "name")
    name_el.text = "saveConfig"
    val_el = ET.SubElement(obj_prop, "value", {"class": "SampleSaveConfiguration"})
    save_fields = {
        "time": "true",
        "latency": "true",
        "timestamp": "true",
        "success": "true",
        "label": "true",
        "code": "true",
        "message": "true",
        "threadName": "true",
        "dataType": "true",
        "encoding": "false",
        "assertions": "true",
        "subresults": "true",
        "responseData": "false",
        "samplerData": "false",
        "xml": "false",
        "fieldNames": "true",
        "responseHeaders": "false",
        "requestHeaders": "false",
        "responseDataOnError": "false",
        "saveAssertionResultsFailureMessage": "true",
        "assertionsResultsToSave": "0",
        "bytes": "true",
        "sentBytes": "true",
        "url": "true",
        "threadCounts": "true",
        "idleTime": "true",
        "connectTime": "true",
    }
    for tag_name, tag_val in save_fields.items():
        el = ET.SubElement(val_el, tag_name)
        el.text = tag_val
    _prop(rc, "stringProp", "filename", f"${{__P(jtl_path,{jtl_filename})}}")
    ET.SubElement(parent_tree, "hashTree")


def build_jmx_from_correlation(
    correlation: CorrelationReport,
    config: JmxBuildConfig | None = None,
) -> JmxBuildResult:
    """Build a standardised JMeter 5.6.3 JMX plan, sample CSV, and standardisation report."""
    cfg = config or JmxBuildConfig()
    requests, csv_cols, csv_content, param_changes = _extract_csv_credentials(
        correlation.substituted_requests
    )
    common_headers, per_req_headers, removed_changes = _clean_headers(requests)

    added_changes: list[StandardisationChange] = []
    renamed_changes: list[StandardisationChange] = []

    if correlation.har1_filtered_out > 0:
        removed_changes.append(
            StandardisationChange(
                category="removed",
                component="Static & Tracking Requests",
                detail=(
                    f"Removed {correlation.har1_filtered_out} static/tracking entries "
                    "and stripped any recorder random timers/comments"
                ),
            )
        )
    removed_changes.append(
        StandardisationChange(
            category="removed",
            component="Random Timers & GUI Listeners",
            detail="Excluded UniformRandomTimer/random timers and heavy GUI listeners",
        )
    )

    primary_scheme = requests[0].scheme if requests else "https"
    primary_host = requests[0].host if requests else "example.org"
    primary_port = str(requests[0].port) if requests and requests[0].port else ""

    root = ET.Element(
        "jmeterTestPlan",
        {"version": "1.2", "properties": "5.0", "jmeter": "5.6.3"},
    )
    root_tree = ET.SubElement(root, "hashTree")

    # 1. TestPlan
    tp = ET.SubElement(
        root_tree,
        "TestPlan",
        {
            "guiclass": "TestPlanGui",
            "testclass": "TestPlan",
            "testname": cfg.test_plan_name,
            "enabled": "true",
        },
    )
    _prop(tp, "stringProp", "TestPlan.comments", "Generated and standardised by PTLC Pipeline")
    _prop(tp, "boolProp", "TestPlan.functional_mode", "false")
    _prop(tp, "boolProp", "TestPlan.tearDown_on_shutdown", "true")
    _prop(tp, "boolProp", "TestPlan.serialize_threadgroups", "false")
    tp_udv = ET.SubElement(
        tp,
        "elementProp",
        {
            "name": "TestPlan.user_defined_variables",
            "elementType": "Arguments",
            "guiclass": "ArgumentsPanel",
            "testclass": "Arguments",
            "testname": "User Defined Variables",
            "enabled": "true",
        },
    )
    ET.SubElement(tp_udv, "collectionProp", {"name": "Arguments.arguments"})
    _prop(tp, "stringProp", "TestPlan.user_define_classpath", "")

    tp_tree = ET.SubElement(root_tree, "hashTree")

    # 2. User Defined Variables (parameterised through JMeter __P properties)
    udv = ET.SubElement(
        tp_tree,
        "Arguments",
        {
            "guiclass": "ArgumentsPanel",
            "testclass": "Arguments",
            "testname": "User Defined Variables",
            "enabled": "true",
        },
    )
    udv_coll = ET.SubElement(udv, "collectionProp", {"name": "Arguments.arguments"})
    udv_vars = {
        "protocol": f"${{__P(protocol,{primary_scheme})}}",
        "host": f"${{__P(host,{primary_host})}}",
        "port": f"${{__P(port,{primary_port})}}",
        "think_time_ms": f"${{__P(think_time_ms,{cfg.default_think_time_ms})}}",
        "pacing_ms": f"${{__P(pacing_ms,{cfg.default_pacing_ms})}}",
    }
    for k, v in udv_vars.items():
        _append_kv_element(
            udv_coll,
            "Argument",
            k,
            {"Argument.name": k, "Argument.value": v, "Argument.metadata": "="},
        )
    ET.SubElement(tp_tree, "hashTree")
    added_changes.append(
        StandardisationChange(
            category="added",
            component="User Defined Variables",
            detail="Added protocol, host, port, think_time_ms, pacing_ms via ${__P(...)}",
        )
    )

    # 3. HTTP Request Defaults
    http_def = ET.SubElement(
        tp_tree,
        "ConfigTestElement",
        {
            "guiclass": "HttpDefaultsGui",
            "testclass": "ConfigTestElement",
            "testname": "HTTP Request Defaults",
            "enabled": "true",
        },
    )
    def_args = ET.SubElement(
        http_def,
        "elementProp",
        {
            "name": "HTTPsampler.Arguments",
            "elementType": "Arguments",
            "guiclass": "HTTPArgumentsPanel",
            "testclass": "Arguments",
            "testname": "User Defined Variables",
            "enabled": "true",
        },
    )
    ET.SubElement(def_args, "collectionProp", {"name": "Arguments.arguments"})
    _prop(http_def, "stringProp", "HTTPSampler.domain", "${host}")
    _prop(http_def, "stringProp", "HTTPSampler.port", "${port}")
    _prop(http_def, "stringProp", "HTTPSampler.protocol", "${protocol}")
    _prop(http_def, "stringProp", "HTTPSampler.contentEncoding", "UTF-8")
    _prop(http_def, "stringProp", "HTTPSampler.implementation", "HttpClient4")
    ET.SubElement(tp_tree, "hashTree")

    # 4. HTTP Cookie Manager
    cm = ET.SubElement(
        tp_tree,
        "CookieManager",
        {
            "guiclass": "CookiePanel",
            "testclass": "CookieManager",
            "testname": "HTTP Cookie Manager",
            "enabled": "true",
        },
    )
    ET.SubElement(cm, "collectionProp", {"name": "CookieManager.cookies"})
    _prop(
        cm,
        "boolProp",
        "CookieManager.clearEachIteration",
        "true" if cfg.clear_cookies_each_iteration else "false",
    )
    _prop(cm, "boolProp", "CookieManager.controlledByThreadGroup", "false")
    ET.SubElement(tp_tree, "hashTree")

    # 5. Common HTTP Header Manager
    hm = ET.SubElement(
        tp_tree,
        "HeaderManager",
        {
            "guiclass": "HeaderPanel",
            "testclass": "HeaderManager",
            "testname": "HTTP Header Manager (Common)",
            "enabled": "true",
        },
    )
    hm_coll = ET.SubElement(hm, "collectionProp", {"name": "HeaderManager.headers"})
    for hname, hval in common_headers.items():
        _append_kv_element(
            hm_coll, "Header", hname, {"Header.name": hname, "Header.value": hval}
        )
    ET.SubElement(tp_tree, "hashTree")

    # 6. Optional Cache Manager
    if cfg.include_cache_manager:
        cache_m = ET.SubElement(
            tp_tree,
            "CacheManager",
            {
                "guiclass": "CacheManagerGui",
                "testclass": "CacheManager",
                "testname": "HTTP Cache Manager",
                "enabled": "true",
            },
        )
        _prop(cache_m, "boolProp", "clearEachIteration", "true")
        _prop(cache_m, "boolProp", "useExpires", "true")
        _prop(cache_m, "boolProp", "CacheManager.controlledByThread", "false")
        ET.SubElement(tp_tree, "hashTree")

    # 7. CSV Data Set Config (if credential fields detected)
    if csv_cols:
        csv_el = ET.SubElement(
            tp_tree,
            "CSVDataSet",
            {
                "guiclass": "TestBeanGUI",
                "testclass": "CSVDataSet",
                "testname": "CSV Data Set Config",
                "enabled": "true",
            },
        )
        _prop(csv_el, "stringProp", "delimiter", ",")
        _prop(csv_el, "stringProp", "fileEncoding", "UTF-8")
        _prop(csv_el, "stringProp", "filename", f"${{__P(csv_path,{cfg.csv_filename})}}")
        _prop(csv_el, "boolProp", "ignoreFirstLine", "true")
        _prop(csv_el, "boolProp", "quotedData", "true")
        _prop(csv_el, "boolProp", "recycle", "true")
        _prop(csv_el, "stringProp", "shareMode", "shareMode.all")
        _prop(csv_el, "boolProp", "stopThread", "false")
        _prop(csv_el, "stringProp", "variableNames", ",".join(csv_cols))
        ET.SubElement(tp_tree, "hashTree")
        added_changes.append(
            StandardisationChange(
                category="added",
                component="CSV Data Set Config",
                detail=f"Added CSV Data Set for columns: {', '.join(csv_cols)}",
            )
        )

    # 8. Thread Group driven by JMeter properties
    tg = ET.SubElement(
        tp_tree,
        "ThreadGroup",
        {
            "guiclass": "ThreadGroupGui",
            "testclass": "ThreadGroup",
            "testname": "PTLC_Thread_Group",
            "enabled": "true",
        },
    )
    _prop(tg, "stringProp", "ThreadGroup.on_sample_error", "continue")
    loop_ctrl = ET.SubElement(
        tg,
        "elementProp",
        {
            "name": "ThreadGroup.main_controller",
            "elementType": "LoopController",
            "guiclass": "LoopControlPanel",
            "testclass": "LoopController",
            "testname": "Loop Controller",
            "enabled": "true",
        },
    )
    _prop(loop_ctrl, "boolProp", "LoopController.continue_forever", "false")
    _prop(loop_ctrl, "stringProp", "LoopController.loops", f"${{__P(loops,{cfg.default_loops})}}")
    _prop(tg, "stringProp", "ThreadGroup.num_threads", f"${{__P(users,{cfg.default_users})}}")
    _prop(tg, "stringProp", "ThreadGroup.ramp_time", f"${{__P(rampup,{cfg.default_rampup_sec})}}")
    _prop(
        tg,
        "stringProp",
        "ThreadGroup.scheduler",
        f"${{__P(scheduler,{str(cfg.default_scheduler).lower()})}}",
    )
    _prop(tg, "stringProp", "ThreadGroup.duration", f"${{__P(duration,{cfg.default_duration_sec})}}")
    _prop(tg, "stringProp", "ThreadGroup.delay", "0")
    _prop(tg, "boolProp", "ThreadGroup.same_user_on_next_iteration", "false")

    tg_tree = ET.SubElement(tp_tree, "hashTree")

    # Index correlation rules by source_request_index
    rules_by_source: dict[int, list[CorrelationRule]] = {}
    for rule in correlation.rules:
        rules_by_source.setdefault(rule.source_request_index, []).append(rule)

    groups = group_requests_into_transactions(requests, cfg)
    sampler_seq = 1
    extractor_count = 0
    assertion_count = 0

    for tx_idx, (tx_name, tx_requests) in enumerate(groups):
        tc = ET.SubElement(
            tg_tree,
            "TransactionController",
            {
                "guiclass": "TransactionControllerGui",
                "testclass": "TransactionController",
                "testname": tx_name,
                "enabled": "true",
            },
        )
        _prop(tc, "boolProp", "TransactionController.includeTimers", "false")
        _prop(tc, "boolProp", "TransactionController.parent", "true")
        tc_tree = ET.SubElement(tg_tree, "hashTree")

        for req in tx_requests:
            sampler_name = _build_sampler_name(sampler_seq, tx_name, req)
            sampler_seq += 1
            renamed_changes.append(
                StandardisationChange(
                    category="renamed",
                    component=f"{req.method} {req.path}",
                    detail=f"Named '{sampler_name}' under '{tx_name}'",
                )
            )

            sampler = ET.SubElement(
                tc_tree,
                "HTTPSamplerProxy",
                {
                    "guiclass": "HttpTestSampleGui",
                    "testclass": "HTTPSamplerProxy",
                    "testname": sampler_name,
                    "enabled": "true",
                },
            )
            use_raw_body = bool(req.body_text and not req.form_params)
            sampler_args = ET.SubElement(
                sampler,
                "elementProp",
                {
                    "name": "HTTPsampler.Arguments",
                    "elementType": "Arguments",
                    "guiclass": "HTTPArgumentsPanel",
                    "testclass": "Arguments",
                    "testname": "User Defined Variables",
                    "enabled": "true",
                },
            )
            args_coll = ET.SubElement(sampler_args, "collectionProp", {"name": "Arguments.arguments"})

            if use_raw_body:
                _prop(sampler, "boolProp", "HTTPSampler.postBodyRaw", "true")
                _append_kv_element(
                    args_coll,
                    "HTTPArgument",
                    "",
                    {
                        "boolProp_always_encode": "false",
                        "Argument.value": req.body_text,
                        "Argument.metadata": "=",
                    },
                )
                # Fix tag type for HTTPArgument.always_encode
                last_ep = args_coll[-1]
                for child in list(last_ep):
                    if child.attrib.get("name") == "boolProp_always_encode":
                        last_ep.remove(child)
                _prop(last_ep, "boolProp", "HTTPArgument.always_encode", "false")
            elif req.form_params:
                _prop(sampler, "boolProp", "HTTPSampler.postBodyRaw", "false")
                for fk, fv in req.form_params.items():
                    ep = _append_kv_element(
                        args_coll,
                        "HTTPArgument",
                        fk,
                        {
                            "Argument.name": fk,
                            "Argument.value": fv,
                            "Argument.metadata": "=",
                        },
                    )
                    _prop(ep, "boolProp", "HTTPArgument.always_encode", "true")
                    _prop(ep, "boolProp", "HTTPArgument.use_equals", "true")
            else:
                _prop(sampler, "boolProp", "HTTPSampler.postBodyRaw", "false")

            # Use HTTP Request Defaults for primary host, explicit only for secondary hosts
            is_primary = req.host == primary_host and req.scheme == primary_scheme
            _prop(sampler, "stringProp", "HTTPSampler.domain", "" if is_primary else req.host)
            _prop(
                sampler,
                "stringProp",
                "HTTPSampler.port",
                "" if is_primary else (str(req.port) if req.port else ""),
            )
            _prop(sampler, "stringProp", "HTTPSampler.protocol", "" if is_primary else req.scheme)

            query_part = ""
            if req.query_params:
                q_items = []
                for qk, qvals in req.query_params.items():
                    for qv in qvals:
                        q_items.append(f"{qk}={qv}")
                query_part = "?" + "&".join(q_items)
            _prop(sampler, "stringProp", "HTTPSampler.path", f"{req.path}{query_part}")
            _prop(sampler, "stringProp", "HTTPSampler.method", req.method)
            _prop(sampler, "boolProp", "HTTPSampler.follow_redirects", "false")
            _prop(sampler, "boolProp", "HTTPSampler.auto_redirects", "false")
            _prop(sampler, "boolProp", "HTTPSampler.use_keepalive", "true")
            _prop(sampler, "boolProp", "HTTPSampler.DO_MULTIPART_POST", "false")

            sampler_tree = ET.SubElement(tc_tree, "hashTree")

            # Per-sampler Header Manager (non-common headers only)
            sampler_hdrs = per_req_headers.get(req.index, [])
            if sampler_hdrs:
                shm = ET.SubElement(
                    sampler_tree,
                    "HeaderManager",
                    {
                        "guiclass": "HeaderPanel",
                        "testclass": "HeaderManager",
                        "testname": "HTTP Header Manager",
                        "enabled": "true",
                    },
                )
                shm_coll = ET.SubElement(shm, "collectionProp", {"name": "HeaderManager.headers"})
                for hname, hval in sampler_hdrs:
                    _append_kv_element(
                        shm_coll, "Header", hname, {"Header.name": hname, "Header.value": hval}
                    )
                ET.SubElement(sampler_tree, "hashTree")

            # HTTP Status Response Assertion
            _append_response_assertion(
                sampler_tree,
                testname=f"Assert_Status_{req.response_status}",
                test_field="Assertion.response_code",
                expected_pattern=str(req.response_status),
                test_type=8,
            )
            assertion_count += 1

            # Optional content assertion
            if cfg.enable_content_assertions:
                snippet = _derive_content_assertion(req)
                if snippet:
                    _append_response_assertion(
                        sampler_tree,
                        testname="Assert_Response_Content",
                        test_field="Assertion.response_data",
                        expected_pattern=snippet,
                        test_type=16,
                    )
                    assertion_count += 1

            # Attach extractors from Phase 1
            for rule in rules_by_source.get(req.index, []):
                _append_extractor(sampler_tree, rule)
                extractor_count += 1
                added_changes.append(
                    StandardisationChange(
                        category="added",
                        component=sampler_name,
                        detail=(
                            f"Attached {rule.extractor_type.value} extractor for "
                            f"'${{{rule.variable_name}}}' (default={rule.default_value})"
                        ),
                    )
                )

        # Insert Think Time ONLY between transactions
        if tx_idx < len(groups) - 1:
            ta = ET.SubElement(
                tg_tree,
                "TestAction",
                {
                    "guiclass": "TestActionGui",
                    "testclass": "TestAction",
                    "testname": f"Think_Time_After_{tx_name}",
                    "enabled": "true",
                },
            )
            _prop(ta, "intProp", "ActionProcessor.action", "1")
            _prop(ta, "intProp", "ActionProcessor.target", "0")
            _prop(ta, "stringProp", "ActionProcessor.duration", "0")
            ta_tree = ET.SubElement(tg_tree, "hashTree")

            ct = ET.SubElement(
                ta_tree,
                "ConstantTimer",
                {
                    "guiclass": "ConstantTimerGui",
                    "testclass": "ConstantTimer",
                    "testname": "Think_Time_Constant_Timer",
                    "enabled": "true",
                },
            )
            _prop(ct, "stringProp", "ConstantTimer.delay", "${think_time_ms}")
            ET.SubElement(ta_tree, "hashTree")

            if cfg.pacing_target_tps > 0 or cfg.default_pacing_ms > 0:
                target_cpm = (
                    cfg.pacing_target_tps * 60.0
                    if cfg.pacing_target_tps > 0
                    else (60000.0 / max(1, cfg.default_pacing_ms))
                )
                ctt = ET.SubElement(
                    ta_tree,
                    "ConstantThroughputTimer",
                    {
                        "guiclass": "TestBeanGUI",
                        "testclass": "ConstantThroughputTimer",
                        "testname": "Pacing_Constant_Throughput_Timer",
                        "enabled": "true",
                    },
                )
                _prop(ctt, "intProp", "calcMode", "1")
                _prop(
                    ctt,
                    "doubleProp",
                    "throughput",
                    f"${{__P(target_cpm,{target_cpm:.2f})}}",
                )
                ET.SubElement(ta_tree, "hashTree")

    added_changes.append(
        StandardisationChange(
            category="added",
            component="Think Time & Assertions & Listener",
            detail=(
                f"Inserted ConstantTimer between {len(groups)} transactions, "
                f"{assertion_count} assertions, and Simple Data Writer ({cfg.jtl_filename})"
            ),
        )
    )

    # 9. Lightweight Simple Data Writer listener (no GUI listeners)
    _append_simple_data_writer(tp_tree, cfg.jtl_filename)

    ET.indent(root, space="  ")
    jmx_xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    )

    report = StandardisationReport(
        test_plan_name=cfg.test_plan_name,
        transaction_count=len(groups),
        sampler_count=sampler_seq - 1,
        extractor_count=extractor_count,
        assertion_count=assertion_count,
        csv_columns=csv_cols,
        renamed=renamed_changes,
        removed=removed_changes,
        added=added_changes,
        parameterised=param_changes,
    )
    return JmxBuildResult(jmx_xml=jmx_xml, csv_content=csv_content, report=report)
