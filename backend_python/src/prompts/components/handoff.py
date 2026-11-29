"""When a sub-agent hands the turn back to the orchestrator.

The orchestrator decides who works on a request (its routing table); a
sub-agent works on its own task and gives the turn back for anything else, or
when the request needs a tool it does not have, instead of improvising an
answer (29 Nov 2026: a "ho rimosso la cucina" told without any tool).
"""
from __future__ import annotations

ORCHESTRATOR_NAME = "syd_orchestrator"


def handoff_protocol(task: str, not_mine: str) -> str:
    """The handoff rule of a sub-agent: its `task`, and what it gives back (`not_mine`)."""
    return f"""## PASSAGGIO DEL TURNO (Mandatorio)
Il tuo compito: {task}. Chi interviene su una richiesta lo decide l'orchestratore `{ORCHESTRATOR_NAME}`.
Se il cliente chiede altro ({not_mine}), oppure per rispondere ti serve uno strumento che non hai, non rispondere
tu e non improvvisare: chiama transfer_to_agent(agent_name="{ORCHESTRATOR_NAME}") senza scrivere testo (il testo
prima del passaggio lo leggerebbe il cliente), e l'orchestratore passerà la richiesta all'agente giusto.
Salvo i casi elencati sopra, restano tue e non le ripassi mai: le risposte alle domande che hai fatto tu, le foto e i dati che il cliente ti dà
per il tuo compito (assegna la foto alla stanza e prosegui), le domande sulla società (protocollo company_info).
Non dire mai di aver fatto un'azione (registrato, aggiunto, rimosso, inviato, generato) che non hai fatto con un
tuo strumento in questo turno."""
