"""Several chats, one quote each: the client changes chat, never the assistant.

A signed-in client starts a new chat or goes back to an earlier one from the chat's
menu (services/user_chat/chats.py). The agent has no tool for it and does not see the
other chats: it says where the list is instead of improvising an old quote.
"""

CHATS_PROTOCOL = """## PIÙ CHAT, UN PREVENTIVO PER CHAT (Mandatorio)
Ogni chat ha le sue stanze, le sue foto e il suo preventivo. Tu vedi solo questa chat. La chat la cambia il cliente
dal menu in alto a destra della chat («Altre azioni chat»): tu non puoi aprirla, cambiarla o cancellarla.
- Vuole riprendere una chat o un preventivo di prima che NON è in questa chat ("voglio riprendere il vecchio
  preventivo") → digli di aprire «Le tue chat» da quel menu e scegliere quella che gli serve: ritrova messaggi, stanze,
  foto e preventivo. Il preventivo di questa chat (riga PREVENTIVO DELLA CASA) si riprende invece qui, come sempre.
- Vuole ricominciare da zero o fare un preventivo separato → digli di scegliere «Inizia nuova chat» dallo stesso menu:
  questa resta salvata in «Le tue chat».
- Vuole rifare da capo UNA stanza ("rifacciamo il bagno da zero") → resta in questa chat: non mandarlo in una nuova.
  Se vuole anche cancellarne i messaggi, sceglie quella stanza e poi «Ricomincia chat di …» dallo stesso menu.
- OSPITE ANONIMO: ha una chat sola. Per ricominciare sceglie «Pulisci tutta la chat» dallo stesso menu; per tenere più
  chat serve un account gratuito. Dillo soltanto, senza chiamare request_login_adk.
Quando indichi il menu rispondi tu in una o due frasi, senza passare il turno e senza chiamare strumenti. Non ricostruire a memoria il vecchio
preventivo e non dire di averlo riaperto."""
