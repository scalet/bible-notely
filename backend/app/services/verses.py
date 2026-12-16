"""Referências faladas na transcrição e o texto ARC no intervalo em que são lidas.

A redação vem do cache/busca já usado pelo PDF (`bible.py`). Sem o texto ARC
o versículo não entra na tela: não mostramos a paráfrase do Whisper como se
fosse a Almeida.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.app.services.obsidian import _ALIASES, _canonical, _fold
from backend.app.services.textnorm import content_tokens, overlap_score

_BOOK_RE = "|".join(sorted((re.escape(alias) for alias in _ALIASES), key=len, reverse=True))
_UNITS = (
    "dois|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|"
    "catorze|quatorze|quinze|dezesseis|dezasseis|dezessete|dezoito|dezenove|dezanove"
)
_TENS = "vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa"
_UNIT_VALUE = {
    "um": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13,
    "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezasseis": 16,
    "dezessete": 17, "dezoito": 18, "dezenove": 19, "dezanove": 19,
}
_TEN_VALUE = {
    "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
    "setenta": 70, "oitenta": 80, "noventa": 90,
}
_NUMBER_WORD = re.compile(
    rf"\b(?:cento(?:\s+e\s+(?:{_TENS})(?:\s+e\s+(?:{_UNITS}|um))?)?|cem|"
    rf"(?:{_TENS})(?:\s+e\s+(?:{_UNITS}|um))|(?:{_UNITS})|(?<=capitulo )um|(?<=versiculo )um)\b"
)
_REF = re.compile(
    rf"(?<![\w])(?P<book>(?:[123]\s?)?(?:{_BOOK_RE}))\.?\s+"
    rf"(?:cap(?:itulo)?\s+)?"
    rf"(?P<ch>\d{{1,3}})"
    rf"(?:(?:\s*[,:]\s*(?:vers(?:iculo|o)s?\s+)?|\.(?=\d)|\s+vers(?:iculo|o)s?\s+)"
    rf"(?P<vlist>\d{{1,3}}(?:\s*(?:e|a|ate|-|–)\s*\d{{1,3}})*))?"
    rf"(?![\w])"
)
# "6 Zacarias" / "capítulo 6 de Zacarias": o capítulo vem antes do livro. Só vale como
# capítulo sem versículo (o professor diz depois "a partir do verso 9").
_REF_REV = re.compile(
    rf"(?<![\w])(?:cap(?:itulo)?\s+)?(?P<ch>\d{{1,3}})\s+(?:de\s+)?(?P<book>(?:{_BOOK_RE}))\.?(?![\w])"
)
_FROM_VERSE = re.compile(r"a\s+partir\s+d[oe]s?\s+vers(?:iculo|o)s?\s+(?P<fv>\d{1,3})")
# Segmentos vizinhos que formam uma frase só: o Whisper corta "1 Samuel" / "capítulo 2, versículo 35".
_JOIN_SPAN = 15.0
_JOIN_MAX = 4
# Depois de anunciar o texto o professor espera os irmãos abrirem a Bíblia antes de ler.
_READ_REACH = 150.0
_REF_GAP = 120.0
_MAX_CHAPTER_VERSES = 16
_LINE = re.compile(r"^\[(\d+):(\d{2}):(\d{2})\]\s*(.*)$")


@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class SpokenRef:
    book: str
    chapter: int
    verses: str
    at: float


@dataclass
class VerseCue:
    start: float
    end: float
    title: str
    body: str


def _number_value(phrase: str) -> int | None:
    parts = phrase.split()
    if not parts:
        return None
    if parts[0] == "cem":
        return 100
    total = 0
    if parts[0] == "cento":
        total = 100
        parts = parts[2:] if len(parts) > 1 and parts[1] == "e" else parts[1:]
    if not parts:
        return total or None
    if parts[0] in _TEN_VALUE:
        total += _TEN_VALUE[parts[0]]
        if len(parts) >= 3 and parts[1] == "e" and parts[2] in _UNIT_VALUE:
            total += _UNIT_VALUE[parts[2]]
        return total
    if parts[0] in _UNIT_VALUE:
        return total + _UNIT_VALUE[parts[0]]
    return None


def spoken_numbers_to_digits(text: str) -> str:
    """Troca 'capítulo onze versículo vinte e cinco' por dígitos. O resto do texto fica."""
    folded = _fold(text)

    def replace(match: re.Match[str]) -> str:
        value = _number_value(match.group(0))
        return str(value) if value is not None else match.group(0)

    return _NUMBER_WORD.sub(replace, folded)


def _verse_spec(vlist: str | None) -> str:
    if not vlist:
        return ""
    numbers = [int(part) for part in re.findall(r"\d{1,3}", vlist)]
    if not numbers:
        return ""
    if len(numbers) == 1:
        return str(numbers[0])
    start, end = numbers[0], numbers[-1]
    if end < start:
        start, end = end, start
    return str(start) if start == end else f"{start}-{end}"


def parse_spoken_references(text: str) -> list[tuple[str, int, str]]:
    """(livro, capítulo, versículos) na ordem em que aparecem. Capítulo sem versículo fica com ''."""
    found: list[tuple[int, str, int, str]] = []
    prepared = spoken_numbers_to_digits(text)
    spans: list[tuple[int, int]] = []
    for match in _REF.finditer(prepared):
        book = _canonical(match.group("book"))
        if not book:
            continue
        verses = _verse_spec(match.group("vlist"))
        if len(match.group("book").strip(" 123.")) <= 3 and not verses:
            continue
        spans.append(match.span())
        found.append((match.start(), book, int(match.group("ch")), verses))
    for match in _REF_REV.finditer(prepared):
        if any(match.start() < end and start < match.end() for start, end in spans):
            continue
        book = _canonical(match.group("book"))
        if not book or len(match.group("book").strip(" 123.")) <= 3:
            continue
        found.append((match.start(), book, int(match.group("ch")), ""))
    found.sort(key=lambda item: item[0])
    return [(book, chapter, verses) for _pos, book, chapter, verses in found]


def _from_verse(text: str) -> int | None:
    match = _FROM_VERSE.search(spoken_numbers_to_digits(text))
    return int(match.group("fv")) if match else None


def parse_segments(transcript: str) -> list[Segment]:
    rows: list[Segment] = []
    for line in (transcript or "").splitlines():
        match = _LINE.match(line.strip())
        if not match:
            continue
        hours, minutes, seconds, text = match.groups()
        if not text.strip():
            continue
        start = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
        rows.append(Segment(start=float(start), end=float(start), text=text.strip()))
    for index, segment in enumerate(rows):
        if index + 1 < len(rows):
            segment.end = max(rows[index + 1].start, segment.start + 1)
        else:
            segment.end = segment.start + max(4.0, min(20.0, len(segment.text) / 8))
    return rows


def _expand(spec: str) -> list[int]:
    numbers: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            if start.isdigit() and end.isdigit():
                numbers.extend(range(int(start), int(end) + 1))
        elif part.isdigit():
            numbers.append(int(part))
    return numbers


def _verse_search_window(verse: str) -> float:
    """Janela para achar o trecho lido; versículos longos precisam de mais do que 40s."""
    return max(40.0, min(180.0, 20 + len(verse) / 8))


def _verse_duration(verse: str) -> float:
    """Duração de recuo quando o alinhamento não acha o segmento."""
    return max(8.0, min(90.0, 4 + len(verse) / 12))


def _clamp(start: float, end: float, floor: float = 6.0, ceiling: float = 22.0) -> tuple[float, float]:
    if end < start + floor:
        end = start + floor
    if end > start + ceiling:
        end = start + ceiling
    return start, end


def _align(segments: list[Segment], origin: float, until: float, verse: str) -> tuple[float, float]:
    wanted = content_tokens(verse)
    best: Segment | None = None
    best_score = 0.0
    for segment in segments:
        if segment.start < origin - 1 or segment.start > until:
            continue
        score = overlap_score(content_tokens(segment.text), wanted)
        if score > best_score:
            best_score = score
            best = segment
    if best is not None and best_score >= 0.34:
        ceiling = max(22.0, min(90.0, 6 + len(verse) / 12))
        return _clamp(best.start, best.end, ceiling=ceiling)
    return origin, origin + _verse_duration(verse)


def _phrase_in_order(haystack: list[str], needle: list[str]) -> bool:
    if not needle:
        return False
    pos = 0
    for token in haystack:
        if token == needle[pos]:
            pos += 1
            if pos == len(needle):
                return True
    return False


def _paraphrase_cluster(window_tokens: list[str], verse_tokens: list[str]) -> bool:
    """Três palavras do versículo, na ordem dele, coladas na fala: paráfrase de quem não termina o verso."""
    first_at: dict[str, int] = {}
    for position, token in enumerate(verse_tokens):
        first_at.setdefault(token, position)
    for start in range(len(window_tokens)):
        run: list[int] = []
        for token in window_tokens[start : start + 5]:
            if token in first_at and first_at[token] not in run:
                run.append(first_at[token])
        if len(run) >= 3 and run == sorted(run) and run[-1] - run[0] <= 6:
            return True
    return False


def _quotes_verse(window_tokens: list[str], verse: str, *, min_shared: int = 3, min_score: float = 0.4) -> bool:
    tokens = content_tokens(verse)
    shared = len(set(window_tokens) & set(tokens))
    score = overlap_score(window_tokens, tokens)
    if shared >= max(4, min_shared) and score >= min_score:
        return True
    if shared < min_shared or len(tokens) < 3:
        return False
    if _paraphrase_cluster(window_tokens, tokens):
        return True
    for index in range(len(tokens) - 2):
        if _phrase_in_order(window_tokens, tokens[index : index + 3]):
            return True
    return False


def _items_from_passage(passage: dict | None) -> list[tuple[int, str]]:
    if not passage:
        return []
    items = []
    for item in passage.get("items") or []:
        text = str(item.get("text") or "").strip()
        if text:
            items.append((int(item["n"]), text))
    return items


def _joined_windows(segments: list[Segment]) -> list[tuple[float, str]]:
    """Cada segmento sozinho e junto dos vizinhos próximos, para a referência cortada em linhas."""
    windows: list[tuple[float, str]] = []
    for index, segment in enumerate(segments):
        windows.append((segment.start, segment.text))
        parts = [segment.text]
        for follow in segments[index + 1 : index + _JOIN_MAX]:
            if follow.start - segment.start > _JOIN_SPAN:
                break
            parts.append(follow.text)
            windows.append((segment.start, " ".join(parts)))
    return windows


@dataclass
class _Mention:
    book: str
    chapter: int
    verses: str
    first: float
    last: float
    from_verse: int | None = None


def _collect_mentions(segments: list[Segment]) -> list[_Mention]:
    """Referências ditas, sem repetir a mesma passagem vista em linhas vizinhas."""
    raw: list[tuple[float, str, int, str]] = []
    for at, text in _joined_windows(segments):
        for book, chapter, verses in parse_spoken_references(text):
            raw.append((at, book, chapter, verses))
    raw.sort(key=lambda item: item[0])
    mentions: list[_Mention] = []
    for at, book, chapter, verses in raw:
        if verses:
            if any(
                m.verses == verses and (m.book, m.chapter) == (book, chapter) and at - m.last <= 20
                for m in mentions
            ):
                continue
            mentions.append(_Mention(book, chapter, verses, at, at))
            continue
        # Capítulo sem versículo: o anúncio se repete ("Zacarias 6", "6 Zacarias") antes da leitura.
        same = next(
            (
                m
                for m in reversed(mentions)
                if not m.verses and (m.book, m.chapter) == (book, chapter) and at - m.last <= _REF_GAP
            ),
            None,
        )
        if same:
            same.last = max(same.last, at)
        else:
            mentions.append(_Mention(book, chapter, "", at, at))
    # Já existe leitura com versículo dito na mesma hora: o capítulo solto é só o anúncio dela.
    mentions = [
        m
        for m in mentions
        if m.verses
        or not any(
            o.verses and (o.book, o.chapter) == (m.book, m.chapter) and abs(o.first - m.first) <= 30
            for o in mentions
        )
    ]
    for mention in mentions:
        if mention.verses:
            continue
        for segment in segments:
            if mention.first <= segment.start <= mention.last + _REF_GAP:
                found = _from_verse(segment.text)
                if found:
                    mention.from_verse = found
                    mention.last = max(mention.last, segment.start)
                    break
    return mentions


def _read_verses(
    segments: list[Segment], mention: _Mention, chapter_text: dict[int, str]
) -> list[tuple[int, str, float]]:
    """Versículos do capítulo lidos depois do anúncio: (número, texto, segundo em que são lidos)."""
    until = mention.last + _READ_REACH
    inside = [s for s in segments if mention.first <= s.start <= until]
    hits: list[tuple[int, str, float]] = []
    for number, text in sorted(chapter_text.items()):
        if mention.from_verse and int(number) < mention.from_verse:
            continue
        # Só vale se um trecho curto (a linha e as seguintes) cita o versículo.
        wanted = content_tokens(text)
        scored: list[tuple[float, float]] = []
        for index, segment in enumerate(inside):
            window = [segment]
            for follow in inside[index + 1 : index + 4]:
                if follow.start - segment.start > 25:
                    break
                window.append(follow)
            tokens = content_tokens(" ".join(item.text for item in window))
            if not _quotes_verse(tokens, text):
                continue
            scored.append((float(len(set(tokens) & set(wanted))), segment.start))
        if scored:
            # A mesma passagem costuma ser repetida e comentada depois: vale a primeira leitura boa
            # (mais palavras em comum, não a maior fração, que favorece trechos curtos).
            top = max(score for score, _at in scored)
            at = min(at for score, at in scored if score >= top * 0.75)
            hits.append((int(number), text, at))
    return hits[:_MAX_CHAPTER_VERSES]


def detect_verse_cues(transcript: str, *, load_passage, fetch_chapter) -> list[VerseCue]:
    """Uma faixa por versículo, no trecho em que ele é citado ou lido."""
    segments = parse_segments(transcript)
    cues: list[VerseCue] = []
    seen: set[tuple[str, int, int]] = set()

    def add(book: str, chapter: int, number: int, text: str, origin: float) -> None:
        key = (book, chapter, number)
        if key in seen:
            return
        seen.add(key)
        start, end = _align(segments, origin, origin + _verse_search_window(text), text)
        cues.append(VerseCue(start=start, end=end, title=f"{book} {chapter}:{number}", body=text))

    # Um instante da fala lê uma passagem só: quem tem versículo ou "a partir do" dito vai primeiro
    # e o capítulo solto de outro lugar ("Zacarias 12, 13, 14" na enumeração) não toma a mesma fala.
    claimed: list[tuple[str, int, float]] = []
    ordered = sorted(
        _collect_mentions(segments), key=lambda m: (0 if (m.verses or m.from_verse) else 1, m.first)
    )
    for mention in ordered:
        if mention.verses:
            for number, text in _items_from_passage(load_passage(mention.book, mention.chapter, mention.verses)):
                add(mention.book, mention.chapter, number, text, mention.first)
            continue
        chapter_text = fetch_chapter(mention.book, mention.chapter) or {}
        for number, text, at in _read_verses(segments, mention, chapter_text):
            if any((b, c) != (mention.book, mention.chapter) and abs(at - t) < 20 for b, c, t in claimed):
                continue
            claimed.append((mention.book, mention.chapter, at))
            add(mention.book, mention.chapter, number, text, at)
    cues.sort(key=lambda cue: (cue.start, cue.title))
    packed: list[VerseCue] = []
    for cue in cues:
        if packed and cue.start < packed[-1].end:
            packed[-1].end = max(packed[-1].start + 3, cue.start)
        if cue.end - cue.start >= 2:
            packed.append(cue)
    return packed
