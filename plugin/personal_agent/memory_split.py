"""Tidy passes for memory files that outgrew recall. Dry runs by default; nothing here commits.

A project file grows at the bottom of each section, so after months its Status and Numbers hold many superseded lines
beside the current ones; and a lessons file collects the same conclusion restated in new words.

* ``age_project`` moves Status and Numbers facts older than ``keep_days`` into an Old section (pinned lines and
  Decisions stay). The per-turn digest reads only the live sections, so Old stays on file without crowding a turn.
* ``merge_lessons`` folds each restated lesson into the first lesson that says it, counting the times ("agent x3").

Run by hand: ``python -m personal_agent.memory_split`` reports what would change; ``--apply`` writes it.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import glob
import json
import os
import sys
from typing import Dict, List, Optional, Tuple

from . import memory_store
from .memory_store import Store, fact_line, join_sections, parse, parse_fact, render, sections

KEEP_DAYS = 14               # Status and Numbers facts older than this move to Old (the digest shows the newest 4)
AGING = ("status", "numbers")


def _sizes(parts: List[Tuple[str, List[str]]]) -> Dict[str, list]:
    """{heading: [facts, characters]} for a summary line."""
    return {heading: [sum(1 for line in lines if parse_fact(line)), sum(len(line) for line in lines if line.strip())]
            for heading, lines in parts if heading}


def _age(line: str) -> Optional[int]:
    day = memory_store.fact_date(line)
    try:
        return (_dt.date.fromisoformat(memory_store.today()) - _dt.date.fromisoformat(day)).days if day else None
    except ValueError:
        return None


def _section(parts: List[Tuple[str, List[str]]], heading: str) -> List[str]:
    for title, lines in parts:
        if title.lower() == heading.lower():
            return lines
    parts.append((heading, []))
    return parts[-1][1]


def age_project(path: str, dry_run: bool = True, keep_days: int = KEEP_DAYS) -> dict:
    """Re-section one project file: Status and Numbers facts older than ``keep_days`` go to Old."""
    with open(path, "r", encoding="utf-8") as handle:
        meta, body = parse(handle.read())
    parts = sections(body)
    before = _sizes(parts)
    old: List[str] = []
    for heading, lines in parts:
        if heading.lower() not in AGING:
            continue
        kept = []
        for line in lines:
            fact = parse_fact(line)
            age = _age(line) if fact else None
            if fact and not fact["pinned"] and age is not None and age > keep_days:
                old.append(line)
            else:
                kept.append(line)
        lines[:] = kept
    if old:
        target = _section(parts, "Old")
        target[:] = sorted([line for line in target if line.strip()] + old, key=memory_store.fact_date)
    parts = [(h, lines) for h, lines in parts if h or any(x.strip() for x in lines)]
    written = not dry_run and bool(old)
    if written:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(render(dict(meta, updated=memory_store.today()), join_sections(parts)))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    return {"file": path, "before": before, "after": _sizes(parts), "moved": len(old), "written": written}


def _merged(facts: List[dict]) -> Tuple[List[dict], int]:
    """Lessons in file order with each restatement folded into the first lesson that says it."""
    kept: List[dict] = []
    merged = 0
    for fact in facts:
        new = memory_store.content_words(fact["text"])
        same = next((k for k in kept if len(new) >= 4 and len(new & memory_store.content_words(k["text"]))
                     / len(new) >= memory_store.LESSON_SHARE), None)
        if same is None:
            kept.append(dict(fact, count=1))
            continue
        merged += 1
        same["count"] += 1
        same["date"] = max(same["date"], fact["date"])
        same["pinned"] = same["pinned"] or fact["pinned"]
    return kept, merged


def merge_lessons(dry_run: bool = True, store: Optional[Store] = None) -> dict:
    """Fold restated lessons in lessons.md into one line each; with ``dry_run`` False, rewrite the file."""
    st = store or memory_store.store()
    facts = st.facts("lessons.md") if "lessons.md" in st.files() else []
    kept, merged = _merged(facts)
    out = {"lessons": len(facts), "kept": len(kept), "merged": merged, "written": False,
           "most_restated": [f"x{lesson['count']}: {lesson['text'][:90]}"
                             for lesson in sorted(kept, key=lambda lesson: -lesson["count"])[:3]
                             if lesson["count"] > 1]}
    if dry_run or not merged:
        return out
    by_section: Dict[str, List[str]] = {}
    for lesson in kept:
        base = memory_store.AGENT_SOURCE if not lesson["source"] else lesson["source"].rsplit(" x", 1)[0]
        source = base + (f" x{lesson['count']}" if lesson["count"] > 1 else "")
        by_section.setdefault(lesson["section"] or "Lessons", []).append(
            fact_line(lesson["text"], source, lesson["date"] or memory_store.today(), pinned=lesson["pinned"]))
    with st.locked():
        meta, _ = parse(st._read("lessons.md"))
        st._write("lessons.md", render(dict(meta, updated=memory_store.today()),
                                       join_sections(list(by_section.items()))))
        st.write_index()
        st.write_views()
    return dict(out, written=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Tidy memory files that outgrew recall (a dry run by default).")
    parser.add_argument("--apply", action="store_true", help="write the changes instead of only reporting them")
    parser.add_argument("--keep-days", type=int, default=KEEP_DAYS)
    args = parser.parse_args(argv)
    store = memory_store.store()
    folder = os.path.join(store.path, memory_store.PROJECTS)
    report = {"projects": [age_project(path, dry_run=not args.apply, keep_days=args.keep_days)
                           for path in sorted(glob.glob(os.path.join(folder, "*.md")))],
              "lessons": merge_lessons(dry_run=not args.apply, store=store)}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
