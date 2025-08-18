# torq_yaml_normalizer.py
#!/usr/bin/env python3
"""
Torq YAML Normalizer

Normalizes Torq workflow YAML files to improve import success when edited
outside the Torq UI. The tool infers a permissive schema from reference
exports and applies that shape to candidate YAMLs.

Usage:
    python3 torq_yaml_normalizer.py \
        --reference-dir /path/ref \
        --candidates-dir /path/candidates \
        --output-dir /path/out \
        [--integration-map /path/integration_map.json] \
        [--regenerate-ids]
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import yaml


# ---------------------------------------------------------------------------#
# YAML helpers
# ---------------------------------------------------------------------------#
class NoAliasDumper(yaml.SafeDumper):
    """YAML dumper that ignores anchors/aliases."""

    def ignore_aliases(self, data):
        return True


def load_yaml_file(path: Path) -> Dict[str, Any]:
    """Load a YAML file into a Python dictionary."""
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def dump_yaml_file(path: Path, data: Dict[str, Any]) -> None:
    """Dump a Python dictionary to YAML with deterministic settings."""
    with path.open("w", encoding="utf-8", newline="\n") as f:
        yaml.dump(
            data,
            f,
            Dumper=NoAliasDumper,
            sort_keys=False,
            allow_unicode=True,
            width=120,
        )


# ---------------------------------------------------------------------------#
# Utilities
# ---------------------------------------------------------------------------#
EPHEMERA_KEYS = {
    "ownerId",
    "workspaceId",
    "orgId",
    "accountId",
    "exportedAt",
    "exportedBy",
    "uiState",
    "createdBy",
    "createdByEmail",
    "modifiedBy",
    "modifiedByEmail",
}


def log(level: str, msg: str) -> None:
    """Print a log line."""
    print(f"[{level}] {msg}")


def is_uuid4(value: Any) -> bool:
    """Validate UUIDv4."""
    try:
        return str(uuid.UUID(str(value), version=4)) == str(value)
    except Exception:
        return False


def utcnow() -> str:
    """Return current UTC time in Torq's timestamp format."""
    return datetime.utcnow().replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_valid_timestamp(val: Any) -> bool:
    """Check if value matches Torq timestamp format."""
    if not isinstance(val, str):
        return False
    try:
        datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ")
        return True
    except Exception:
        return False


def collect_yaml_files(directory: Path) -> List[Path]:
    """Collect all YAML files under directory."""
    return [
        p
        for p in directory.rglob("*")
        if p.is_file() and p.suffix.lower() in {".yml", ".yaml"}
    ]


def order_top_level(doc: Dict[str, Any], order: List[str]) -> Dict[str, Any]:
    """Reorder top-level keys based on example order."""
    ordered: Dict[str, Any] = {}
    remaining = {k: v for k, v in doc.items()}
    for key in order:
        if key in remaining:
            ordered[key] = remaining.pop(key)
    for key in sorted(remaining.keys()):
        ordered[key] = remaining[key]
    return ordered


# ---------------------------------------------------------------------------#
# Schema inference
# ---------------------------------------------------------------------------#
def infer_schema(paths: Iterable[Path]) -> Dict[str, Any]:
    """Infer permissive schema from reference YAML files."""
    docs: List[Dict[str, Any]] = []
    for p in paths:
        try:
            data = load_yaml_file(p)
            if isinstance(data, dict):
                docs.append(data)
        except Exception:
            log("WARN", f"Failed to load reference {p}")

    if not docs:
        return {}

    key_sets = [set(d.keys()) for d in docs]
    required_top = set.intersection(*key_sets)
    union_top = set.union(*key_sets)
    optional_top = union_top - required_top
    top_order = list(docs[0].keys())

    defaults: Dict[str, Any] = {}
    for key in union_top:
        counter: Counter = Counter()
        for d in docs:
            if key in d:
                counter[d[key]] += 1
        if counter:
            defaults[key] = counter.most_common(1)[0][0]

    # Trigger shape
    trig_intersection: set | None = None
    trig_counts: Dict[str, Counter] = defaultdict(Counter)
    for d in docs:
        trig = None
        if isinstance(d.get("trigger"), dict):
            trig = d["trigger"]
        elif isinstance(d.get("triggers"), dict):
            trig = d["triggers"]
        if trig:
            keys = set(trig.keys())
            if trig_intersection is None:
                trig_intersection = keys
            else:
                trig_intersection &= keys
            for k, v in trig.items():
                trig_counts[k][v] += 1
    trig_required = list(trig_intersection) if trig_intersection else []
    trig_defaults = {k: c.most_common(1)[0][0] for k, c in trig_counts.items()}

    # Step shape
    step_intersection: set | None = None
    action_counter: Counter = Counter()
    for d in docs:
        steps = d.get("steps")
        if isinstance(steps, list):
            for s in steps:
                if not isinstance(s, dict):
                    continue
                keys = set(s.keys())
                if step_intersection is None:
                    step_intersection = keys
                else:
                    step_intersection &= keys
                if "action" in s:
                    action_counter[s["action"]] += 1
                elif "type" in s:
                    action_counter[s["type"]] += 1
    step_keys = list(step_intersection) if step_intersection else []
    common_actions = [a for a, _ in action_counter.most_common(5)]

    schema = {
        "required_top_keys": sorted(required_top),
        "optional_top_keys": sorted(optional_top),
        "top_key_order_example": top_order,
        "top_key_defaults": defaults,
        "trigger": {"required": trig_required, "defaults": trig_defaults},
        "step_keys": step_keys,
        "common_actions": common_actions,
    }
    return schema


# ---------------------------------------------------------------------------#
# Normalization
# ---------------------------------------------------------------------------#
def normalize_doc(
    doc: Dict[str, Any],
    schema: Dict[str, Any],
    integration_map: Dict[str, str],
    regenerate_ids: bool = False,
) -> Tuple[Dict[str, Any], List[str]]:
    """Normalize a single workflow document."""
    notes: List[str] = []
    required = schema.get("required_top_keys", [])
    defaults = schema.get("top_key_defaults", {})

    # Drop ephemeral keys
    for key in EPHEMERA_KEYS:
        if key in doc and key not in required:
            doc.pop(key, None)

    # Ensure required keys
    for key in required:
        if key not in doc:
            doc[key] = defaults.get(key)
            notes.append(f"added_missing_key:{key}")

    # Align kind and schemaVersion
    for k in ("kind", "schemaVersion"):
        if k in defaults and doc.get(k) != defaults[k]:
            doc[k] = defaults[k]
            notes.append(f"aligned_{k}")

    # Workflow ID
    if regenerate_ids or not is_uuid4(doc.get("id")):
        doc["id"] = str(uuid.uuid4())
        notes.append("regenerated_workflow_id")

    # Timestamps
    now = utcnow()
    for tkey in ("createdAt", "updatedAt", "modifiedAt"):
        if not is_valid_timestamp(doc.get(tkey)):
            doc[tkey] = now
            notes.append(f"set_{tkey}")

    # Trigger
    trig = doc.get("trigger")
    if not isinstance(trig, dict):
        trig = {"type": "manual"}
        doc["trigger"] = trig
        notes.append("default_trigger_manual")
    if trig.get("type") == "schedule":
        trig.setdefault("cron", "0 3 * * *")
        trig.setdefault("timezone", "UTC")
    trig_required = schema.get("trigger", {}).get("required", [])
    trig_defaults = schema.get("trigger", {}).get("defaults", {})
    for k in trig_required:
        if k not in trig:
            trig[k] = trig_defaults.get(k)
            notes.append(f"added_trigger_{k}")

    # Steps
    steps = doc.get("steps")
    if not isinstance(steps, list):
        steps = []
        doc["steps"] = steps
        notes.append("created_empty_steps")

    used_ids: set = set()
    for step in steps:
        if not isinstance(step, dict):
            continue
        # ID
        if regenerate_ids or not is_uuid4(step.get("id")) or step.get("id") in used_ids:
            step["id"] = str(uuid.uuid4())
            notes.append("regenerated_step_id")
        used_ids.add(step["id"])
        # Name
        if not step.get("name"):
            step["name"] = "Unnamed Step"
            notes.append("added_step_name")
        # Action
        if not step.get("action"):
            if step.get("type"):
                step["action"] = step.pop("type")
                notes.append("renamed_type_to_action")
            else:
                step["action"] = "noop"
                notes.append("added_step_action_noop")
        # 'with' coercion
        if "with" in step and not isinstance(step["with"], (dict, list)):
            step["with"] = {"value": step["with"]}
            notes.append("coerced_step_with")
        # remove null next
        if step.get("next") is None:
            step.pop("next", None)
            notes.append("removed_step_next_null")
        # integration mapping
        for key in ["integration", "integrationCode", "connector", "provider"]:
            val = step.get(key)
            if isinstance(val, str) and val in integration_map:
                step[key] = integration_map[val]
                notes.append(f"mapped_{key}")

    ordered_doc = order_top_level(doc, schema.get("top_key_order_example", []))
    return ordered_doc, notes


# ---------------------------------------------------------------------------#
# Validation
# ---------------------------------------------------------------------------#
def validate_doc(doc: Dict[str, Any], schema: Dict[str, Any]) -> List[str]:
    """Validate normalized document and return a list of errors."""
    errors: List[str] = []
    required = schema.get("required_top_keys", [])
    for key in required:
        if key not in doc:
            errors.append(f"missing_required_top_key:{key}")

    if not is_uuid4(doc.get("id")):
        errors.append("workflow_id_not_uuidv4")

    if "steps" not in doc or not isinstance(doc["steps"], list):
        errors.append("steps_not_list")
    else:
        for idx, step in enumerate(doc["steps"]):
            if not isinstance(step, dict):
                errors.append(f"step_{idx}_not_mapping")
                continue
            if not is_uuid4(step.get("id")):
                errors.append(f"step_{idx}_id_not_uuidv4")
            if not step.get("name"):
                errors.append(f"step_{idx}_missing_name")
            if not step.get("action"):
                errors.append(f"step_{idx}_missing_action")

    for tkey in ("createdAt", "updatedAt", "modifiedAt"):
        if tkey in doc and not is_valid_timestamp(doc[tkey]):
            errors.append(f"{tkey}_invalid")

    return errors


# ---------------------------------------------------------------------------#
# Main execution
# ---------------------------------------------------------------------------#
def run() -> int:
    parser = argparse.ArgumentParser(description="Torq YAML Normalizer")
    parser.add_argument("--reference-dir", required=True)
    parser.add_argument("--candidates-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--integration-map")
    parser.add_argument("--regenerate-ids", action="store_true")
    args = parser.parse_args()

    ref_dir = Path(args.reference_dir)
    cand_dir = Path(args.candidates_dir)
    out_dir = Path(args.output_dir)

    ref_paths = collect_yaml_files(ref_dir)
    if not ref_paths:
        log("ERR", "No reference YAML files found.")
        return 2

    log("INFO", f"Inferring schema from {len(ref_paths)} reference files.")
    schema = infer_schema(ref_paths)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "inferred_schema.json").open("w", encoding="utf-8") as f:
        json.dump(schema, f, indent=2)

    integration_map: Dict[str, str] = {}
    if args.integration_map:
        with Path(args.integration_map).open("r", encoding="utf-8") as f:
            integration_map = json.load(f)

    cand_paths = collect_yaml_files(cand_dir)
    report: List[Dict[str, Any]] = []
    status_counts = {"ok": 0, "needs_attention": 0, "error": 0}

    for path in cand_paths:
        rel = path.relative_to(cand_dir)
        try:
            doc = load_yaml_file(path)
            normalized, notes = normalize_doc(
                doc, schema, integration_map, args.regenerate_ids
            )
            errors = validate_doc(normalized, schema)
            status = "ok" if not errors else "needs_attention"

            out_file = out_dir / rel
            out_file.parent.mkdir(parents=True, exist_ok=True)
            dump_yaml_file(out_file, normalized)

            report.append(
                {"file": str(rel), "status": status, "errors": errors, "notes": notes}
            )
            status_counts[status] += 1
            log("OK" if status == "ok" else "WARN", str(rel))
        except Exception as exc:
            report.append(
                {"file": str(rel), "status": "error", "errors": [str(exc)], "notes": []}
            )
            status_counts["error"] += 1
            log("ERR", f"{rel}: {exc}")

    with (out_dir / "normalization_report.json").open("w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    with (out_dir / "SUMMARY.txt").open("w", encoding="utf-8", newline="\n") as f:
        f.write(
            f"OK: {status_counts['ok']}\n"
            f"NeedsAttention: {status_counts['needs_attention']}\n"
            f"Error: {status_counts['error']}\n"
        )

    return 1 if status_counts["error"] else 0


if __name__ == "__main__":
    sys.exit(run())
