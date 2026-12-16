import unittest

from backend.app.services.verses import detect_verse_cues, parse_spoken_references

SAMUEL = {
    35: "E eu suscitarei para mim um sacerdote fiel, que procederá segundo o que está no meu coração e na minha alma.",
}
ZACARIAS = {
    9: "E veio a mim a palavra do Senhor, dizendo:",
    10: "Toma dos do cativeiro, de Heldai, de Tobias e de Jedaías, e vem tu no mesmo dia, e entra na casa de Josias, filho de Sofonias.",
    11: "Toma, digo, prata e ouro, e faze coroas, e põe-nas na cabeça de Josué, filho de Jozadaque, sumo sacerdote.",
}
SALMOS = {
    11: "Porque aos seus anjos dará ordem a teu respeito, para te guardarem em todos os teus caminhos.",
    12: "Eles te sustentarão nas suas mãos, para que não tropeces com o teu pé em pedra.",
}
CHAPTERS = {("1 Samuel", 2): SAMUEL, ("Zacarias", 6): ZACARIAS, ("Salmos", 91): SALMOS}


def load_passage(book, chapter, verses):
    text = CHAPTERS.get((book, chapter)) or {}
    wanted = []
    for part in verses.split(","):
        low, _, high = part.partition("-")
        wanted.extend(range(int(low), int(high or low) + 1))
    return {"items": [{"n": n, "text": text[n]} for n in wanted if n in text]}


def fetch_chapter(book, chapter):
    return CHAPTERS.get((book, chapter)) or {}


def titles(transcript):
    cues = detect_verse_cues(transcript, load_passage=load_passage, fetch_chapter=fetch_chapter)
    return [cue.title for cue in cues], cues


class ParseTest(unittest.TestCase):
    def test_book_and_chapter_verse_on_separate_lines(self) -> None:
        joined = "1 Samuel capítulo 2, versículo 35"
        self.assertEqual(parse_spoken_references(joined), [("1 Samuel", 2, "35")])

    def test_chapter_before_book(self) -> None:
        self.assertEqual(parse_spoken_references("6 Zacarias é a partir do verso 9"), [("Zacarias", 6, "")])

    def test_repeated_announcement_is_not_chapter_dot_verse(self) -> None:
        self.assertEqual(parse_spoken_references("em Zacarias 6. 6 Zacarias"), [("Zacarias", 6, ""), ("Zacarias", 6, "")])


class DetectTest(unittest.TestCase):
    def test_reference_split_across_whisper_segments(self) -> None:
        found, _ = titles(
            "[00:26:12] abrissem lá em\n[00:26:13] 1 Samuel\n[00:26:15] vamos\n"
            "[00:26:24] 1 Samuel\n[00:26:27] capítulo 2, versículo 35\n[00:26:29] aqui irmãos"
        )
        self.assertEqual(found, ["1 Samuel 2:35"])

    def test_reading_starts_long_after_the_announcement(self) -> None:
        transcript = "\n".join(
            [
                "[00:34:41] por gentileza, em Zacarias 6.",
                "[00:34:56] 6 Zacarias.",
                "[00:35:31] 6 Zacarias é a partir do verso 9",
                "[00:35:35] Esse trecho aqui tem muitas informações.",
                "[00:35:59] e a palavra do Senhor veio a mim, dizendo",
                "[00:36:19] recebe dos que foram levados cativos",
                "[00:36:26] de Heldai, de Tobias e de Jedaías",
                "[00:36:38] recebe, digo, prata e ouro e faze coroas",
                "[00:36:41] e põe na cabeça de Josué filho de Jozadaque sumo sacerdote",
            ]
        )
        found, cues = titles(transcript)
        self.assertEqual(found, ["Zacarias 6:9", "Zacarias 6:10", "Zacarias 6:11"])
        self.assertGreaterEqual(cues[0].start, 35 * 60 + 58)

    def test_paraphrase_still_shows_full_verse(self) -> None:
        found, cues = titles(
            "[00:45:02] de Salmo 91\n[00:45:03] aos seus anjos, dará o seu respeito\n"
            "[00:45:06] para que não trouxessem. Ele não mudou\n[00:45:08] nada, uma palavra, só o contexto"
        )
        self.assertEqual(found, ["Salmos 91:11"])
        self.assertEqual(cues[0].body, SALMOS[11])

    def test_spoken_verse_range_gives_one_cue_per_verse(self) -> None:
        found, _ = titles("[00:10:00] Salmo 91, versículo 11 e 12\n[00:10:10] vamos ler")
        self.assertEqual(found, ["Salmos 91:11", "Salmos 91:12"])


if __name__ == "__main__":
    unittest.main()
