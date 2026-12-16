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
# "João 3. 16": o Whisper põe ponto no lugar de dois-pontos. Não vale quando o número é o
# capítulo repetido do anúncio seguinte ("Zacarias 6. 6 Zacarias") ou o número de um livro ("Salmos 23. 1 Coríntios").
_DOT_VERSE = (
    rf"\.\s*(?=\d{{1,3}}(?!\d))(?!(?:{_BOOK_RE})(?![\w]))"
    rf"(?!\d{{1,3}}\s+(?:de\s+)?(?:{_BOOK_RE})(?![\w]))"
)
_REF = re.compile(
    rf"(?<![\w])(?P<book>(?:[123]\s?)?(?:{_BOOK_RE}))\.?\s+"
    rf"(?:cap(?:itulo)?\s+)?"
    rf"(?P<ch>\d{{1,3}})"
    rf"(?:(?:\s*[,:]\s*(?:vers(?:iculo|o)s?\s+)?|{_DOT_VERSE}|\s+vers(?:iculo|o)s?\s+)"
    rf"(?P<vlist>\d{{1,3}}(?:\s*(?:e|a|ao|ate|-|–)\s*(?:vers(?:iculo|o)s?\s+)?\d{{1,3}})*))?"
    rf"(?![\w])"
)
# "6 Zacarias" / "capítulo 6 de Zacarias": o capítulo vem antes do livro. Só vale como
# capítulo sem versículo (o professor diz depois "a partir do verso 9").
_REF_REV = re.compile(
    rf"(?<![\w])(?:cap(?:itulo)?\s+)?(?P<ch>\d{{1,3}})\s+(?:de\s+)?(?P<book>(?:{_BOOK_RE}))\.?(?![\w])"
    rf"(?!\s*,\s*\d{{1,3}}\s*,\s*\d)"  # "12 de Zacarias, 13, 14": enumeração de capítulos, não leitura
)
_GENERIC = frozenset({"senhor", "deus", "palavra", "dizendo", "disse", "veio", "mim", "jesus", "cristo", "diz"})
_ONE_CHAPTER_BOOKS = {"Obadias", "Filemom", "2 João", "3 João", "Judas"}
# "do versículo 1 ao versículo 5", "de 1 a 5", "do 1 ao 5": a faixa anunciada depois do capítulo.
_RANGE_VERSES = re.compile(
    r"(?:\b(?:de|do|dos|desde)\s+(?:vers(?:iculo|o)s?\s+)?|\bvers(?:iculo|o)s?\s+)"
    r"(?P<lo>\d{1,3})\s+(?:ao|a|ate|e)\s+(?:o\s+)?(?:vers(?:iculo|o)s?\s+)?(?P<hi>\d{1,3})(?!\d)"
)
_RANGE_SPAN = 40.0
_CHAPTER_WORD = re.compile(r"\bcap(?:itulo)?\s+(\d{1,3})\b")
_WONT_READ = re.compile(r"\bnao\s+(?:vou|vamos|iremos|precisa(?:mos)?|da\s+para)\s+ler\b")
_FROM_VERSE = re.compile(r"a\s+partir\s+d[oe]s?\s+vers(?:iculo|o)s?\s+(?P<fv>\d{1,3})")
# Segmentos vizinhos que formam uma frase só: o Whisper corta "1 Samuel" / "capítulo 2, versículo 35".
_JOIN_SPAN = 15.0
_JOIN_MAX = 4
# Depois de anunciar o texto o professor espera os irmãos abrirem a Bíblia antes de ler.
_READ_REACH = 150.0
_NEAR_REACH = 50.0
# Versículo dito: o professor segue lendo logo em seguida; mais longe já é comentário.
_SINGLE_REACH = 30.0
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
    priority: int = 1  # 0: o versículo que o professor disse; ganha de quem foi achado em volta
    order: tuple[int, int] = (0, 0)  # (capítulo, versículo)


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
        chapter = int(match.group("ch"))
        if book in _ONE_CHAPTER_BOOKS and chapter > 1 and not verses:
            chapter, verses = 1, str(chapter)  # "2 João 8" é o versículo 8 do único capítulo
        spans.append(match.span())
        found.append((match.start(), book, chapter, verses))
    for match in _REF_REV.finditer(prepared):
        if any(match.start() < end and start < match.end() for start, end in spans):
            continue
        book = _canonical(match.group("book"))
        if not book or len(match.group("book").strip(" 123.")) <= 3:
            continue
        # "2 João" é o livro, não o capítulo 2 de João.
        if int(match.group("ch")) in (1, 2, 3) and _canonical(f"{match.group('ch')} {match.group('book')}"):
            continue
        found.append((match.start(), book, int(match.group("ch")), ""))
    found.sort(key=lambda item: item[0])
    return [(book, chapter, verses) for _pos, book, chapter, verses in found]


def _verse_range(text: str) -> str | None:
    match = _RANGE_VERSES.search(spoken_numbers_to_digits(text))
    if not match:
        return None
    low, high = int(match.group("lo")), int(match.group("hi"))
    if not 0 < low < high:
        return None
    # "versículos 22 e 23" são dois; "de 1 a 40" é faixa.
    joiner = match.group(0)[match.start("lo") - match.start() + len(match.group("lo")) :].split()[0]
    return f"{low}-{high}" if high - low < (4 if joiner == "e" else 40) else None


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
    return _align_found(segments, origin, until, verse) or (origin, origin + _verse_duration(verse))


def _align_found(segments: list[Segment], origin: float, until: float, verse: str) -> tuple[float, float] | None:
    """Trecho da fala que reproduz o versículo, ou None se nenhuma linha chega perto."""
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
    return None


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


def _dense_run(window_tokens: list[str], verse_tokens: list[str], size: int, span: int) -> bool:
    """`size` palavras do versículo, na ordem dele, dentro de `span` palavras seguidas da fala."""
    for index in range(len(verse_tokens) - size + 1):
        needle = verse_tokens[index : index + size]
        # Palavras genéricas só identificam o versículo quando a fala começa por ele.
        if index > 0 and sum(1 for token in needle if token not in _GENERIC) < 2:
            continue
        for start in range(len(window_tokens)):
            if window_tokens[start] == needle[0] and _phrase_in_order(window_tokens[start : start + span], needle):
                return True
    return False


def _quotes_verse(window_tokens: list[str], verse: str, *, min_shared: int = 3, min_score: float = 0.4,
                  strong: bool = False) -> bool:
    """O trecho falado cita o versículo. `strong` pede uma citação de verdade (leitura), não um comentário."""
    tokens = content_tokens(verse)
    common = set(window_tokens) & set(tokens)
    shared = len(common)
    score = overlap_score(window_tokens, tokens)
    generic_only = len(tokens) >= 4 and len(common - _GENERIC) < 2
    if generic_only and not strong:
        return False  # só palavras que abrem metade da Bíblia ("veio a mim a palavra do Senhor, dizendo")
    if strong:
        if shared >= 5 and score >= 0.5 and not generic_only:
            return True
        if len(tokens) >= 4 and shared >= 4 and _dense_run(window_tokens, tokens, 4, 7):
            return True
        return shared >= 4 and not generic_only and _paraphrase_cluster(window_tokens, tokens)
    if shared >= max(4, min_shared) and score >= min_score:
        return True
    if shared < min_shared or len(tokens) < 3:
        return False
    for index in range(len(tokens) - 2):
        needle = tokens[index : index + 3]
        # "palavra do Senhor ... dizendo" abre metade da Bíblia: três palavras assim não identificam o versículo.
        if sum(1 for token in needle if token not in _GENERIC) >= 2 and _phrase_in_order(window_tokens, needle):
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


def _joined_windows(segments: list[Segment]) -> list[tuple[float, str, bool]]:
    """Cada segmento sozinho e junto dos vizinhos próximos, para a referência cortada em linhas.

    O terceiro item diz se a janela é um segmento só (a referência foi dita naquela linha).
    """
    windows: list[tuple[float, str, bool]] = []
    for index, segment in enumerate(segments):
        windows.append((segment.start, segment.text, True))
        parts = [segment.text]
        for follow in segments[index + 1 : index + _JOIN_MAX]:
            if follow.start - segment.start > _JOIN_SPAN:
                break
            parts.append(follow.text)
            windows.append((segment.start, " ".join(parts), False))
    return windows


@dataclass
class _Mention:
    book: str
    chapter: int
    verses: str
    first: float
    last: float
    from_verse: int | None = None
    announced: tuple[float, ...] = ()


def _collect_mentions(segments: list[Segment]) -> list[_Mention]:
    """Referências ditas, sem repetir a mesma passagem vista em linhas vizinhas."""
    raw: list[tuple[float, str, int, str]] = []
    said_here: set[tuple[float, str, int]] = set()  # referências ditas numa linha só
    for at, text, single in _joined_windows(segments):
        for book, chapter, verses in parse_spoken_references(text):
            raw.append((at, book, chapter, verses))
            if single:
                said_here.add((at, book, chapter))
    raw.sort(key=lambda item: item[0])

    def near(at: float, book: str, chapter: int, *, ranged: bool) -> list[str]:
        return [
            verses
            for rat, rbook, rchapter, verses in raw
            if verses
            and (("-" in verses or "," in verses) == ranged)
            and (rbook, rchapter) == (book, chapter)
            and abs(rat - at) <= 30
        ]

    def range_after(at: float, book: str, chapter: int) -> str:
        """Faixa dita logo depois de `at` que pertence a esta passagem.

        Vale só se nenhuma outra passagem (outro livro ou capítulo, também sem o livro: "capítulo 5")
        foi dita antes da faixa, e se o professor não disse que não vai lê-la.
        """
        rows = [s for s in segments if at <= s.start <= at + _RANGE_SPAN]

        def other_passage(texts: list[str]) -> bool:
            for text in texts:
                if any((b, c) != (book, chapter) for b, c, _v in parse_spoken_references(text)):
                    return True
                if any(int(n) != chapter for n in _CHAPTER_WORD.findall(spoken_numbers_to_digits(text))):
                    return True
            return False

        for index, row in enumerate(rows):
            # A faixa pode vir cortada em duas linhas ("versículo 1" / "ao versículo 5").
            for upto in (index + 1, index + 2):
                span = rows[index:upto]
                found = _verse_range(" ".join(r.text for r in span))
                if not found:
                    continue
                if other_passage([r.text for r in rows[:upto]]):
                    return ""
                around = " ".join(r.text for r in rows[max(0, index - 1) : upto + 3] if r.start - row.start <= 15)
                return "" if _WONT_READ.search(_fold(around)) else found
        return ""

    mentions: list[_Mention] = []
    for at, book, chapter, verses in raw:
        # Capítulo anunciado e faixa dita logo depois ("Romanos 5 ... do versículo 1 ao 5"): leitura de faixa.
        verses = verses or range_after(at, book, chapter)
        if verses:
            if any(
                m.verses == verses and (m.book, m.chapter) == (book, chapter) and at - m.last <= 20
                for m in mentions
            ):
                continue
            mentions.append(_Mention(book, chapter, verses, at, at))
            continue
        # Faixa dita na mesma hora ("Romanos 8, versículos 1 e 2"): o capítulo solto é só o anúncio dela.
        if near(at, book, chapter, ranged=True):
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
        exact = (at,) if (at, book, chapter) in said_here else ()
        if same:
            same.last = max(same.last, at)
            same.announced += exact
            continue
        mentions.append(_Mention(book, chapter, "", at, at, announced=exact))
    for mention in mentions:
        if mention.verses:
            continue
        if mention.from_verse:
            continue
        for segment in segments:
            if mention.first <= segment.start <= mention.last + _REF_GAP:
                found = _from_verse(segment.text)
                if found:
                    mention.from_verse = found
                    mention.last = max(mention.last, segment.start)
                    break
    return mentions


def _announcement_hits(
    segments: list[Segment],
    mention: _Mention,
    chapter_text: dict[int, str],
    reach: float | None = None,
    strong_reach: float = 0.0,
) -> list[tuple[int, str, float]]:
    """Leitura logo depois do anúncio: o trecho de 50 s citando o versículo, como a detecção sempre fez."""
    found: dict[int, tuple[str, float]] = {}
    # Sem linha própria para a referência (cortada entre segmentos): a janela começa antes dela.
    if reach is None:
        reach = _NEAR_REACH if mention.announced else _NEAR_REACH + _JOIN_SPAN
    for at in mention.announced or (mention.first,):
        window_tokens = content_tokens(" ".join(s.text for s in segments if at <= s.start <= at + reach))
        scored: list[tuple[float, int, str]] = []
        for number, text in chapter_text.items():
            if mention.from_verse and int(number) < mention.from_verse:
                continue
            if _quotes_verse(window_tokens, text):
                scored.append((overlap_score(window_tokens, content_tokens(text)), int(number), text))
        if not scored:
            # Paráfrase de quem não termina o versículo: só quando nada citou o texto de verdade.
            scored = [
                (overlap_score(window_tokens, content_tokens(text)), int(number), text)
                for number, text in chapter_text.items()
                if (not mention.from_verse or int(number) >= mention.from_verse)
                and len(set(window_tokens) & set(content_tokens(text))) >= 3
                and _paraphrase_cluster(window_tokens, content_tokens(text))
            ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        for _score, number, text in scored[:4]:
            found.setdefault(number, (text, at))
        if strong_reach > reach:
            # Mais longe do anúncio só vale leitura de verdade.
            far = content_tokens(" ".join(s.text for s in segments if at <= s.start <= at + strong_reach))
            quoted = [
                (overlap_score(far, content_tokens(text)), int(number), text)
                for number, text in chapter_text.items()
                if (not mention.from_verse or int(number) >= mention.from_verse)
                and _quotes_verse(far, text, strong=True)
            ]
            quoted.sort(key=lambda item: (-item[0], item[1]))
            for _score, number, text in quoted[:4]:
                found.setdefault(number, (text, at))
    return [(number, text, at) for number, (text, at) in sorted(found.items())]


def _read_verses(
    segments: list[Segment], mention: _Mention, chapter_text: dict[int, str]
) -> list[tuple[int, str, float, bool]]:
    """Versículos do capítulo lidos depois do anúncio: (número, texto, segundo, leitura forte).

    Até _NEAR_REACH do anúncio vale o critério de sempre. Mais adiante (o professor espera os irmãos
    abrirem a Bíblia) só vale uma citação forte, senão comentário sobre a passagem vira carta.
    """
    until = mention.last + _READ_REACH
    inside = [s for s in segments if mention.first <= s.start <= until]
    hits: dict[int, tuple[str, float]] = {}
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
            if not _quotes_verse(tokens, text, strong=True):
                continue
            scored.append((float(len(set(tokens) & set(wanted))), segment.start))
        if scored:
            # A mesma passagem costuma ser repetida e comentada depois: vale a primeira leitura boa
            # (mais palavras em comum, não a maior fração, que favorece trechos curtos).
            top = max(score for score, _at in scored)
            hits[int(number)] = (text, min(at for score, at in scored if score >= top * 0.75))
    strong = [(number, text, at) for number, (text, at) in sorted(hits.items())][:_MAX_CHAPTER_VERSES]
    near = _announcement_hits(segments, mention, chapter_text)
    return sorted([(*hit, True) for hit in strong] + [(*hit, False) for hit in near])


def _min_screen_time(text: str) -> float:
    """Tempo mínimo que a carta fica na tela (5 s por página de 3 linhas de 42 caracteres)."""
    return 5.0 * max(1, -(-len(text) // 126))


def _place_range(
    segments: list[Segment], items: list[tuple[int, str]], origin: float
) -> list[tuple[int, str, float, float]]:
    """Cada versículo da faixa onde ele é lido, na ordem. (número, texto, início, fim).

    O que a fala não reproduz entra logo depois do anterior (ou entre os vizinhos que acharam
    lugar), nunca no instante do anúncio, senão a faixa inteira empilha ali e o empacotamento só
    deixa o último.
    """
    found: list[tuple[float, float] | None] = []
    cursor = origin
    for index, (_number, text) in enumerate(items):
        window = _READ_REACH if cursor == origin else max(60.0, _verse_search_window(text))
        hit = _align_found(segments, cursor, cursor + window, text)
        found.append(hit)
        if hit:
            cursor = hit[0] + 1.0
    placed: list[tuple[int, str, float, float]] = []
    previous_start, previous_end = origin, origin + 8.0  # tempo de abrir a Bíblia
    index = 0
    while index < len(items):
        if found[index]:
            start, end = found[index]
            placed.append((*items[index], start, end))
            previous_start, previous_end = start, end
            index += 1
            continue
        run_end = index
        while run_end < len(items) and not found[run_end]:
            run_end += 1
        nxt = found[run_end][0] if run_end < len(items) else None
        count = run_end - index
        at = previous_end
        slot = 0.0
        if nxt is not None:
            if nxt <= at:  # o vizinho já começou: encaixa entre o começo do anterior e o dele
                at = max(previous_start + 2.0, min(at, nxt - 2.0 * count))
            slot = max(2.0, min(5.0, (nxt - at) / count))
        for number, text in items[index:run_end]:
            length = slot or max(_verse_duration(text), 5.0)
            placed.append((number, text, at, at + length))
            at += length
        previous_end = at
        index = run_end
    return placed


def detect_verse_cues(transcript: str, *, load_passage, fetch_chapter) -> list[VerseCue]:
    """Uma faixa por versículo, no trecho em que ele é citado ou lido."""
    segments = parse_segments(transcript)
    cues: list[VerseCue] = []
    seen: set[tuple[str, int, int]] = set()

    def push(book: str, chapter: int, number: int, text: str, start: float, end: float, priority: int) -> None:
        cues.append(
            VerseCue(start=start, end=end, title=f"{book} {chapter}:{number}", body=text,
                     priority=priority, order=(chapter, number))
        )

    def add(
        book: str, chapter: int, number: int, text: str, origin: float, reach: float = 0.0, priority: int = 1
    ) -> None:
        key = (book, chapter, number)
        if key in seen:
            return
        seen.add(key)
        start, end = _align(segments, origin, origin + max(reach, _verse_search_window(text)), text)
        push(book, chapter, number, text, start, end, priority)

    # Um instante da fala lê uma passagem só: quem tem versículo ou "a partir do" dito vai primeiro
    # e o capítulo solto de outro lugar ("Zacarias 12, 13, 14" na enumeração) não toma a mesma fala.
    claimed: list[tuple[str, int, float, bool]] = []
    ordered = sorted(
        _collect_mentions(segments), key=lambda m: (0 if m.verses else 1 if m.from_verse else 2, m.first)
    )
    for mention in ordered:
        if mention.verses:
            single = "-" not in mention.verses and "," not in mention.verses
            items = [
                (number, text)
                for number, text in _items_from_passage(load_passage(mention.book, mention.chapter, mention.verses))
                if (mention.book, mention.chapter, number) not in seen
            ]
            if single:
                # Um versículo anunciado costuma ser lido minutos depois ("Isaías 5, verso 1" ... "eu vou ler"):
                # a carta entra na hora da leitura, não na do anúncio.
                for number, text in items:
                    add(mention.book, mention.chapter, number, text, mention.first, _READ_REACH, priority=0)
                # Um versículo dito ("Salmo 126, versículo 3"): o professor segue lendo em volta dele.
                chapter_text = fetch_chapter(mention.book, mention.chapter) or {}
                for number, text, at in _announcement_hits(
                    segments, mention, chapter_text, _SINGLE_REACH, _NEAR_REACH + _JOIN_SPAN
                ):
                    add(mention.book, mention.chapter, number, text, at)
            else:
                for number, text, start, end in _place_range(segments, items, mention.first):
                    seen.add((mention.book, mention.chapter, number))
                    push(mention.book, mention.chapter, number, text, start, end, 0)
            continue
        chapter_text = fetch_chapter(mention.book, mention.chapter) or {}
        for number, text, at, strong in _read_verses(segments, mention, chapter_text):
            # Um instante da fala lê uma passagem só. Leitura forte não toma o lugar de outra; o que vem
            # do anúncio só cede à leitura de uma passagem que o professor disse por inteiro.
            other = [
                (b, c, t, explicit) for b, c, t, explicit in claimed if (b, c) != (mention.book, mention.chapter)
            ]
            if strong and any(abs(at - t) < 20 for _b, _c, t, _explicit in other):
                continue
            if strong:
                claimed.append((mention.book, mention.chapter, at, bool(mention.from_verse)))
            add(mention.book, mention.chapter, number, text, at)
    return _separate(cues)


def _separate(cues: list[VerseCue]) -> list[VerseCue]:
    """Duas cartas não começam juntas: a que o professor disse fica, a achada em volta vem depois.

    Quem começa a menos de 1,6 s da anterior mataria a outra no empacotamento; vai para depois do
    tempo mínimo da anterior. O que já estava separado não muda.
    """
    ordered = sorted(cues, key=lambda cue: (cue.start, cue.priority, cue.order))
    result: list[VerseCue] = []
    for cue in ordered:
        if result and cue.start < result[-1].start + 1.6:
            shift = result[-1].start + max(_min_screen_time(result[-1].body), 3.0) - cue.start
            cue.start += shift
            cue.end += shift
        if cue.end < cue.start + 2:
            continue
        if result and cue.start < result[-1].end:
            result[-1].end = max(result[-1].start + 3, cue.start)
        result.append(cue)
    return result
