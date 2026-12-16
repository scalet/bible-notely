#!/usr/bin/env python3
"""Compara o detector de versículos de uma revisão antiga (padrão: main) com o atual.

Roda os dois sobre todas as transcrições de work/*/*.txt e imprime, por aula, os
versículos perdidos e os novos. Usa o mesmo texto ARC (cache em data/bible) para os dois.

    python scripts/compare_verses.py [--old-ref main] [--only ID] [--offline]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import types
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.services import bible  # noqa: E402
from backend.app.services import verses as new_verses  # noqa: E402
from backend.app.services.textnorm import content_tokens, overlap_score  # noqa: E402

VERSES_PATH = "backend/app/services/verses.py"


def load_old(ref: str) -> types.ModuleType:
    source = subprocess.run(
        ["git", "show", f"{ref}:{VERSES_PATH}"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    module = types.ModuleType("verses_old")
    sys.modules["verses_old"] = module
    exec(compile(source, f"{ref}:{VERSES_PATH}", "exec"), module.__dict__)
    return module


def make_loaders(offline: bool):
    @lru_cache(maxsize=None)
    def chapter(book: str, number: int):
        if offline:
            return dict(bible._read_cache(book, number) or {})
        return dict(bible.fetch_chapter(book, number))

    def fetch_chapter(book, number):
        return chapter(book, number)

    def load_passage(book, number, spec):
        available = chapter(book, number)
        wanted = [n for n in new_verses._expand(spec) if n in available]
        return {"items": [{"n": n, "text": available[n]} for n in wanted]} if wanted else None

    return load_passage, fetch_chapter


def cues_of(module, transcript: str, loaders) -> dict[str, float]:
    """título da carta -> segundo em que ela entra."""
    load_passage, fetch_chapter = loaders
    cues = module.detect_verse_cues(transcript, load_passage=load_passage, fetch_chapter=fetch_chapter)
    return {cue.title: cue.start for cue in cues}


def keys(module, transcript: str, loaders) -> set[str]:
    return set(cues_of(module, transcript, loaders))


def explain_lost(title: str, at: float, transcript: str, fetch_chapter=None) -> str:
    """Motivo automático quando o professor disse a faixa e a carta antiga ficou fora dela."""
    book, _, tail = title.rpartition(" ")
    chapter, _, number = tail.partition(":")
    segments = new_verses.parse_segments(transcript)
    for mention in new_verses._collect_mentions(segments):
        if (mention.book, str(mention.chapter)) != (book, chapter):
            continue
        if mention.from_verse and int(number) < mention.from_verse and mention.first - 5 <= at <= mention.last + 150:
            return f"antes do versículo dito (a partir do {mention.from_verse})"
        if not mention.verses:
            continue
        if abs(mention.first - at) > 120 or ("-" not in mention.verses and "," not in mention.verses):
            continue
        low, _, high = mention.verses.partition("-")
        if high and not int(low) <= int(number) <= int(high):
            return f"fora da faixa dita ({mention.verses}) às {int(mention.first // 60)}:{int(mention.first % 60):02d}"
    if fetch_chapter:
        # Carta antiga sem nenhuma linha da fala que reproduza o versículo: só o anúncio a sustentava.
        verse = fetch_chapter(book, int(chapter)).get(int(number), "")
        wanted = content_tokens(verse)
        best = max(
            (overlap_score(content_tokens(s.text), wanted) for s in segments if at - 5 <= s.start <= at + 25),
            default=0.0,
        )
        if wanted and best < 0.34:
            return f"nenhuma linha da fala reproduz o versículo (melhor sobreposição {best:.2f})"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-ref", default="main")
    parser.add_argument("--only", help="trecho do nome da aula")
    parser.add_argument("--offline", action="store_true", help="só capítulos já em cache")
    parser.add_argument("--work", type=Path, default=ROOT / "work")
    args = parser.parse_args()

    old = load_old(args.old_ref)
    loaders = make_loaders(args.offline)
    lost_total, added_total, lectures_lost, explained = 0, 0, 0, 0
    unexplained: list[tuple[str, str]] = []
    for path in sorted(args.work.glob("*/*.txt")):
        if args.only and args.only not in path.parent.name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        before, after = cues_of(old, text, loaders), keys(new_verses, text, loaders)
        lost, added = sorted(set(before) - after), sorted(after - set(before))
        if not (lost or added):
            continue
        lost_total += len(lost)
        added_total += len(added)
        lectures_lost += bool(lost)
        print(f"{path.parent.name}\n  perdidos ({len(lost)}): {', '.join(lost) or '-'}")
        for title in lost:
            reason = explain_lost(title, before[title], text, loaders[1])
            if reason:
                explained += 1
            else:
                unexplained.append((path.parent.name, title))
            print(f"    - {title}: {reason or 'SEM MOTIVO AUTOMÁTICO'}")
        print(f"  novos    ({len(added)}): {', '.join(added) or '-'}")
    print(f"\nTOTAL: {lost_total} perdidos em {lectures_lost} aulas ({explained} com motivo automático); {added_total} novos")
    if unexplained:
        print("\nPerdidos sem motivo automático:")
        for name, title in unexplained:
            print(f"  {name}: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
