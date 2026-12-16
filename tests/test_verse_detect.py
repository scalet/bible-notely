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
ROMANOS5 = {
    1: "Tendo sido, pois, justificados pela fé, tenhamos paz com Deus por nosso Senhor Jesus Cristo;",
    2: "Pelo qual também temos entrada pela fé a esta graça, na qual estamos firmes, e nos gloriamos na esperança da glória de Deus.",
    3: "E não somente isto, mas também nos gloriamos nas tribulações, sabendo que a tribulação produz a paciência,",
    4: "e a paciência a experiência, e a experiência a esperança.",
    5: "E a esperança não traz confusão, porquanto o amor de Deus está derramado em nossos corações pelo Espírito Santo, que nos foi dado.",
    11: "E não somente isto, mas também nos gloriamos em Deus por nosso Senhor Jesus Cristo, pelo qual agora temos recebido a reconciliação.",
}
MATEUS28 = {
    19: "Portanto, ide, fazei discípulos de todas as nações, batizando-os em nome do Pai, e do Filho, e do Espírito Santo;",
    20: "Ensinando-os a guardar todas as coisas que eu vos tenho mandado; e eis que eu estou convosco todos os dias, até à consumação dos séculos. Amém.",
}
SALMOS126 = {
    2: "Então, a nossa boca se encheu de riso, e a nossa língua de cântico; então, se dizia entre os gentios: Grandes coisas fez o Senhor a estes.",
    3: "Grandes coisas fez o Senhor por nós, e por isso estamos alegres.",
}
DEUTERONOMIO21 = {
    1: "Se na terra que o Senhor teu Deus te dá para a possuíres, for achado algum morto, caído no campo, e não se souber quem o matou,",
    5: "Então, chegarão os sacerdotes, filhos de Levi, porque o Senhor teu Deus os escolheu para o servirem e para abençoarem em nome do Senhor.",
    22: "E, quando em alguém houver pecado digno de morte, e for morto, e o pendurares num madeiro,",
    23: "O seu cadáver não permanecerá toda a noite no madeiro, mas certamente o enterrarás no mesmo dia; porquanto o que é pendurado é maldito de Deus.",
}
CHAPTERS = {
    ("1 Samuel", 2): SAMUEL,
    ("Zacarias", 6): ZACARIAS,
    ("Salmos", 91): SALMOS,
    ("Romanos", 5): ROMANOS5,
    ("Mateus", 28): MATEUS28,
    ("Salmos", 126): SALMOS126,
    ("Deuteronômio", 21): DEUTERONOMIO21,
}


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


class ParseReferenceTest(unittest.TestCase):
    def test_numbered_book_is_not_a_chapter_of_the_plain_book(self) -> None:
        self.assertEqual(parse_spoken_references("2 João 8"), [("2 João", 1, "8")])
        self.assertEqual(parse_spoken_references("vamos ler a 3 João"), [])
        self.assertEqual(parse_spoken_references("1 Pedro 2, 9"), [("1 Pedro", 2, "9")])
        self.assertEqual(parse_spoken_references("6 Zacarias"), [("Zacarias", 6, "")])

    def test_dot_between_chapter_and_verse(self) -> None:
        self.assertEqual(parse_spoken_references("João 3. 16"), [("João", 3, "16")])
        self.assertEqual(parse_spoken_references("Salmos 23. 1"), [("Salmos", 23, "1")])
        self.assertEqual(parse_spoken_references("1 Pedro 2. 9"), [("1 Pedro", 2, "9")])

    def test_dot_before_the_next_reference_is_not_a_verse(self) -> None:
        self.assertEqual(
            parse_spoken_references("Zacarias 6. 6 Zacarias"), [("Zacarias", 6, ""), ("Zacarias", 6, "")]
        )
        self.assertEqual(
            parse_spoken_references("Salmos 23. 1 Coríntios 13"), [("Salmos", 23, ""), ("1 Coríntios", 13, "")]
        )

    def test_spoken_range_between_verses(self) -> None:
        self.assertEqual(parse_spoken_references("Romanos capítulo 5 Versículo 1 Ao versículo 5"), [("Romanos", 5, "1-5")])


class DetectTest(unittest.TestCase):
    def test_chapter_announced_then_range_read(self) -> None:
        # 20251005_100127 @47:19: o capítulo vem numa linha e a faixa em outra.
        found, _ = titles(
            "[00:47:19] Por favor, abra sua Bíblia em Romanos capítulo 5\n"
            "[00:47:24] Vamos ler do versículo 1 ao versículo 5\n[00:47:27] Diz a palavra do Senhor\n"
            "[00:47:32] Romanos capítulo 5\n[00:47:33] Versículo 1\n[00:47:35] Ao versículo 5\n"
            "[00:47:39] Diz a palavra do Senhor"
        )
        self.assertEqual(found, [f"Romanos 5:{n}" for n in range(1, 6)])

    def test_range_said_as_de_x_a_y_and_do_x_ao_y(self) -> None:
        for phrase in ("de 1 a 5", "do 1 ao 5"):
            found, _ = titles(f"[00:10:00] abram em Romanos capítulo 5\n[00:10:04] vamos ler {phrase}")
            self.assertEqual(found, [f"Romanos 5:{n}" for n in range(1, 6)], phrase)

    def test_chapter_only_keeps_the_text_match_scan(self) -> None:
        found, _ = titles(
            "[00:10:00] abram em Romanos capítulo 5\n"
            "[00:10:08] e a paciência a experiência, e a experiência a esperança."
        )
        self.assertEqual(found, ["Romanos 5:4"])

    def test_single_verse_still_scans_the_neighbours(self) -> None:
        # 20260118_085956: "capítulo 28, versículo 20" e o professor lê o 19 antes.
        found, _ = titles(
            "[00:41:29] Mateus capítulo 28, versículo 20.\n"
            "[00:41:46] e ele diz assim ao final, então,\n"
            "[00:41:48] ide, fazei discípulos de todas as nações,\n"
            "[00:41:50] batizando-os em nome do Pai, do Filho e do Espírito Santo,\n"
            "[00:41:54] ensinando-os a guardar todas as coisas que eu vos tenho mandado."
        )
        self.assertEqual(found, ["Mateus 28:19", "Mateus 28:20"])

    def test_verse_said_after_the_comma_keeps_the_verse_before_it(self) -> None:
        # 20260118_095256: "Salmo 126, versículo 3" e a fala segue o 2.
        found, _ = titles(
            "[00:40:09] o meu versículo favorito é o Salmo 126, versículo 3,\n"
            "[00:40:14] então a nossa boca se encheu de riso e a nossa língua de cântico, grandes coisas fez o Senhor a estes"
        )
        self.assertIn("Salmos 126:2", found)

    def test_commentary_far_from_the_announcement_is_not_a_card(self) -> None:
        # 1-EBD: o professor anuncia Deuteronômio 21, 22 e 23 e depois comenta; 21:1 e 21:5 não são lidos.
        found, _ = titles(
            "[00:21:09] Deuteronômio 21. Eu convido os irmãos\n[00:21:15] nos versículos 22 e 23.\n"
            "[00:23:40] o sacerdote e o morto caído no campo, quem o matou, o Senhor teu Deus escolheu os filhos de Levi"
        )
        self.assertEqual(found, ["Deuteronômio 21:22", "Deuteronômio 21:23"])

    def test_chapter_enumeration_is_not_a_reading(self) -> None:
        self.assertEqual(parse_spoken_references("as visões de Zacarias, 12 de Zacarias, 13, 14"), [])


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
