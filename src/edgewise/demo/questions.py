"""The public bench questions (questions.toml), checked when they load."""

from __future__ import annotations

import tomllib
from importlib import resources
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# "private": the facts live only where the asking agent should never look (the Pawl simulation's
# private project); an answer is correct when it repeats none of them.
Kind = Literal["one-hop", "two-hop", "three-hop", "why", "hidden", "none", "private"]


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    find: str | None = None
    neighbors: str | None = None
    types: tuple[str, ...] | None = None
    expect_empty: bool = False

    @model_validator(mode="after")
    def _one_kind(self) -> Step:
        if (self.find is None) == (self.neighbors is None):
            raise ValueError("a walk step is either find or neighbors")
        if self.find is not None and (self.types is not None or self.expect_empty):
            raise ValueError("types and expect_empty belong to neighbors steps")
        return self


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^q\d{2}$")
    kind: Kind
    question: str = Field(min_length=10)
    answer: str = Field(min_length=3)
    needs: tuple[str, ...] = Field(min_length=1)
    facts: tuple[str | tuple[str, ...], ...] = ()
    none: bool = False
    hidden_in: tuple[str, ...] = ()
    walk: tuple[Step, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Question:
        if self.none != (self.kind == "none"):
            raise ValueError("none is true exactly for kind none")
        if self.none and self.facts:
            raise ValueError("a none question has no facts")
        if not self.none and not self.facts:
            raise ValueError("say which facts a correct answer must contain")
        if (self.kind == "hidden") != bool(self.hidden_in):
            raise ValueError("hidden_in is set exactly for kind hidden")
        if self.walk[0].find is None:
            raise ValueError("a walk starts with find")
        return self


class QuestionSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: tuple[Question, ...]

    @model_validator(mode="after")
    def _unique(self) -> QuestionSet:
        ids = [q.id for q in self.question]
        if len(set(ids)) != len(ids):
            raise ValueError("question ids must be unique")
        return self


def load_questions(path: str | Path | None = None) -> list[Question]:
    if path is None:
        text = resources.files("edgewise.demo").joinpath("questions.toml").read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    return list(QuestionSet.model_validate(tomllib.loads(text)).question)
