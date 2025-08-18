# README_TorqYAML.md

## Torq YAML Normalizer

Normalize Torq workflow YAML files offline so they can be edited locally and re‑imported via Torq’s UI.

### Why

Torq’s UI expects workflow exports in a precise shape. Editing YAML manually often introduces anchors, missing IDs, or tenant‑specific fields that block imports. This tool learns the expected structure from known‑good exports and rewrites candidate YAMLs to match.

---

## Quick Start

1. Collect several recent **reference exports** directly from Torq.
2. Prepare a folder of **candidate YAMLs** to normalize.
3. (Optional) Create an integration code map JSON.

```bash
python3 torq_yaml_normalizer.py \
  --reference-dir ./refs \
  --candidates-dir ./candidates \
  --output-dir ./out \
  --integration-map integration_map.sample.json \
  --regenerate-ids
```

Normalized YAMLs, schema, reports, and summary files appear under `./out`.

---

## Tips for Better Imports

* Include multiple up‑to‑date reference exports; the schema inference relies on them.
* Provide an integration map to rewrite environment‑specific connector codes.
* Use `--regenerate-ids` when cloning workflows to avoid ID collisions.
* Review `SUMMARY.txt` and `normalization_report.json` for warnings.

---

## FAQ

**Q: How are anchors and aliases handled?**  
A: The dumper ignores aliases; output YAML is anchor‑free.

**Q: What if IDs collide?**  
A: Use `--regenerate-ids` to assign new workflow and step UUIDs.

**Q: Missing schedule fields?**  
A: Schedule triggers gain default `cron: "0 3 * * *"` and `timezone: "UTC"`.

**Q: Can I validate only?**  
A: Yes. Run the tool and inspect the report without using the normalized YAML.

---

## Limitations

* The tool cannot invent valid step actions; placeholders (`noop`) may require manual edits.
* Tenant‑specific required fields must be represented in the reference exports.
* PyYAML is the only dependency; install with `pip install PyYAML`.
