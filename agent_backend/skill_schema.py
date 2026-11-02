"""Load and validate Fusion Agent SKILL.md packages without executing them."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{2,63}$")
ALLOWED_METHODS = {"GET", "POST"}
REQUIRED_METADATA = {
    "name", "version", "description", "entrypoint", "api_method", "api_path",
    "timeout_seconds", "max_output_bytes", "parameters", "examples",
    "evidence_boundaries",
}


@dataclass(frozen=True)
class SkillDefinition:
    root: Path
    metadata: dict[str, Any]
    instructions: str

    @property
    def name(self) -> str:
        return self.metadata["name"]

    @property
    def entrypoint(self) -> Path:
        return (self.root / self.metadata["entrypoint"]).resolve()

    def summary(self) -> dict[str, str]:
        return {"name": self.name, "description": self.metadata["description"]}


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        raise ValueError("SKILL.md must start with JSON front matter between --- lines")
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration as exc:
        raise ValueError("SKILL.md front matter is not closed") from exc
    try:
        metadata = json.loads("\n".join(lines[1:end]))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid SKILL.md JSON front matter: {exc}") from exc
    return metadata, "\n".join(lines[end + 1:]).strip()


def load_skill(path: str | Path) -> SkillDefinition:
    skill_file = Path(path).resolve()
    metadata, instructions = split_front_matter(skill_file.read_text(encoding="utf-8"))
    missing = sorted(REQUIRED_METADATA - metadata.keys())
    if missing:
        raise ValueError(f"Missing Skill metadata: {', '.join(missing)}")
    name = metadata["name"]
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise ValueError(f"Invalid Skill name: {name!r}")
    if skill_file.parent.name != name:
        raise ValueError("Skill directory name must equal metadata.name")
    if metadata["api_method"] not in ALLOWED_METHODS:
        raise ValueError("Only GET and POST read-only API operations are allowed")
    api_path = metadata["api_path"]
    if not isinstance(api_path, str) or not api_path.startswith("/api/v1/") or "://" in api_path:
        raise ValueError("Skill api_path must be an internal /api/v1/ path")
    entrypoint = (skill_file.parent / metadata["entrypoint"]).resolve()
    scripts_dir = (skill_file.parent / "scripts").resolve()
    if scripts_dir not in entrypoint.parents or entrypoint.suffix != ".py" or not entrypoint.is_file():
        raise ValueError("Skill entrypoint must be an existing Python file under scripts/")
    timeout = metadata["timeout_seconds"]
    output_limit = metadata["max_output_bytes"]
    if not isinstance(timeout, int) or not 1 <= timeout <= 90:
        raise ValueError("Skill timeout_seconds must be between 1 and 90")
    if not isinstance(output_limit, int) or not 1024 <= output_limit <= 1_000_000:
        raise ValueError("Skill max_output_bytes must be between 1024 and 1000000")
    parameters = metadata["parameters"]
    if not isinstance(parameters, dict) or parameters.get("type") != "object":
        raise ValueError("Skill parameters must be a JSON object schema")
    if parameters.get("additionalProperties") is not False:
        raise ValueError("Skill parameter schemas must fail closed with additionalProperties=false")
    if not isinstance(metadata["examples"], list) or not metadata["examples"]:
        raise ValueError("Each Skill must provide at least one example")
    if not isinstance(metadata["evidence_boundaries"], list) or not metadata["evidence_boundaries"]:
        raise ValueError("Each Skill must declare evidence boundaries")
    if not instructions:
        raise ValueError("SKILL.md must include model-facing instructions")
    return SkillDefinition(skill_file.parent, metadata, instructions)


def discover_skills(skills_root: str | Path) -> list[SkillDefinition]:
    root = Path(skills_root).resolve()
    skills = [load_skill(path) for path in sorted(root.glob("*/SKILL.md"))]
    names = [skill.name for skill in skills]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate Skill names")
    return skills
