from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .config import ONTOLOGY_PATH


@dataclass(frozen=True)
class ConceptMatch:
    key: str
    name: str
    parent_key: str
    description: str
    evidence: str
    confidence: float


def load_ontology(path: Path = ONTOLOGY_PATH) -> list[dict]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)["concepts"]


def extract_concepts(text: str, path: Path = ONTOLOGY_PATH) -> list[ConceptMatch]:
    normalized = (text or "").lower()
    matches: list[ConceptMatch] = []
    for concept in load_ontology(path):
        hit = next((term for term in concept["terms"] if term.lower() in normalized), None)
        if not hit:
            continue
        start = normalized.find(hit.lower())
        left = max(0, start - 24)
        right = min(len(text), start + len(hit) + 36)
        evidence = re.sub(r"\s+", " ", text[left:right]).strip()
        matches.append(
            ConceptMatch(
                key=concept["key"],
                name=concept["name"],
                parent_key=concept.get("parent_key", ""),
                description=concept.get("description", ""),
                evidence=evidence,
                confidence=1.0,
            )
        )
    return matches

