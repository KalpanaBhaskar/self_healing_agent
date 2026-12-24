import argparse
import asyncio
import html
import json
import re
from pathlib import Path

from agent.orchestrator import run_incident_agent


def parse_args():
    parser = argparse.ArgumentParser(description="Self-Healing Incident Intelligence Agent")
    parser.add_argument("--input", required=True, help="Incident signal JSON or bundle directory")
    parser.add_argument("--output-dir", default="/app/output", help="Directory for generated reports")
    return parser.parse_args()


def load_input(input_path: Path) -> dict:
    if input_path.is_dir():
        candidates = [input_path / "signal.json", input_path / "incident.json"]
        signal_path = next((path for path in candidates if path.exists()), None)
        if signal_path is None:
            raise FileNotFoundError("Bundle directory must contain signal.json or incident.json")
    elif input_path.is_file():
        signal_path = input_path
    else:
        raise FileNotFoundError(f"Input not found: {input_path}")

    signal = json.loads(signal_path.read_text(encoding="utf-8"))
    signal["_bundle_dir"] = str(input_path if input_path.is_dir() else input_path.parent)
    signal["_source_signal"] = str(signal_path)
    return signal


def write_html_report(package_path: Path, package: dict) -> Path:
    report_path = package_path.with_name(package_path.stem + "_report.html")
    incident = package["incident"]
    summary = package["summary"]
    rca = package["rca"]
    report_path.write_text(
        """<!doctype html>
<html><head><meta charset="utf-8"><title>Incident Review</title>
<style>body{font-family:system-ui;margin:2rem;color:#172033}section{border:1px solid #ddd;border-radius:8px;padding:1rem;margin:1rem 0}.pending{color:#b45309}.confidence{font-weight:bold}</style>
</head><body>
<h1>Incident Review: %s</h1>
<p>Decision: <strong class="pending">%s</strong></p>
<section><h2>Summary</h2><p>%s</p><p class="confidence">Confidence: %.2f</p></section>
<section><h2>Root Cause</h2><p>%s</p><p>Missing evidence: %s</p></section>
<section><h2>Hypotheses</h2><ul>%s</ul></section>
<section><h2>Remediation</h2><p>%s</p><strong>%s</strong></section>
</body></html>""" % (
            html.escape(str(incident["id"])),
            html.escape(str(package["decision"]["status"])),
            html.escape(str(summary["what"])),
            float(summary["confidence"]),
            html.escape(str(rca["root_cause"])),
            html.escape(", ".join(rca["missing_evidence"]) or "None"),
            "".join(
                "<li>%s — %s</li>" % (html.escape(h["id"]), html.escape(h["claim"]))
                for h in package["hypotheses"]
            ),
            html.escape(str(package["remediation"]["target"])),
            html.escape(str(package["remediation"]["status"])),
        ),
        encoding="utf-8",
    )
    return report_path


async def main():
    args = parse_args()
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    signal = load_input(input_path)
    incident_id = str(signal.get("incident_id", input_path.stem))
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", incident_id):
        raise ValueError("Use a safe filename identifier for incident_id")
    trace_path = output_dir / f"{incident_id}_trace.jsonl"
    from dashboard.compat import compatible
    signal.setdefault("incident_id", incident_id)
    signal.setdefault("run_id", incident_id)
    signal.setdefault("signal", signal.get("summary","unknown"))
    package = compatible(await run_incident_agent(signal, str(trace_path), bundle_dir=signal["_bundle_dir"]))

    package_path = output_dir / f"{incident_id}_approval_package.json"
    package_path.write_text(json.dumps(package, indent=2), encoding="utf-8")
    report_path = write_html_report(package_path, package)
    print(f"Wrote approval package to {package_path}")
    print(f"Wrote review report to {report_path}")
    print(f"Wrote trace to {trace_path}")


if __name__ == "__main__":
    asyncio.run(main())
