# Fusion Agent Skill package format

Each reviewed Skill is stored as:

```text
skills/<skill-name>/
  SKILL.md
  scripts/query.py
```

`SKILL.md` begins with JSON front matter between `---` lines. JSON is used so
the server can validate manifests without a permissive YAML parser. Required
fields are:

- `name`, `version`, `description`;
- `entrypoint` under the package's `scripts/` directory;
- one internal `api_method` and `/api/v1/` `api_path`;
- `timeout_seconds` and `max_output_bytes`;
- a closed JSON Schema in `parameters`;
- at least one `examples` item;
- at least one `evidence_boundaries` item.

The instructions after the front matter are given to the model only after the
Skill has been selected. The model initially sees only `name` and `description`.

Skill scripts must call `skill_support.call_data_api`; they must not open a
database, execute SQL, invoke a shell, write files, or access external network
addresses. Scripts write exactly one JSON response envelope to stdout.
