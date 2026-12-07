"""Code katas: hand-written coding exercises for the AI/ML track, with starter code, hints, tests and a solution.

WHY, next to the daily hands-on lab? The daily lab is written by a model each morning and is a 5-10 minute task graded
by an AI rubric. A kata is fixed content written and reviewed by a human, sized for 20-30 minutes of real coding, and
graded only by its tests. The repository's own suite (tests/test_katas.py) proves for every kata that the solution passes
and the untouched starter fails, so a failing test always means "your code", never "a wrong test".

    backend/curriculum/katas/<id>/kata.yaml          what the learner reads (task, why, Kotlin/Swift bridge, 3 hints)
                                  starter/<mod>.py   what the learner downloads
                                  solution/<mod>.py  shown after a pass, or when the learner asks for it
                                  test_<mod>.py      the suite the learner runs: python -m pytest -v test_<mod>.py

The learner runs the tests locally and pastes the `pytest -v` output; pytest_report parses it (code, not a model).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.curriculum import levels
from app.mastery.acceptance import suite_test_names

KATA_DIR = Path(__file__).resolve().parents[2] / "curriculum" / "katas"


class KataSpec(BaseModel):
    """kata.yaml, as written by a human."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=60)
    level: int = Field(ge=1)
    topic: int = Field(ge=0, description="0-based index into the level's topics")
    title: str = Field(max_length=100)
    minutes: int = Field(ge=5, le=90)
    difficulty: int = Field(ge=1, le=3)
    requires: list[str] = Field(default_factory=list, description="pip packages beyond pytest")
    why: str
    bridge: str
    task: str
    hints: list[str] = Field(min_length=3, max_length=3, description="Progressive: nudge, approach, almost the answer")

    @model_validator(mode="after")
    def _on_the_path(self) -> KataSpec:
        lad = levels.ladder("ai")
        if not 1 <= self.level <= len(lad.levels):
            raise ValueError(f"level {self.level} does not exist on the AI track")
        if self.topic >= len(lad.level(self.level).topics):
            raise ValueError(f"level {self.level} has no topic {self.topic}")
        return self


class Kata(BaseModel):
    spec: KataSpec
    module: str
    starter: str
    solution: str
    test_path: str
    test_code: str
    test_names: list[str]

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def run_command(self) -> str:
        return f"python -m pytest -v {self.test_path}"

    @property
    def install_command(self) -> str:
        return "pip install " + " ".join(["pytest", *self.spec.requires])


def load_kata(folder: Path) -> Kata:
    spec = KataSpec.model_validate(yaml.safe_load((folder / "kata.yaml").read_text()))
    if spec.id != folder.name:
        raise ValueError(f"{folder.name}: id {spec.id!r} must equal the folder name")
    starters = sorted((folder / "starter").glob("*.py"))
    if len(starters) != 1:
        raise ValueError(f"{folder.name}: starter/ must hold exactly one module, found {len(starters)}")
    module = starters[0].name
    solution = folder / "solution" / module
    test = folder / f"test_{module}"
    if not solution.is_file() or not test.is_file():
        raise ValueError(f"{folder.name}: needs solution/{module} and test_{module}")
    test_code = test.read_text()
    names = suite_test_names(test_code)
    if not 3 <= len(names) <= 8:
        raise ValueError(f"{folder.name}: {test.name} must have 3-8 top-level test_* functions, found {len(names)}")
    return Kata(spec=spec, module=module, starter=starters[0].read_text(), solution=solution.read_text(),
                test_path=test.name, test_code=test_code, test_names=names)


@lru_cache
def all_katas() -> tuple[Kata, ...]:
    """Every kata, in path order: level, then topic, then id."""
    found = [load_kata(d) for d in sorted(KATA_DIR.iterdir()) if d.is_dir() and (d / "kata.yaml").is_file()]
    if len({k.id for k in found}) != len(found):
        raise ValueError("kata ids must be unique")
    return tuple(sorted(found, key=lambda k: (k.spec.level, k.spec.topic, k.id)))


def get(kata_id: str) -> Kata | None:
    return next((k for k in all_katas() if k.id == kata_id), None)


def topic_label(k: Kata) -> str:
    return levels.ladder("ai").level(k.spec.level).topics[k.spec.topic]


def skill_of(k: Kata) -> str:
    return levels.ladder("ai").level(k.spec.level).skill
