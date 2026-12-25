"""What the client wants, read from the chat's words: a rendering, a quote or only an
analysis (24 Dec 2026: "Voglio ridipingere" reached the design agent, nobody had asked for it)."""
import pytest
from src.services.path_choice import PathChoice, path_choice

THREE = "Come vuoi procedere con la foto?\n\n1. 🎨 **Rendering** — Visualizzo idee\n2. 📋 **Preventivo**\n3. 💬 **Solo analisi**\n\nDimmi 1, 2 o 3."
TWO = "Come vuoi procedere?\n\n1. 🎨 **Visualizzare** idee con un rendering 3D\n2. 📋 **Ricevere un preventivo** dettagliato\n\nDimmi 1 o 2."
OFFER = "Richiesta inviata! Riceverai il preventivo via email.\nTi andrebbe di vedere un'anteprima realistica? Posso generare un rendering (Gratis)."


def _choice(words: str, reply: str = "") -> PathChoice | None:
    return path_choice([(reply, words)])


@pytest.mark.parametrize("words", [
    "Voglio fare un rendering", "fammi vedere come verrebbe", "vorrei visualizzare delle idee", "mi piacerebbe immaginare il bagno in 3D",
    "come starebbe un parquet chiaro?", "Mi fai un render?", "Non so come fare, fammi vedere qualche idea", "mostrami come diventerebbe",
    "vorrei vedere la camera ridipinta", "Vorrei sia il preventivo sia il render",
    "mi fai vedere il bagno con piastrelle verdi?", "posso vedere la cucina finita?", "mostrami il bagno finito", "hai idee?",
    "Perché non facciamo un rendering?", "perché non mi fai un render?",
])
def test_the_client_asks_to_see_it(words: str):
    assert _choice(words) is PathChoice.RENDER


@pytest.mark.parametrize("words", [
    "Voglio ridipingere", "Partiamo da camera da letto", "Rifacciamo il pavimento", "sì, è giusto. Partiamo dal bagno",
    "Vorrei vedere i vostri lavori", "come sarebbe meglio procedere?", "mostrami le foto dei vostri lavori",
    "non ti ho chiesto un render", "non mi serve nessun rendering", "Non voglio un render", "niente rendering, grazie", "immagino sia da rifare tutto", "ciao", "1", "Ecco le immagini della camera",
])
def test_a_work_a_room_or_a_no_is_no_choice(words: str):
    assert _choice(words, "È giusto? Da quale stanza partiamo?") is None


@pytest.mark.parametrize("words", [
    "Mi serve un preventivo", "Non voglio un render. Aggiungi al preventivo la tinteggiatura",
    "Non voglio un render ma un preventivo", "mostrami il preventivo", "vorrei vedere un preventivo", "mi fai un preventivo?",
])
def test_the_client_talks_of_a_quote(words: str):
    assert _choice(words) is PathChoice.QUOTE


@pytest.mark.parametrize(("menu", "words", "choice"), [
    (THREE, "1", PathChoice.RENDER), (THREE, "la 1.", PathChoice.RENDER), (THREE, "2", PathChoice.QUOTE),
    (THREE, "opzione 3", PathChoice.ANALYSIS), (THREE, "tre", PathChoice.ANALYSIS), (THREE, "solo analisi", PathChoice.ANALYSIS),
    (TWO, "il primo", PathChoice.RENDER), (TWO, "2, grazie", PathChoice.QUOTE), (TWO, "3", None), (THREE, "sì", None),
    (THREE, "2 camere", None), (THREE, "1, partiamo dalla camera", PathChoice.RENDER), (THREE, "la prima opzione", PathChoice.RENDER),
    (THREE, "voglio la 1", PathChoice.RENDER), (THREE, "l'1", PathChoice.RENDER), (THREE, "l'analisi", PathChoice.ANALYSIS),
    (THREE, "analisi", PathChoice.ANALYSIS),
])
def test_the_answer_to_the_question_is_read_with_it(menu: str, words: str, choice: PathChoice | None):
    assert _choice(words, menu) is choice


@pytest.mark.parametrize(("reply", "words", "choice"), [
    (OFFER, "Sì, procedi pure con la generazione", PathChoice.RENDER), (OFFER, "Genera", PathChoice.RENDER),
    (OFFER, "va bene così, niente render", None), (OFFER, "ok, ma niente rendering", None), (OFFER, "Ok no, lasciamo stare", None),
    (OFFER, "Va bene così, grazie", None), (OFFER, "Certo che no", None), (OFFER, "Sì, non vedo l'ora", PathChoice.RENDER),
    (OFFER, "Sì, volentieri", PathChoice.RENDER), (OFFER, "ok", PathChoice.RENDER), (OFFER, "no grazie", None),
    ("Il render è pronto. Da quale stanza partiamo?", "sì", None),
    ("Vuoi un rendering o un preventivo?", "sì", None),
])
def test_a_yes_counts_only_when_syd_offered_a_rendering(reply: str, words: str, choice: PathChoice | None):
    assert _choice(words, reply) is choice


def test_the_latest_choice_counts_and_a_work_does_not_change_it():
    talk = [("", "Fammi un render del bagno"), ("Ecco il render.", "Voglio ridipingere")]
    assert path_choice(talk) is PathChoice.RENDER
    assert path_choice([*talk, ("Ok.", "Preparami il preventivo")]) is PathChoice.QUOTE


@pytest.mark.parametrize("words", [
    "Posso vedere quanto costa?", "Quando posso vedere un tecnico?", "Voglio ridipingere, fatemi vedere i prezzi",
    "mostrami i costi", "vorrei vedere gli operai al lavoro",
])
def test_something_else_to_see_keeps_the_quote(words: str):
    assert path_choice([("", "Voglio il preventivo"), ("Certo.", words)]) is PathChoice.QUOTE


def test_the_result_and_its_price_is_still_a_rendering():
    assert _choice("fammi vedere il bagno e quanto costa") is PathChoice.RENDER


def test_a_yes_that_refuses_the_rendering_takes_the_choice_back():
    talk = [("", "Fammi un render del bagno"), (OFFER, "va bene così, niente render")]
    assert path_choice(talk) is None


@pytest.mark.parametrize("words", [
    "Non mi piace questo render, rifallo con le pareti verdi", "Bello! Quanto dura il preventivo?",
])
def test_a_complaint_or_a_question_keeps_the_rendering(words: str):
    assert path_choice([("", "Fammi un render del bagno"), ("Ecco il render.", words)]) is PathChoice.RENDER


def test_refusing_the_rendering_takes_the_choice_back():
    assert path_choice([("", "Fammi un render"), ("Certo.", "Anzi, non voglio un render")]) is None


def test_an_empty_chat_has_no_choice():
    assert path_choice([]) is None
