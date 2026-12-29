"""Phase 140 step 3: the quote agent leaves the measures to the confirmation card
when the quote tool points to it (no measure question twice, no amount)."""
from src.adk.agents import QUOTE_AGENT_INSTRUCTION
from src.prompts.components.modes import MODE_B_SURVEYOR
from src.prompts.components.questions import QUESTIONS_PROTOCOL
from src.prompts.room_playbooks.bagno import BAGNO
from src.services import quote_step
from src.services.quote_step import QuoteStep, step_guide
from src.tools import quote_tools
from src.tools.quote_tools import MEASURES_TO_REPORT

_STEP_1 = MODE_B_SURVEYOR.split("**STEP 1 ")[1].split("**STEP 2 ")[0]


def test_the_agent_leaves_the_measures_to_the_card_the_tool_points_to():
    assert "scheda di conferma" in _STEP_1
    assert "Conferma le misure nella scheda qui sotto" in _STEP_1  # what the tool says (_CARD_MEASURES_NOTE)
    assert "nessuna domanda sulle misure" in _STEP_1


def test_the_agent_calls_the_tool_again_for_measures_given_in_words_or_new_work():
    """A confirmation on the card recalculates the request by itself; the tool reads what the chat says."""
    assert "ricalcola" in _STEP_1
    assert "dà o corregge misure a parole" in _STEP_1 and "aggiunge o cambia lavori" in _STEP_1
    assert "risponde con un dato a una tua domanda" in _STEP_1


def test_what_follows_the_card_is_the_job_of_the_step_not_of_the_prompt():
    """The prompt no longer says "go to STEP 2 or wait": the step line does (quote_step)."""
    assert "STEP 2 senza richiamare il tool" not in _STEP_1
    assert "dà o corregge misure a parole" in step_guide(QuoteStep.SCHEDA, None)
    assert quote_step.SEND_BUTTON in step_guide(QuoteStep.RIEPILOGO, None)


_STEP_2 = MODE_B_SURVEYOR.split("**STEP 2 ")[1].split("**PREVENTIVO GIÀ ESISTENTE**")[0]


def test_only_the_button_of_the_card_sends():
    """U1: the click is the consent. No send tool, no send question, no "Preparo la richiesta?"."""
    assert "submit_quote_request" not in MODE_B_SURVEYOR
    assert f"«{quote_step.SEND_BUTTON}»" in _STEP_2 and "Il clic del cliente è il consenso" in _STEP_2
    assert "Non dire mai che l'hai inviata tu" in _STEP_2
    flat = " ".join(MODE_B_SURVEYOR.split())
    assert "Invio al nostro team la richiesta di preventivo per [stanze]. Confermi?" not in flat
    assert "Ho tutto quello che mi serve. Preparo la richiesta di preventivo?" not in flat


def test_the_card_asks_only_what_is_missing():
    """U3: what the client said and the code's calculations are accepted; the card asks the rest."""
    assert "Da completare" in _STEP_2 and "già accettati" in _STEP_2


def test_the_phone_is_asked_once_while_collecting_and_never_blocks():
    flat = " ".join(_MIDDLE.split())
    assert " ".join(quote_step.PHONE_QUESTION.split()) in flat
    assert "UNA volta sola" in flat and "non bloccare mai la raccolta" in flat
    assert "PHONE CHECK" not in MODE_B_SURVEYOR


def test_after_the_send_signal_the_agent_confirms_without_tools():
    check = MODE_B_SURVEYOR.split("<post_execution_check>")[1].split("</post_execution_check>")[0]
    assert "Invia richiesta" in check and "nessuno strumento" in check


def test_the_order_rules_the_code_enforces_are_gone_from_the_prompt():
    """The gate keeps these (test_quote_gate); the send is the card's button only."""
    for gone in (
        "NON confermano la registrazione",
        "NON autorizza l'invio",
        "NON chiamare suggest_quote_items né altri tool premium",
        "Chiama request_login UNA SOLA VOLTA",
        'cerca "PHONE_ON_FILE: true"',
        "NON sono conferme",
        "CRITICO: chiama submit_quote_request SOLO",
    ):
        assert gone not in MODE_B_SURVEYOR, gone


def test_the_phrases_the_readers_look_for_stay_in_the_prompt():
    """`quote_step` recognises the login message by these words: a rewrite of the
    prompt must not lose it (it is also in the step guide)."""
    flat = " ".join(MODE_B_SURVEYOR.split())
    for phrase in (quote_step.LOGIN_MESSAGE, quote_step.PHONE_QUESTION):
        assert " ".join(phrase.split()) in flat, phrase


def test_the_card_invitation_is_passed_on_without_amounts():
    assert "invito alla scheda" in _STEP_1


_MIDDLE = MODE_B_SURVEYOR.split("<middle ")[1].split("</middle>")[0]
_END_TRIGGER = MODE_B_SURVEYOR.split("<end>")[1].split("</trigger>")[0]
_START = MODE_B_SURVEYOR.split("<start>")[1].split("</start>")[0]


_GATE = MODE_B_SURVEYOR.split("<completeness_gate>")[1].split("</completeness_gate>")[0]
_METRICS = MODE_B_SURVEYOR.split('<pillar name="metrics"')[1].split("</pillar>")[0]


def test_the_floor_area_is_asked_once_per_room_before_the_tool():
    """Test chat of 18/11: nobody asked how big the bedroom was and the card showed
    SYD's estimate as if it were the client's. One question, the floor only."""
    assert "UNA volta per stanza" in _MIDDLE and "m² del pavimento" in _MIDDLE
    assert "Non chiedere le misure" not in _MIDDLE


def test_the_floor_area_is_not_asked_when_known_and_never_blocks():
    """Asking every measure first made the client type them twice and held the tool
    back (Phase 140, PR 1 · C): a known value is not asked, an unknown one does not wait."""
    assert "se li conosci già" in _MIDDLE and "scheda stanza" in _MIDDLE
    assert "non li sa" in _MIDDLE and "li stima SYD" in _MIDDLE


def test_an_explicit_request_to_prepare_the_quote_does_not_wait_for_the_floor_area():
    """"Prepara pure la richiesta" registers at once (eval measures_on_card)."""
    assert "chiede esplicitamente di preparare" in _MIDDLE and "non fermarti per i m²" in _MIDDLE
    assert "richiesta esplicita" in _END_TRIGGER


def test_an_unknown_floor_area_is_said_to_be_an_estimate():
    """The original complaint: the card showed SYD's estimate as if it were the client's."""
    assert "userai una stima" in _MIDDLE


def test_the_floor_area_is_one_question_for_all_rooms_never_repeated():
    assert "una sola domanda per tutte le stanze" in _MIDDLE
    assert "non richiederli" in _MIDDLE  # the client answered something else
    assert "insieme a un'altra domanda" not in _MIDDLE  # one question per turn


def test_a_change_for_the_team_asks_the_floor_area_of_a_new_room_first():
    """Test chat of 19/11: the salone went to the team with no m², and the quote
    the team had was not for that room. The m² are asked even then, once."""
    relay = next(line for line in MODE_B_SURVEYOR.splitlines() if line.startswith('- Stato "inviato a SYD Bioedilizia"'))
    assert "nemmeno i m² del pavimento" not in relay
    assert "m² del pavimento" in relay and "se non li conosci già" in relay
    assert "suggest_quote_items" in relay and "submit_quote_request" not in relay


def test_floor_area_that_does_not_fit_the_photo_is_checked_once():
    assert "dalla foto" in _MIDDLE and "chiedi conferma una volta" in _MIDDLE
    assert "vale il valore del cliente" in _MIDDLE


def test_the_other_measures_stay_on_the_card():
    for section in (_MIDDLE, _GATE, _METRICS):
        assert "m² del pavimento" in section and "scheda di conferma" in section
    assert "pareti, metri lineari, numero di porte e radiatori" in _MIDDLE
    assert "numero di finestre" not in MODE_B_SURVEYOR  # asked in words, only for windows to change


def test_the_end_waits_for_the_floor_area_or_the_client_not_knowing_it():
    assert "Scope" in _END_TRIGGER and "m² del pavimento" in _END_TRIGGER and "non li sa" in _END_TRIGGER
    assert "Metriche" not in _END_TRIGGER
    assert "conferme sulle misure" not in _START


def test_values_and_state_are_reported_only_as_the_tool_gives_them():
    """The agent told "recepisco 8 mq" while the lines used the confirmed 5 (PR 1 · E)."""
    assert "calcolato su" in _STEP_1 and "come li riporta lo strumento" in _STEP_1
    # The rule names the heading the tool puts first (quote_tools.MEASURES_TO_REPORT).
    assert MEASURES_TO_REPORT in _STEP_1 and "parola per parola" in _STEP_1


def test_step_1_relays_the_rooms_left_out_of_the_quote():
    # The tool's note (quote_tools._IDLE_ROOM_NOTE) reaches the client as it is.
    assert quote_tools._IDLE_ROOM_NOTE.startswith("non ho lavori da quotare per questa stanza")
    assert "non ho lavori da quotare per questa stanza" in _STEP_1
    assert "non citarle nel riepilogo" in _STEP_1
    assert "non chiedere di nuovo i lavori di quella stanza" in _STEP_1


def test_the_relay_waits_for_the_floor_area_answer():
    relay = next(line for line in MODE_B_SURVEYOR.splitlines() if line.startswith('- Stato "inviato a SYD Bioedilizia"'))
    assert "FERMATI" in relay and "nel turno della risposta" in relay


def test_the_agent_asks_length_width_and_height_once_per_room():
    """The code derives floor, perimeter and walls from the dimensions (`room_geometry`)."""
    flat = " ".join(_MIDDLE.split())
    assert "lunghezza, larghezza e altezza" in flat and "UNA volta per stanza" in flat
    assert "2,70" in flat and "SYD Bioedilizia riceve una nota" in flat  # no answer: the default height, told to SYD
    assert "mai calcolare" in flat  # the model never does the arithmetic: the tool does


def test_the_prompt_never_lets_the_agent_claim_it_sent_a_change():
    # A change of a quote the admin has is sent only by the client's button (decision of 2 Dec 2026).
    assert "Di' \"ho segnalato\"" not in MODE_B_SURVEYOR
    assert "lo riporto al team" not in MODE_B_SURVEYOR


def test_after_a_change_was_sent_the_prompt_gives_one_sentence_and_no_render_offer():
    assert "Modifica inviata a SYD Bioedilizia: riceverai il preventivo aggiornato via email" in MODE_B_SURVEYOR
    post_check = MODE_B_SURVEYOR.split("<post_execution_check>")[1].split("</post_execution_check>")[0]
    assert "modifica" in post_check.lower()  # it says what to do when the signal is the change


def test_the_recipient_line_ties_the_email_to_the_send():
    """Before the button nothing is sent: the channel is told as what follows the send (review of PR B)."""
    line = next(line for line in MODE_B_SURVEYOR.splitlines() if "**DESTINATARIO**" in line)
    assert "dopo l'invio" in line


# ── The questions: one component with the order and the doubts (L5, PR 7) ─────

_ORDER, _DOUBTS = QUESTIONS_PROTOCOL.split("NEL DUBBIO CHIEDI")
_CHECKLISTS = MODE_B_SURVEYOR.split("<adaptive_questions>")[1].split("</adaptive_questions>")[0]
_WINDOWS = _CHECKLISTS.split('<for type="infissi_porte">')[1].split("</for>")[0]


def _step(number: int) -> str:
    """The numbered line of the order."""
    return next(line for line in _ORDER.splitlines() if line.startswith(f"{number}. "))


def test_the_questions_follow_the_order():
    for number, topic in enumerate(("Comune", "Lavori", "Scelte che cambiano il prezzo", "Misure", "piano"), start=1):
        assert topic in _step(number), topic
    assert len(QUESTIONS_PROTOCOL) <= 2_000


def test_windows_are_the_only_questions_before_registering():
    """Decision of 29 Dec 2026: material, sizes and floor come before the card, once each."""
    assert "registri subito" in _ORDER
    assert "Unica eccezione" in _ORDER and "finestre da cambiare" in _ORDER.split("Unica eccezione")[1]
    # Every other place that says "register now" points to the exception instead of denying it.
    rule = _CHECKLISTS.split("LE CHECKLIST GUIDANO LE DOMANDE")[1].split("</instruction>")[0]
    for place in (_END_TRIGGER, _GATE, rule):
        assert "«LE DOMANDE DELLA RACCOLTA»" in place and "finestre" in place


def test_a_request_to_prepare_skips_every_question():
    assert "chiede di preparare la richiesta («prepara pure»), registra senza altre domande" in _ORDER
    # In Rome "fammi" means "vorrei": a wish, not the order to register (`quote_step`).
    assert "«Fammi un preventivo» vale «vorrei un preventivo»" in _ORDER


def test_a_wish_is_nowhere_the_order_to_register():
    """"Fammi un preventivo" is a wish (29 Dec 2026): only the request to prepare it skips the questions."""
    for wording in ("il cliente chiede il preventivo", "richiesta esplicita di preparare il preventivo"):
        assert wording not in QUOTE_AGENT_INSTRUCTION, wording
    rule = _CHECKLISTS.split("LE CHECKLIST GUIDANO LE DOMANDE")[1].split("</instruction>")[0]
    asks_nothing_more = next(line for line in QUOTE_AGENT_INSTRUCTION.splitlines() if "NESSUNA DOMANDA DI CONFERMA" in line)
    for place in (_END_TRIGGER, asks_nothing_more, rule):
        assert "«prepara pure»" in place


def test_the_floor_is_asked_only_for_windows_and_not_for_a_villa():
    assert "Solo con finestre da cambiare" in _step(5) and "non è una villa" in _step(5)
    assert "ascensore" in _step(5)


def test_the_floor_area_is_not_asked_when_only_the_windows_change():
    """No line of ASM-INFISSI is priced on the floor area: the question would be useless."""
    assert "tranne dove cambiano solo le finestre" in _step(4)


def test_only_useful_window_questions_are_asked():
    assert "etro" not in _WINDOWS and "ersiane" not in _WINDOWS
    lines = [line for line in _WINDOWS.splitlines() if line.startswith("- ")]
    assert "PVC, alluminio o legno" in lines[0] and "battente o scorrevoli" in lines[0]
    # How many and how big is one question: "tutte o solo alcune" alone would cost a turn more.
    assert "tutte o solo alcune" in lines[1] and "larghe e alte" in lines[1]


def test_a_doubt_is_asked_and_nothing_is_added_from_a_photo():
    assert "non ad aggiungere lavori" in _DOUBTS and "resta com'è" in _DOUBTS
    assert "non chiedere conferma" in _DOUBTS  # a clear sentence is no doubt
    assert "vale la lettura più piccola" in _DOUBTS
    assert "rendering" in _DOUBTS  # the works of a chosen rendering are asked works (SCOPE INHERITANCE)


def test_the_quote_prompt_has_one_rule_on_how_many_questions():
    for old in ("STRICTLY ONE", "categoria per turno", "categoria operativa"):
        assert old not in QUOTE_AGENT_INSTRUCTION, old
    assert QUOTE_AGENT_INSTRUCTION.count("Una domanda per turno") == 1


def test_the_town_known_from_the_house_is_not_asked_but_its_area_is_checked():
    town = " ".join(_MIDDLE.split("<principles>")[0].split())
    assert "riga CASA" in town and "Quando lo sai, chiama check_service_area" in town


def test_every_name_of_the_questions_rule_is_its_title():
    assert QUESTIONS_PROTOCOL.startswith("## LE DOMANDE DELLA RACCOLTA\n")
    for step in (QuoteStep.RACCOLTA, QuoteStep.INOLTRO):
        assert "«LE DOMANDE DELLA RACCOLTA»" in step_guide(step, None)


def test_the_bathroom_starts_from_what_changes_the_price():
    lines = BAGNO.prompt_guidance.splitlines()
    assert "completo" in lines[0] and "vasca da togliere" in lines[1] and "scarichi da spostare" in lines[2]


def test_a_question_left_without_an_answer_is_not_asked_again_after_the_card():
    rule = _CHECKLISTS.split("Punti aperti:")[1]
    assert "tu non hai già chiesto" in rule
    # "Senza domande" was true before the windows questions.
    assert "segue lo STEP 1, senza domande" not in MODE_B_SURVEYOR
