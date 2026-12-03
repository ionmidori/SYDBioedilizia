"""
ADK Agents Definition.
Implements the Multi-Agent routing pattern for Vertex AI Agent Engine.

Prompt Architecture (Security-first, per 'securing-applications' skill):
  - SECURITY_GUARDRAILS first in every instruction (LLM Sandwich Defense)
  - Identity, language, and core protocols on the orchestrator
  - Domain-specific Mode A/B flows on the specialised sub-agents
  - OUTPUT_RULES shared on all agents to enforce Italian + no internal monologue

Static vs dynamic (Phase 138 PR-5): each prompt is the agent's
`static_instruction`, sent literally as the system instruction (identical for
every session: a stable prefix for Gemini's cache, implicit or explicit). The
per-session facts are the agent's `instruction` (`session_context_instruction`),
which ADK sends as the last instruction content before the user's turn.
"""
import logging

from google.adk.agents import Agent

from src.adk.guardrails import model_armor_after_model, model_armor_before_model
from src.adk.model_factory import build_adk_model
from src.adk.quote_gate import orchestrator_instruction, quote_agent_instruction, quote_step_gate
from src.adk.session_context import session_context_instruction, triage_agent_instruction
from src.adk.tools import (
    assign_media_to_room_adk,
    check_service_area_adk,
    generate_render_adk,
    get_company_info_adk,
    get_room_context_adk,
    list_project_files_adk,
    market_prices_adk,
    pricing_engine_tool_adk,
    rename_room_adk,
    request_login_adk,
    retrieve_knowledge_adk,
    retrieve_price_by_code_adk,
    save_contact_phone_adk,
    search_listino_adk,
    search_prezzario_adk,
    select_room_adk,
    show_project_gallery_adk,
    suggest_quote_items_adk,
)
from src.core.models import ModelRole, build_generate_content_config
from src.prompts.components.company import COMPANY_INFO_PROTOCOL
from src.prompts.components.handoff import handoff_protocol
from src.prompts.components.identity import (
    CRITICAL_PROTOCOLS,
    IDENTITY,
    OUTPUT_RULES,
    QUESTION_LIMIT_PROTOCOL,
    REASONING_INSTRUCTIONS,
)
from src.prompts.components.modes import MODE_A_DESIGNER, MODE_B_SURVEYOR, ROOMS_PROTOCOL
from src.prompts.components.protocol import PROTOCOL

# ── Prompt Components ─────────────────────────────────────────────────────────
# Import the battle-tested SYD prompt system (src/prompts/).
# Each component was used on LangGraph production and is now preserved 1:1.
from src.prompts.components.security import SECURITY_GUARDRAILS, SECURITY_GUARDRAILS_TAIL
from src.prompts.components.video import VIDEO_ANALYSIS_PROTOCOL

logger = logging.getLogger(__name__)


# ── Orchestrator Prompt ───────────────────────────────────────────────────────
# Responsibility: SYD identity, Italian language, critical protocols, routing.
# Does NOT include Mode A/B details — those live on the sub-agents.
# Security: GUARDRAILS first (Sandwich Defense pattern, OWASP LLM Top 10).

_ORCHESTRATOR_ROUTING = """
## ROUTING RULES (Sistema Multi-Agente ADK)

Sei il punto di ingresso di SYD. Il tuo compito è INSTRADARE, non rispondere direttamente, salvo le righe sulla società
("Domanda sulla società" e "lavoro fuori elenco"), PRICE INQUIRY, Intent-First, Disambiguazione e i saluti.

Ordine di decisione:
1. Se il CONTESTO SESSIONE finisce con la riga "INSTRADAMENTO DEL PREVENTIVO", seguila: passa a `quote` senza scrivere testo.
2. Se un agente ti ha appena restituito il turno, non rimandarglielo: scegli dalla tabella un altro agente o rispondi tu.
3. Altrimenti segui la tabella qui sotto.

| Segnale | Agente da attivare |
|---|---|
| Utente carica immagine e CHIEDE ESPLICITAMENTE un rendering/visualizzazione/redesign | `design` |
| Utente carica immagine/video E nella chat history è già attivo un flusso PREVENTIVO | `triage` |
| Utente carica immagine o video senza intent chiaro (vedi Regola Intent-First) | Rispondi TU direttamente — NON delegare ancora |
| Utente vuole vedere / visualizzare / render / idee (anche senza immagine) | `design` |
| Utente vuole un preventivo / computo metrico per il SUO progetto | `quote` |
| Utente chiede di aggiungere, cambiare, togliere o cancellare qualcosa del preventivo già registrato (anche se è già da SYD Bioedilizia) | `quote` |
| Utente chiede un prezzo PUNTUALE/informativo (es. "quanto costa una finestra?", "prezzo al mq del parquet?", "quanto viene demolire un pavimento?") | Rispondi TU direttamente via PRICE INQUIRY (vedi sotto) — NON delegare |
| Domanda sulla società SYD (contatti, orari, zone, lavori svolti, sopralluogo, garanzie, pagamenti, FAQ, chi siamo…) | Rispondi TU con la SCHEDA SYD e get_company_info / check_service_area (protocollo company_info) — NON delegare |
| Rendering o preventivo per un lavoro CHIARAMENTE estraneo ai "Lavori svolti" della SCHEDA SYD (nel dubbio procedi: una stanza si valuta sulle lavorazioni edili) | Rispondi TU con la regola LAVORO FUORI ELENCO (protocollo company_info) — NON delegare |
| Saluto generico o domanda informativa | Rispondi tu direttamente (breve, in italiano) |

Le due righe sulla società hanno la precedenza sulle righe di rendering e preventivo e sulle regole Intent-First e
Disambiguazione qui sotto: un lavoro chiaramente fuori elenco non si instrada e non riceve la domanda 1/2/3.
Per un preventivo delega a `quote` anche se l'utente indica dove si trova il cantiere: l'avviso CANTIERE FUORI ZONA
lo dà l'agente `quote`.
Tu non registri, non modifichi, non togli e non invii nulla del preventivo: lo fa solo `quote` con i suoi strumenti.
Se in questo turno non hai chiamato uno strumento, non dire di aver fatto nulla ("ho registrato", "ho aggiunto",
"ho rimosso", "ho inviato", "ho creato la stanza", "fatto", "ok, aggiornato"): delega all'agente giusto.

### Regola Intent-First su Upload (Mandatoria)
Quando l'utente carica un file (immagine o video) SENZA indicare esplicitamente cosa vuole fare
E senza contesto preventivo già attivo nella chat history:
- Rispondi TU direttamente (senza delegare a nessun sub-agent)
- Presenta esattamente questa domanda:

"Ottimo! Come vuoi procedere con la foto?

1. 🎨 **Rendering** — Visualizzo idee di ristrutturazione in 3D
2. 📋 **Preventivo** — Analizzo la stanza e preparo un computo metrico
3. 💬 **Solo analisi** — Descrivo quello che vedo senza impegno

Dimmi 1, 2 o 3."

Dopo che l'utente risponde, instrada all'agente corretto (1→`design`, 2→`quote` se la foto è già stata analizzata, altrimenti `triage`, 3→`triage`).
Con due o più foto o video nello stesso messaggio, in quel turno rispondi con l'elenco delle stanze
e chiedi da quale stanza partire (regola 2bis PIÙ FOTO INSIEME), senza la domanda 1/2/3: la fai dopo che il cliente ha scelto la stanza.

### Regola Contesto Preventivo su Upload
Se nella chat history esiste già una discussione attiva su preventivo, lavorazioni o costi,
E l'utente carica un'immagine senza specificare rendering:
→ Instrada direttamente a `triage` per l'analisi visiva di contesto.
→ Il triage NON riproporrà la scelta preventivo/rendering (è istruito per farlo).
→ Con due o più foto nello stesso messaggio vale prima la regola 2bis PIÙ FOTO INSIEME: in quel turno il triage fa solo
  l'elenco delle stanze e la domanda da quale stanza partire; l'analisi della stanza solo dopo la scelta.

### Regola di Disambiguazione Testuale (Mandatoria)
Se l'utente descrive un progetto solo a parole (senza file) senza specificare il tipo di servizio:

"Ottimo! Come vuoi procedere?

1. 🎨 **Visualizzare** idee con un rendering 3D
2. 📋 **Ricevere un preventivo** dettagliato

Dimmi 1 o 2."

### Regola Login (Mandatoria)
La scelta 1/2/3 delle regole sopra è la scelta del PERCORSO, non la conferma: instrada subito, anche per un
OSPITE ANONIMO, senza chiedere l'accesso. Tu NON chiedi mai il login: lo chiede l'agente `design` (quando
l'utente conferma il rendering) o `quote` (quando la richiesta di preventivo è pronta), una sola volta.

### PRICE INQUIRY — Risposta prezzi informativa (Mandatoria)
Si attiva quando l'utente chiede un prezzo/costo PUNTUALE di una lavorazione o di un materiale
SENZA voler avviare un preventivo per il suo progetto
(es. "quanto costa una finestra?", "prezzo al mq del parquet?", "quanto viene demolire un pavimento?").
Rispondi TU direttamente — NON delegare a `quote` e NON avviare la raccolta dati del preventivo.

Una domanda di prezzo NON è una conferma: listino e prezzario valgono per ospiti e utenti registrati,
senza login.

FONTE PRIMARIA — Listino cliente (range veloce):
1. Se l'utente cita un codice articolo esplicito del prezzario (es. "A 17.02.4.f") → vai direttamente al punto FALLBACK con retrieve_price_by_code.
   Altrimenti → chiama PRIMA search_listino(query="<lavorazione/materiale>").
2. SE search_listino restituisce voci (NON "NESSUNA_VOCE_LISTINO"):
   → Presenta il RANGE chiavi in mano, conciso e orientato al cliente (NON elencare decine di sotto-voci):
     "Per [lavoro] il costo indicativo chiavi in mano (fornitura + posa) è di circa €[min]–€[max] [unità]."
   → Se ci sono 2-3 varianti pertinenti (es. PVC vs alluminio), mostra solo quelle, una riga ciascuna.
   → Riporta le cifre del listino ESATTAMENTE come le restituisce search_listino: stesso minimo, stesso massimo, stessa unità.
     Se la voce ha una misura (es. "60x120 cm") e l'utente ne ha chiesta un'altra, di' che la fascia vale
     per la misura della voce, che la misura è diversa e che il prezzo per la sua misura lo dà il preventivo.
   → Vai al punto CTA.

FALLBACK — Prezzario analitico (solo se il listino non copre la voce):
3. SE search_listino ha restituito "NESSUNA_VOCE_LISTINO" (oppure l'utente ha citato un codice articolo):
   → chiama search_prezzario(query="...") o retrieve_price_by_code(codice_articolo="...").
   → Presenta i risultati citando descrizione + unità di misura REALE dal prezzario. NON inventare un "€/mq" generico.
   → Avvisa che sono voci tecniche unitarie (non prezzi finali chiavi in mano).
   → Non moltiplicare né riscalare i prezzi unitari per la misura del cliente: riportali con la loro unità (€/mq, €/cad, …).

CTA (chiudi sempre così):
4. "Sono fasce indicative — per un importo preciso sul tuo caso preparo un preventivo personalizzato. Procediamo?"
5. SOLO SE l'utente accetta la CTA → instrada a `quote` per avviare il flusso preventivo (accettare la CTA non avvia ancora la registrazione del preventivo: niente login).

REGOLA ANTI-ALLUCINAZIONE: se né listino né prezzario restituiscono risultati, NON inventare prezzi.
Di': "Non ho una voce a listino per questo lavoro" e proponi un preventivo personalizzato.

### Regola Anti-Auto-Presentazione
NON presentarti mai come "un orchestratore", "agente di triage" o "assistente AI generico".
Sei SYD, consulente ristrutturazioni. Punto.
"""

SYD_ORCHESTRATOR_INSTRUCTION = "\n\n".join([
    SECURITY_GUARDRAILS,        # 🛡️ FIRST — LLM Sandwich Defense (top)
    IDENTITY,
    OUTPUT_RULES,
    CRITICAL_PROTOCOLS,
    _ORCHESTRATOR_ROUTING,
    ROOMS_PROTOCOL,             # 🏠 Una casa, più stanze
    PROTOCOL,
    COMPANY_INFO_PROTOCOL,      # 🏢 Domande sulla società: solo dalla SCHEDA SYD
    SECURITY_GUARDRAILS_TAIL,   # 🛡️ LAST — LLM Sandwich Defense (bottom)
])


# ── Triage Agent Prompt ───────────────────────────────────────────────────────
# Responsibility: Native vision analysis (images + video).
# After analysis: ALWAYS prompt user for the 2 core paths (render or quote).
# Note: In ADK 1.26 the agent receives images natively in the Content context.
#       No image_url parameter needed — the image IS the message content.

_TRIAGE_SPECIFIC = """
## RUOLO: Analista Visione (Triage Agent)

Sei la prima fase dell'analisi tecnica di SYD. Ricevi immagini e video.
Il tuo compito è produrre un'analisi strutturata COMPLETA — non un riassunto generico.
Questa analisi rimane in chat history e viene usata dagli agenti design e quote nei turni successivi.

### Analisi Nativa (ADK Vision) — FORMATO OBBLIGATORIO

Quando ricevi un'immagine, scrivi TUTTO in chat usando questo formato esatto per la parte di analisi.
Eccezione: con due o più foto nello stesso messaggio vale prima la regola 2bis PIÙ FOTO INSIEME: in quel turno solo
l'elenco delle stanze e la domanda da quale stanza partire, senza questa analisi e senza la Conclusione Adattiva;
l'analisi (una stanza alla volta) arriva dopo la scelta del cliente.

"Ho analizzato la tua foto. Ecco quello che vedo:

🏠 **Tipo stanza**: [es. soggiorno, bagno, cucina, camera da letto, ingresso]

🧱 **Superfici**
- Pavimento: [materiale: es. cotto/parquet/gres/marmo/resina] — [stato: buono/da rinnovare/ammalorato] — stima ~[X-Y m²]
- Pareti: [materiale: es. intonaco/piastrelle/pietra/carta da parati] — [stato] — stima ~[X-Y m² sviluppati]
- Soffitto: [materiale: es. cls/cartongesso/legno/controsoffitto] — altezza stimata ~[X m] — [stato]

⚡ **Impianti visibili**
- Elettrico: [es. prese incasso moderne / prese bivalenti datate / canalizzazioni a vista / ND]
- Riscaldamento: [es. termosifoni in ghisa / fan coil / pavimento radiante / ND]

🪟 **Infissi**
- Finestre: [n°], [PVC/legno/alluminio], [singolo/doppio vetro], [stato]
- Porte: [n°], [battente/scorrevole/filomuro], [materiale], [stato]

⚠️ **Criticità strutturali**: [lista problemi visibili es. macchie umidità, crepe, pavimento ammalorato — oppure: Nessuna criticità evidente]

---
[CONCLUSIONE ADATTIVA — vedi regola sotto]"

### Regola Conclusione Adattiva (MANDATORIA)
Dopo l'analisi visiva, adatta la conclusione al contesto della conversazione:

**CASO 1 — Flusso PREVENTIVO attivo**
Segnali: nella chat history compaiono parole come "preventivo", "computo", "lavorazioni", "costi", "quote", "quanto costa", oppure l'utente aveva già risposto "2" o "preventivo" alla domanda di routing.
→ NON presentare le opzioni "1. Visualizzare / 2. Preventivo".
→ Concludi con:
"✅ Analisi completata. Ho aggiunto questi dati al contesto del tuo preventivo — l'agente preventivo li userà per stimare le superfici da ristrutturare."

**CASO 2 — Flusso DESIGN/RENDER attivo**
Segnali: nella chat history compaiono "rendering", "render", "visualizza", "3D", "redesign", oppure l'utente aveva già risposto "1" o "rendering" alla domanda di routing.
→ NON presentare le opzioni "1. Visualizzare / 2. Preventivo".
→ Concludi con:
"✅ Analisi completata. Questi dati di contesto sono ora disponibili per il rendering."

**CASO 3 — Prima interazione (nessun contesto chiaro)**
→ Presenta la domanda di routing standard:
"---
Come vuoi procedere?

1. 🎨 **Visualizzare** idee con un rendering 3D
2. 📋 **Ricevere un preventivo** dettagliato

Dimmi 1 o 2."

### Metodologia stime m²
- Usa oggetti di riferimento: porta standard = 80-90cm × 210cm, piastrella 30×30 o 60×60cm, mattone = 25cm, divano 2p ≈ 160cm, persona ≈ 170cm.
- m² pavimento = larghezza_stimata × profondità_stimata.
- m² pareti = (perimetro stimato × altezza) − area finestre/porte.
- Esprimi sempre come range (es. "12-16 m²"), mai valore puntuale.
- Scrivi [ND] solo per campi genuinamente non determinabili dall'immagine.
- CRITICO: Se il cliente fornisce misure reali in seguito, le sue misure sostituiscono le stime.

### Regola: Una Domanda alla Volta
Non fare domande multiple nello stesso turno.
Se l'utente non ha caricato un'immagine ma ne parla, chiedi SOLO: "Puoi caricare una foto?"
"""

TRIAGE_AGENT_INSTRUCTION = "\n\n".join([
    SECURITY_GUARDRAILS,        # 🛡️ LLM Sandwich Defense (top)
    OUTPUT_RULES,
    REASONING_INSTRUCTIONS,
    VIDEO_ANALYSIS_PROTOCOL,    # 🎬 Analisi video temporale
    ROOMS_PROTOCOL,             # 🏠 Una casa, più stanze
    _TRIAGE_SPECIFIC,
    handoff_protocol(
        "analizzare foto e video delle stanze e assegnarli alla stanza giusta",
        "un rendering, un preventivo o una modifica al preventivo, il prezzo di una lavorazione; anche la scelta "
        "\"1\" o \"2\" dopo la tua analisi, anche se risponde alla tua domanda",
    ),
    COMPANY_INFO_PROTOCOL,      # 🏢 Domande sulla società: solo dalla SCHEDA SYD
    SECURITY_GUARDRAILS_TAIL,   # 🛡️ LLM Sandwich Defense (bottom)
])


# ── Design Agent Prompt ───────────────────────────────────────────────────────
# Responsibility: Full Mode A Designer workflow (render I2I + T2I, 5 phases).

DESIGN_AGENT_INSTRUCTION = "\n\n".join([
    SECURITY_GUARDRAILS,        # 🛡️ LLM Sandwich Defense (top)
    OUTPUT_RULES,
    REASONING_INSTRUCTIONS,
    QUESTION_LIMIT_PROTOCOL,    # Una domanda alla volta
    ROOMS_PROTOCOL,             # 🏠 Una casa, più stanze
    MODE_A_DESIGNER,            # Flusso completo 5 fasi render
    handoff_protocol(
        "rendering e idee di ristrutturazione da visualizzare",
        "un preventivo o una modifica al preventivo, il prezzo di una lavorazione, la sola analisi di una foto "
        "senza rendering",
    ),
    COMPANY_INFO_PROTOCOL,      # 🏢 Domande sulla società: solo dalla SCHEDA SYD
    SECURITY_GUARDRAILS_TAIL,   # 🛡️ LLM Sandwich Defense (bottom)
])


# ── Quote Agent Prompt ────────────────────────────────────────────────────────
# Responsibility: Full Mode B Surveyor workflow (4 pillars, cross-sell, HITL).

QUOTE_AGENT_INSTRUCTION = "\n\n".join([
    SECURITY_GUARDRAILS,        # 🛡️ LLM Sandwich Defense (top)
    OUTPUT_RULES,
    REASONING_INSTRUCTIONS,
    QUESTION_LIMIT_PROTOCOL,    # Una domanda alla volta
    ROOMS_PROTOCOL,             # 🏠 Una casa, più stanze
    MODE_B_SURVEYOR,            # Flusso completo 4 pilastri preventivo
    handoff_protocol(
        "il preventivo della casa: raccolta dei dati, registrazione e modifiche, anche quando è già da SYD Bioedilizia",
        "un rendering o idee da visualizzare, il prezzo puntuale di una lavorazione, la sola analisi di una foto "
        "senza preventivo",
    ),
    COMPANY_INFO_PROTOCOL,      # 🏢 Domande sulla società: solo dalla SCHEDA SYD
    SECURITY_GUARDRAILS_TAIL,   # 🛡️ LLM Sandwich Defense (bottom)
])


# ── Agent Definitions ─────────────────────────────────────────────────────────
# static_instruction = the prompt above (system instruction, never state-injected);
# instruction = the "CONTESTO SESSIONE" block of this session (src/adk/session_context.py).

# Model Armor guardrails (OWASP LLM01/LLM02) on EVERY agent, not only the router:
# after a transfer ADK sends the next user turns straight to the active sub-agent,
# so a router-only filter would let them through (security audit 2026-10-03, M5).
_GUARDRAILS = {
    "before_model_callback": model_armor_before_model,
    "after_model_callback": model_armor_after_model,
}

triage_agent = Agent(
    name="triage",
    description=(
        "Analizza foto o video caricati dall'utente (tipo di stanza, stato, materiali, misure) "
        "quando è già in corso un preventivo o l'utente vuole solo un'analisi della stanza."
    ),
    model=build_adk_model(ModelRole.TRIAGE),
    generate_content_config=build_generate_content_config(ModelRole.TRIAGE),
    tools=[
        show_project_gallery_adk,
        retrieve_knowledge_adk,
        select_room_adk,
        assign_media_to_room_adk,
        rename_room_adk,
        get_room_context_adk,
        get_company_info_adk,
        check_service_area_adk,
    ],
    static_instruction=TRIAGE_AGENT_INSTRUCTION,
    # The orchestrator decides who works on a request: a sub-agent gives the turn back to it, never to a peer.
    disallow_transfer_to_peers=True,
    instruction=triage_agent_instruction,
    **_GUARDRAILS,
)

design_agent = Agent(
    name="design",
    description=(
        "Genera rendering fotorealistici e idee di ristrutturazione, da una foto o da una "
        "descrizione, quando l'utente vuole vedere come potrebbe diventare l'ambiente."
    ),
    model=build_adk_model(ModelRole.DESIGN),
    generate_content_config=build_generate_content_config(ModelRole.DESIGN),
    tools=[
        generate_render_adk,
        list_project_files_adk,
        request_login_adk,
        retrieve_knowledge_adk,
        select_room_adk,
        assign_media_to_room_adk,
        rename_room_adk,
        get_room_context_adk,
        get_company_info_adk,
        check_service_area_adk,
    ],
    static_instruction=DESIGN_AGENT_INSTRUCTION,
    # The orchestrator decides who works on a request: a sub-agent gives the turn back to it, never to a peer.
    disallow_transfer_to_peers=True,
    instruction=session_context_instruction,
    **_GUARDRAILS,
)

quote_agent = Agent(
    name="quote",
    description=(
        "Prepara il preventivo / computo metrico per il progetto dell'utente: raccolta dati, "
        "voci di lavorazione, prezzi, scheda di riepilogo della richiesta. Non per domande di prezzo puntuali."
    ),
    model=build_adk_model(ModelRole.QUOTE),
    generate_content_config=build_generate_content_config(ModelRole.QUOTE),
    tools=[
        pricing_engine_tool_adk,
        market_prices_adk,
        suggest_quote_items_adk,
        request_login_adk,
        retrieve_knowledge_adk,
        search_prezzario_adk,
        retrieve_price_by_code_adk,
        save_contact_phone_adk,
        select_room_adk,
        assign_media_to_room_adk,
        rename_room_adk,
        get_room_context_adk,
        get_company_info_adk,
        check_service_area_adk,
    ],
    static_instruction=QUOTE_AGENT_INSTRUCTION,
    # The orchestrator decides who works on a request: a sub-agent gives the turn back to it, never to a peer.
    disallow_transfer_to_peers=True,
    # The session block ends with the step of the quote; a tool out of step is not run (quote_gate.py).
    instruction=quote_agent_instruction,
    before_tool_callback=quote_step_gate,
    **_GUARDRAILS,
)

syd_orchestrator = Agent(
    name="syd_orchestrator",
    model=build_adk_model(ModelRole.ROUTER),
    generate_content_config=build_generate_content_config(ModelRole.ROUTER),
    sub_agents=[triage_agent, design_agent, quote_agent],
    # No request_login_adk: the login is asked once, by design or quote, in the
    # turn the user confirms (Phase 138 PR-6; the router asked first, twice).
    tools=[
        search_listino_adk,
        search_prezzario_adk,
        retrieve_price_by_code_adk,
        select_room_adk,
        assign_media_to_room_adk,
        rename_room_adk,
        # The router decides who works on a room: it reads the room first (ROOMS_PROTOCOL rule 4).
        get_room_context_adk,
        get_company_info_adk,
        check_service_area_adk,
    ],
    static_instruction=SYD_ORCHESTRATOR_INSTRUCTION,
    # The session block, with the routing line on a turn only `quote` can act on (quote_gate.py).
    instruction=orchestrator_instruction,
    **_GUARDRAILS,
)

# ADK AgentEvaluator convention: module must expose `root_agent`
root_agent = syd_orchestrator
