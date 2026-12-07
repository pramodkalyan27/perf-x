"""JMX XML structural validation and optional headless JMeter dry-run execution."""

import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from pydantic import BaseModel, Field

_FORBIDDEN_GUI_LISTENERS = {
    "ViewResultsFullVisualizer",
    "SummaryReport",
    "StatVisualizer",
    "GraphVisualizer",
    "TableVisualizer",
    "RespTimeGraphVisualizer",
}

_FORBIDDEN_RANDOM_TIMERS = {
    "UniformRandomTimer",
    "GaussianRandomTimer",
    "PoissonRandomTimer",
    "SynchronizingTimer",
}


class JmxValidationResult(BaseModel):
    """Validation outcome for a generated JMX document."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    transaction_names: list[str] = Field(default_factory=list)
    sampler_names: list[str] = Field(default_factory=list)


class DryRunResult(BaseModel):
    """Result of executing a 1-user headless JMeter dry run."""

    status: str  # "passed" | "failed" | "skipped_no_runtime"
    runtime_used: str = "none"
    exit_code: int | None = None
    output: str = ""


def _check_hashtree_pairing(tree_el: ET.Element, errors: list[str]) -> None:
    children = list(tree_el)
    if len(children) % 2 != 0:
        errors.append("Malformed JMeter hashTree: odd number of child elements (expected element + hashTree pairs).")
        return
    for i in range(0, len(children), 2):
        node, sub_tree = children[i], children[i + 1]
        if node.tag == "hashTree":
            errors.append("Malformed JMeter hashTree: unexpected consecutive hashTree.")
            return
        if sub_tree.tag != "hashTree":
            errors.append(
                f"Malformed JMeter hashTree: expected <hashTree> after <{node.tag}>, got <{sub_tree.tag}>."
            )
            return
        _check_hashtree_pairing(sub_tree, errors)


def validate_jmx_xml(jmx_xml: str) -> JmxValidationResult:
    """Validate XML well-formedness, JMeter hashTree pairing, and PTLC standards."""
    errors: list[str] = []
    try:
        root = ET.fromstring(jmx_xml)
    except ET.ParseError as exc:
        return JmxValidationResult(valid=False, errors=[f"XML parse error: {exc}"])

    if root.tag != "jmeterTestPlan":
        errors.append(f"Root tag must be 'jmeterTestPlan', got '{root.tag}'.")
        return JmxValidationResult(valid=False, errors=errors)

    top_children = list(root)
    if len(top_children) != 1 or top_children[0].tag != "hashTree":
        errors.append("Root <jmeterTestPlan> must contain a single <hashTree>.")
    else:
        _check_hashtree_pairing(top_children[0], errors)

    # Required elements
    for tag in ("TestPlan", "Arguments", "ConfigTestElement", "CookieManager", "ThreadGroup"):
        if root.find(f".//{tag}") is None:
            errors.append(f"Missing required JMeter element: <{tag}>.")

    # Forbidden GUI listeners & random timers
    for rc in root.findall(".//ResultCollector"):
        guiclass = rc.attrib.get("guiclass", "")
        if guiclass in _FORBIDDEN_GUI_LISTENERS:
            errors.append(f"Forbidden GUI listener found: {guiclass}")
    if root.find(".//ResultCollector[@guiclass='SimpleDataWriter']") is None:
        errors.append("Missing SimpleDataWriter ResultCollector.")

    for timer_tag in _FORBIDDEN_RANDOM_TIMERS:
        if root.find(f".//{timer_tag}") is not None:
            errors.append(f"Forbidden random timer found: <{timer_tag}>")

    # Transaction Controllers & Timers not inside Transaction Controllers
    tx_names: list[str] = []
    for tc in root.findall(".//TransactionController"):
        tx_names.append(tc.attrib.get("testname", ""))
        parent_prop = tc.find("./boolProp[@name='TransactionController.parent']")
        inc_timers = tc.find("./boolProp[@name='TransactionController.includeTimers']")
        if parent_prop is None or parent_prop.text != "true":
            errors.append(f"TransactionController '{tx_names[-1]}' must enable parent sample.")
        if inc_timers is None or inc_timers.text != "false":
            errors.append(
                f"TransactionController '{tx_names[-1]}' must set includeTimers=false."
            )

    for idx, tx_name in enumerate(tx_names, start=1):
        if not tx_name.startswith(f"T{idx:02d}_"):
            errors.append(f"Transaction '{tx_name}' breaks sequential T{idx:02d}_ numbering.")

    # Ensure no ConstantTimer appears inside any TransactionController's subtree
    parent_map = {child: parent for parent in root.iter() for child in parent}
    for timer in root.findall(".//ConstantTimer"):
        # Walk up hashTree -> TransactionController
        cur = timer
        while cur in parent_map:
            par = parent_map[cur]
            siblings = list(par)
            pos = siblings.index(cur)
            if pos > 0 and siblings[pos - 1].tag == "TransactionController":
                errors.append("ConstantTimer found inside a TransactionController.")
                break
            cur = par

    sampler_names = [
        sp.attrib.get("testname", "") for sp in root.findall(".//HTTPSamplerProxy")
    ]
    for idx, s_name in enumerate(sampler_names, start=1):
        if not re.match(rf"^{idx:03d}_", s_name):
            errors.append(f"Sampler '{s_name}' breaks continuous {idx:03d}_ numbering.")

    return JmxValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        transaction_names=tx_names,
        sampler_names=sampler_names,
    )


def run_jmeter_dry_run(
    jmx_xml: str,
    csv_content: str = "",
    target_host: str = "example.org",
    target_protocol: str = "https",
    target_port: str = "443",
    docker_image: str = "ptlc-jmeter:5.6.3",
) -> DryRunResult:
    """Run a 1-user, 1-iteration headless JMeter dry run using local jmeter or Docker."""
    jmeter_bin = shutil.which("jmeter")
    docker_bin = shutil.which("docker")

    if not jmeter_bin and not docker_bin:
        return DryRunResult(
            status="skipped_no_runtime",
            runtime_used="none",
            output="Neither local 'jmeter' nor 'docker' is installed in this environment.",
        )

    with tempfile.TemporaryDirectory(prefix="ptlc_dryrun_") as tmpdir:
        tmp = Path(tmpdir)
        jmx_file = tmp / "plan.jmx"
        jtl_file = tmp / "dryrun.jtl"
        csv_file = tmp / "testdata.csv"
        jmx_file.write_text(jmx_xml, encoding="utf-8")
        if csv_content:
            csv_file.write_text(csv_content, encoding="utf-8")

        props = [
            "-Jusers=1",
            "-Jrampup=1",
            "-Jloops=1",
            "-Jscheduler=false",
            "-Jthink_time_ms=10",
            f"-Jhost={target_host}",
            f"-Jprotocol={target_protocol}",
            f"-Jport={target_port}",
            f"-Jjtl_path={jtl_file.name if docker_bin and not jmeter_bin else str(jtl_file)}",
            f"-Jcsv_path={csv_file.name if docker_bin and not jmeter_bin else str(csv_file)}",
        ]

        if jmeter_bin:
            cmd = [jmeter_bin, "-n", "-t", str(jmx_file), "-l", str(jtl_file), *props]
            runtime = "jmeter_cli"
        else:
            cmd = [
                docker_bin,  # type: ignore[list-item]
                "run",
                "--rm",
                "-v",
                f"{tmp}:/work",
                "-w",
                "/work",
                docker_image,
                "-n",
                "-t",
                "plan.jmx",
                "-l",
                "dryrun.jtl",
                *props,
            ]
            runtime = "docker"

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return DryRunResult(
            status="passed" if proc.returncode == 0 else "failed",
            runtime_used=runtime,
            exit_code=proc.returncode,
            output=combined.strip(),
        )
