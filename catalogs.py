"""Drzewo kategorii Vinted i dopasowanie kategorii zaproponowanej przez AI do prawdziwej sciezki."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

CATALOG_FILE = Path(__file__).with_name("vinted_catalogs.json")
GENDER_ROOTS = {"kobiety", "mezczyzni", "dzieci"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", str(text or "").lower())
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    return text.replace("ł", "l").strip()


def stems(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", normalize(text))
    return {word[:5] for word in words if len(word) >= 3 and word not in {"inne", "inny", "oraz", "dla", "the"}}


@lru_cache(maxsize=1)
def leaves() -> list[dict]:
    if not CATALOG_FILE.exists():
        return []
    data = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    return data.get("leaves", [])


def exact_match(path: list[str]) -> dict | None:
    wanted = [normalize(part) for part in path]
    for leaf in leaves():
        if [normalize(part) for part in leaf["path"]] == wanted:
            return leaf
    return None


def shortlist(path: list[str], hints: str = "", limit: int = 30) -> list[dict]:
    path = [str(part) for part in path or [] if str(part).strip()]
    root = normalize(path[0]) if path else ""
    leaf_stems = stems(path[-1]) if path else set()
    path_stems = stems(" ".join(path))
    hint_stems = stems(hints)
    scored = []
    for leaf in leaves():
        candidate_leaf = stems(leaf["path"][-1])
        candidate_all = stems(" ".join(leaf["path"]))
        score = 3 * len(leaf_stems & candidate_leaf) + 2 * len(path_stems & candidate_all) + len(hint_stems & candidate_all)
        candidate_root = normalize(leaf["path"][0])
        if root in GENDER_ROOTS:
            score += 4 if candidate_root == root else -4
        if normalize(leaf["path"][-1]) == normalize(path[-1] if path else ""):
            score += 5
        if score > 0:
            scored.append((score, -len(leaf["path"]), leaf))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [leaf for _score, _depth, leaf in scored[:limit]]
