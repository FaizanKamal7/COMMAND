"""Video styles. A style is one folder with:

    style.yaml       name, description, status, scenes, captions, end card, variants, cost modes
    idea_prompt.md   instructions for the idea model (English)
    schema.json      the JSON schema the idea model must return
    recipe.py        make_bot(style) -> the bot (its steps) that builds this kind of video

A folder whose style.yaml says `status: stub` is listed but makes no bot. Adding a style means adding a folder:
nothing in this file or anywhere else in the core changes."""
import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import jsonschema
import yaml

REQUIRED = ("name", "description", "status")
REQUIRED_ACTIVE = ("scenes", "cost_modes")


@dataclass
class Style:
    name: str
    folder: Path
    spec: dict
    prompt: str = ""
    schema: dict = field(default_factory=dict)
    recipe: ModuleType | None = None

    @property
    def active(self) -> bool:
        return self.spec["status"] != "stub"

    def scene(self, scene_id: str) -> dict:
        return next(s for s in self.spec["scenes"] if s["id"] == scene_id)

    def validate(self, data: dict) -> list[str]:
        """Every place where data breaks the schema, in words the owner can read."""
        if not self.schema:
            return []
        checker = jsonschema.Draft202012Validator(self.schema)
        return [f"{'/'.join(map(str, e.absolute_path)) or 'answer'}: {e.message}"
                for e in sorted(checker.iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))]

    def public(self) -> dict:
        return {"name": self.name, "title": self.spec.get("title", self.name), "description": self.spec["description"],
                "status": self.spec["status"], "scenes": self.spec.get("scenes", []), "cost_modes": self.spec.get("cost_modes", {}),
                "variants": self.spec.get("variants", {}), "default_cost_mode": self.spec.get("default_cost_mode", "")}


def load(folder: Path, package: str) -> dict[str, Style]:
    """Read every style folder. package is the import path of `folder`, for example workspaces.engraving.styles."""
    found: dict[str, Style] = {}
    for d in sorted(p for p in folder.iterdir() if (p / "style.yaml").is_file()):
        spec = yaml.safe_load((d / "style.yaml").read_text(encoding="utf-8")) or {}
        missing = [k for k in REQUIRED if k not in spec]
        if spec.get("status") != "stub":
            missing += [k for k in REQUIRED_ACTIVE if k not in spec]
        if missing:
            raise ValueError(f"Style {d.name}: style.yaml misses {', '.join(missing)}.")
        if spec["name"] != d.name:
            raise ValueError(f"Style {d.name}: the name in style.yaml must be the folder name.")
        style = Style(d.name, d, spec)
        if style.active:
            prompt, schema = d / "idea_prompt.md", d / "schema.json"
            style.prompt = prompt.read_text(encoding="utf-8") if prompt.is_file() else ""
            style.schema = json.loads(schema.read_text(encoding="utf-8")) if schema.is_file() else {}
            if style.schema:
                jsonschema.Draft202012Validator.check_schema(style.schema)
            style.recipe = importlib.import_module(f"{package}.{d.name}.recipe")
        found[d.name] = style
    return found


def bots(styles: dict[str, Style]) -> list[dict]:
    """One bot per active style. Each bot carries its style name, so costs and lessons are kept per style."""
    return [{**s.recipe.make_bot(s), "style": s.name} for s in styles.values() if s.active]
