"""Read the bundled PiTun manual. No network, filesystem paths or model required."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

SPEC = {
    "name": "knowledge_base",
    "description": (
        "Read PiTun's built-in manual before answering how-to, troubleshooting and UI questions. "
        "Use Russian or English keywords or an exact section id. Cite the section title. "
        "These are instructions for a human, not live settings or permission to execute changes."),
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string", "description": "keywords or a section id, e.g. dns, browser-access"},
        "lang": {"type": "string", "enum": ["ru", "en"]},
        "offset": {"type": "integer", "minimum": 0, "description": "read more by section id"},
    }, "required": ["query"]},
}

_STOP = set("how what where can i a the to is in my for do why pi tun pitun как что где это для мне на "
            "почему ли можно по из или не у в с и настроить включить добавить настройка настройки".split())


@lru_cache(maxsize=1)
def manual() -> list[dict]:
    return json.loads(Path(__file__).with_name("knowledge.json").read_text(encoding="utf-8"))


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-zа-я0-9]{2,}", text.casefold().replace("ё", "е"))) - _STOP


def lookup(args: dict) -> list[dict]:
    query = str(args.get("query") or "")[:300].strip().lower().removeprefix("/kb#")
    lang = args.get("lang")
    if lang not in ("en", "ru"):
        lang = "ru" if re.search("[а-яё]", query) else "en"
    tokens = words(query)
    if not tokens:
        return []
    matches = []
    if str(args.get("query", "")).strip().startswith("/kb#") and not any(
        row["id"] == query for row in manual()
    ):
        return []
    for row in manual():
        if query == row["id"]:
            matches = [(100, row)]
            break
        title = words(" ".join([row["id"], *row["title"].values(), row.get("keywords", "")]))
        body = words(row["text"][lang])
        # Prefixes cover common Russian case endings, exact titles dominate.
        score = 15 if row["id"] in tokens else 0
        for word in tokens:
            prefix = word[:-2] if len(word) >= 6 and re.search("[а-я]", word) else word
            if word in title:
                score += 12
            elif len(prefix) >= 4 and any(w.startswith(prefix) for w in title):
                score += 8
            elif word in body:
                score += 2
            elif len(prefix) >= 4 and any(w.startswith(prefix) for w in body):
                score += 1
        if score:
            matches.append((score, row))
    matches.sort(key=lambda pair: -pair[0])
    out = []
    for score, row in matches[:3]:
        if score < matches[0][0] / 3:
            break
        text = row["text"][lang]
        start = max(0, int(args.get("offset") or 0))
        length = 5400 if len(matches) == 1 else 2300
        if not start and len(text) > length and query != row["id"]:
            lines = text.splitlines(keepends=True)
            best = max(range(len(lines)), key=lambda i: len(words(lines[i]) & tokens))
            start = max(0, sum(map(len, lines[:best])) - 300)
        if start >= len(text):
            continue
        out.append({"id": row["id"], "title": row["title"][lang], "url": "/kb#" + row["id"],
                    "offset": start, "text": text[start:start + length],
                    "next_offset": start + length if start + length < len(text) else None})
    return out
