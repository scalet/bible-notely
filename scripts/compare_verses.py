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
from backend.app.services.overlays import _verse_to_cues, pack_cues  # noqa: E402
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


def detect(module, transcript: str, loaders) -> list:
    load_passage, fetch_chapter = loaders
    return module.detect_verse_cues(transcript, load_passage=load_passage, fetch_chapter=fetch_chapter)


def cues_of(module, transcript: str, loaders) -> dict[str, float]:
    """título da carta -> segundo em que ela entra (saída crua do detector)."""
    return {cue.title: cue.start for cue in detect(module, transcript, loaders)}


def on_screen(module, transcript: str, loaders) -> dict[str, float]:
    """título -> primeiro segundo em que o versículo aparece no vídeo, depois do pack_cues."""
    raw = detect(module, transcript, loaders)
    cues = pack_cues([cue for item in raw for cue in _verse_to_cues(item)])
    shown: dict[str, float] = {}
    for cue in cues:
        shown.setdefault(cue.title, cue.start)
    return shown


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
        window = content_tokens(" ".join(s.text for s in segments if at - 5 <= s.start <= at + 55))
        shared = set(window) & set(wanted)
        if wanted and len(wanted) >= 4 and len(shared - new_verses._GENERIC) < 2:
            return "só palavras genéricas em comum (" + ", ".join(sorted(shared)) + ")"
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
    totals = {"raw": [0, 0, 0, 0], "screen": [0, 0, 0, 0]}  # perdidos, novos, aulas com perda, explicados
    unexplained: list[tuple[str, str, str]] = []
    for path in sorted(args.work.glob("*/*.txt")):
        if args.only and args.only not in path.parent.name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        views = {
            "raw": (cues_of(old, text, loaders), cues_of(new_verses, text, loaders)),
            "screen": (on_screen(old, text, loaders), on_screen(new_verses, text, loaders)),
        }
        lines: list[str] = []
        for name, label in (("raw", "detector"), ("screen", "NA TELA (após pack_cues)")):
            before, after = views[name]
            lost, added = sorted(set(before) - set(after)), sorted(set(after) - set(before))
            if not (lost or added):
                continue
            total = totals[name]
            total[0] += len(lost)
            total[1] += len(added)
            total[2] += bool(lost)
            lines.append(f"  [{label}] perdidos ({len(lost)}): {', '.join(lost) or '-'}")
            for title in lost:
                reason = explain_lost(title, before[title], text, loaders[1])
                if reason:
                    total[3] += 1
                else:
                    unexplained.append((name, path.parent.name, title))
                lines.append(f"    - {title}: {reason or 'SEM MOTIVO AUTOMÁTICO'}")
            lines.append(f"  [{label}] novos ({len(added)}): {', '.join(added) or '-'}")
        if lines:
            print(path.parent.name)
            print("\n".join(lines))
    for name, label in (("raw", "detector"), ("screen", "NA TELA")):
        lost, added, lectures, explained = totals[name]
        print(f"\nTOTAL {label}: {lost} perdidos em {lectures} aulas ({explained} com motivo automático); {added} novos")
    if unexplained:
        print("\nPerdidos sem motivo automático:")
        for name, lecture, title in unexplained:
            print(f"  [{name}] {lecture}: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
