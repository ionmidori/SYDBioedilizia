"""The prompts say where the client's other chats are; no agent opens one by itself."""
import pytest
from src.adk.agents import (
    DESIGN_AGENT_INSTRUCTION,
    QUOTE_AGENT_INSTRUCTION,
    SYD_ORCHESTRATOR_INSTRUCTION,
    TRIAGE_AGENT_INSTRUCTION,
)
from src.prompts.components.chats import CHATS_PROTOCOL
from src.services.quote_step import routes_to_quote


@pytest.mark.parametrize(
    "instruction",
    [SYD_ORCHESTRATOR_INSTRUCTION, TRIAGE_AGENT_INSTRUCTION, DESIGN_AGENT_INSTRUCTION, QUOTE_AGENT_INSTRUCTION],
)
def test_every_agent_knows_the_list_of_chats(instruction: str) -> None:
    assert instruction.count(CHATS_PROTOCOL) == 1


def test_names_the_menu_entries_of_the_site() -> None:
    # The labels of web_client/components/chat/ChatHeader.tsx and ChatWidget.tsx.
    for label in ("«Altre azioni chat»", "«Le tue chat»", "«Inizia nuova chat»", "«Pulisci tutta la chat»", "«Ricomincia chat di …»"):
        assert label in CHATS_PROTOCOL


def test_the_router_answers_it_itself() -> None:
    row = next(line for line in SYD_ORCHESTRATOR_INSTRUCTION.splitlines() if "riprendere una chat" in line)
    assert "NON delegare" in row


def test_the_old_quote_is_not_routed_as_a_change_of_this_one() -> None:
    assert not routes_to_quote("voglio riprendere il vecchio preventivo")
