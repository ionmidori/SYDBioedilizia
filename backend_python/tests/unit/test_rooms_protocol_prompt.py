"""Several photos in one turn. SYD files them in their rooms and describes each in
one line (23 Dec 2026), lets the client correct the rooms, and asks which one to
start from; the full analysis of a room starts only when the client picks it."""
from src.prompts.components.modes import ROOMS_PROTOCOL

_MANY = ROOMS_PROTOCOL.split("PIÙ FOTO INSIEME")[1].split("\n3. ")[0]


def test_several_photos_are_filed_and_described_in_the_same_turn():
    assert "nello stesso turno" in _MANY
    assert "una riga per foto" in _MANY and "15 parole" in _MANY
    assert "- Foto 1: " in _MANY and "- Foto 3: " in _MANY


def test_every_room_heading_stands_on_its_own():
    """Without a blank line Markdown reads the heading as part of the photo above it."""
    assert "\n\n      **Bagno**\n" in _MANY


def test_the_photo_list_is_recognised_as_talk_of_several_rooms():
    """The orchestrator saves such a reply without a room: rule and check must agree."""
    from src.services.room_mentions import lists_photos_of_several_rooms

    assert lists_photos_of_several_rooms(_MANY[_MANY.index("**Soggiorno**"):])


def test_one_line_per_photo_is_not_the_analysis_a_quote_starts_from():
    from src.adk.agents import SYD_ORCHESTRATOR_INSTRUCTION

    routing = SYD_ORCHESTRATOR_INSTRUCTION.split("instrada all'agente corretto")[1].split("### ")[0]
    assert "la riga per foto della regola 2bis non è un'analisi" in routing


def test_the_photos_are_assigned_with_calls_made_together():
    assert "assign_media_to_room" in _MANY
    assert "tutte insieme" in _MANY
    # A new room's id is needed first.
    assert _MANY.index("select_room") < _MANY.index("tutte insieme")


def test_the_full_analysis_and_the_measures_wait_for_the_chosen_room():
    assert "niente misure, prezzi, stile o analisi completa" in _MANY


def test_a_photo_that_cannot_be_read_is_never_described():
    assert "non leggibile" in _MANY and "non descriverla" in _MANY


def test_a_correction_renames_or_splits_the_rooms():
    assert "rename_room" in _MANY
    assert "due stanze diverse" in _MANY and "select_room" in _MANY
    assert "mostra di nuovo l'elenco" in _MANY and "stesse descrizioni" in _MANY


def test_the_chosen_room_starts_with_select_room():
    assert "una stanza alla volta" in _MANY
    assert "select_room" in _MANY.split("Quando il cliente sceglie")[1]


def test_a_single_photo_keeps_the_old_rule():
    assert "Se l'immagine è ambigua" in ROOMS_PROTOCOL


def test_the_router_upload_rules_defer_to_the_room_list():
    from src.adk.agents import SYD_ORCHESTRATOR_INSTRUCTION

    intent_first = SYD_ORCHESTRATOR_INSTRUCTION.split("Regola Intent-First su Upload")[1].split("### ")[0]
    quote_context = SYD_ORCHESTRATOR_INSTRUCTION.split("Regola Contesto Preventivo su Upload")[1].split("### ")[0]
    for rule in (intent_first, quote_context):
        assert "2bis PIÙ FOTO INSIEME" in rule


def test_what_the_turn_replies_is_written_only_in_the_rule():
    """The agents point to 2bis: a copy of its content would drift from it."""
    from src.adk.agents import SYD_ORCHESTRATOR_INSTRUCTION, TRIAGE_AGENT_INSTRUCTION
    from src.prompts.components.modes import MODE_A_DESIGNER

    for prompt in (SYD_ORCHESTRATOR_INSTRUCTION, TRIAGE_AGENT_INSTRUCTION, MODE_A_DESIGNER):
        own = prompt.replace(ROOMS_PROTOCOL, "")
        assert "solo\nl'elenco delle stanze" not in own and "only the room list" not in own
        assert "l'elenco delle stanze" not in own


# ── Review fixes: the agents that see 2bis can follow it ────────────────────

def test_the_room_list_turn_is_a_single_question_and_skips_the_1_2_3_question():
    from src.adk.agents import SYD_ORCHESTRATOR_INSTRUCTION

    assert "È giusto? Da quale stanza partiamo?" in _MANY
    intent_first = SYD_ORCHESTRATOR_INSTRUCTION.split("Regola Intent-First su Upload")[1].split("### ")[0]
    assert "senza la domanda 1/2/3" in intent_first


def test_photos_already_in_one_room_skip_the_room_list():
    assert "almeno una" in _MANY and '"senza stanza"' in _MANY
    assert "tutte della stessa stanza già indicata" in _MANY


def test_a_guest_gets_the_list_in_words():
    guest = _MANY.split("utenti registrati")[1].split("Se il cliente corregge")[0]
    assert "stessa risposta" in guest and "senza altre chiamate" in guest


def test_the_full_photo_analyses_wait_for_the_room_list():
    from src.adk.agents import TRIAGE_AGENT_INSTRUCTION
    from src.prompts.components.modes import MODE_A_DESIGNER

    triage = TRIAGE_AGENT_INSTRUCTION.split("FORMATO OBBLIGATORIO")[1].split('"Ho analizzato')[0]
    vision = MODE_A_DESIGNER.split('<phase name="1_vision"')[1].split("</instruction>")[0]
    for block in (triage, vision):
        assert "2bis PIÙ FOTO INSIEME" in block


def test_every_agent_with_the_rooms_protocol_has_the_room_tools():
    from src.adk import tools
    from src.adk.agents import design_agent, quote_agent, syd_orchestrator, triage_agent

    for agent in (syd_orchestrator, triage_agent, design_agent, quote_agent):
        assert {tools.assign_media_to_room_adk, tools.rename_room_adk, tools.select_room_adk} <= set(agent.tools)


def test_the_guest_message_fits_every_room_tool():
    from src.adk.tools import _ROOMS_LOGIN_REQUIRED

    assert "select_room" not in _ROOMS_LOGIN_REQUIRED["message"]


# ── Card-recap PR B: SYD creates the room the client describes ──────────────

def _described_rule() -> str:
    return ROOMS_PROTOCOL.split("0. STANZA DESCRITTA")[1].split("\n1. ")[0]


def test_a_described_room_is_selected_before_anything_else():
    rule = _described_rule()
    assert '"STANZA ATTIVA" nessuna o Generale' in rule
    assert "PRIMA select_room" in rule


def test_the_room_rule_comes_before_the_room_change_rule():
    assert ROOMS_PROTOCOL.index("0. STANZA DESCRITTA") < ROOMS_PROTOCOL.index("1. CAMBIO STANZA")


def test_several_rooms_are_selected_one_at_a_time_in_order():
    rule = _described_rule()
    assert "una select_room per volta, nell'ordine" in rule
    assert "la prima volta che" in rule


def test_a_failed_select_room_is_not_retried():
    assert "senza riprovare" in _described_rule()


def test_whole_home_talk_and_guests_get_no_room():
    rule = _described_rule()
    assert "tutta la casa" in rule and "Generale" in rule
    assert "OSPITE ANONIMO" in rule


def test_price_company_and_out_of_list_turns_get_no_room():
    """Their own rules come first: "quanto costa un bagno?" creates no room."""
    rule = _described_rule()
    assert "domanda di prezzo o sulla società" in rule and "lavoro fuori elenco" in rule


def test_the_several_photos_turn_lists_the_rooms_first():
    assert "regola 2bis" in _described_rule()


def test_the_router_leaves_the_room_to_the_agent_it_routes_to():
    assert "se instradi il turno a un altro agente" in _described_rule()


def test_the_quote_rule_still_asks_for_one_quote_without_contradicting_rule_0():
    rule = ROOMS_PROTOCOL.split("6. PREVENTIVO = TUTTA LA CASA")[1]
    assert "chiamalo UNA volta" in rule
    assert "senza select_room stanza per stanza" not in rule
    assert "bastano le stanze già create (regola 0)" in rule
