# ADR-001 — Letture in tempo reale: `onSnapshot` invece di SSE dal backend

- **Stato:** accettata il 26 febbraio 2026, riverificata sul codice il 23 dicembre 2026
- **Codice:** `web_client/hooks/` (elenco sotto), `firestore.rules`

## Contesto

Il flusso del progetto è `web_client` → backend FastAPI → ADK, e il frontend non dovrebbe leggere il database. Alcuni dati però cambiano mentre l'utente guarda la pagina: i messaggi della chat, le stanze, i file della casa, le preferenze.

## Opzioni

1. **Farli passare dal backend con SSE.** Rispetta il flusso senza eccezioni. Ogni scheda aperta però tiene occupata una connessione su Cloud Run, serve un listener Firestore per connessione e gli aggiornamenti fanno un passaggio in più.
2. **Leggerli dal client con `onSnapshot`.** Nessuna connessione a carico del backend e aggiornamenti diretti. L'accesso è protetto dalle regole Firestore, non dal codice del backend, e il frontend dipende dall'SDK di Firebase.

## Decisione

Opzione 2, come **eccezione limitata alla lettura**. Un `onSnapshot` è ammesso solo se:

1. legge dati dell'utente autenticato, e `firestore.rules` lo impone;
2. non scrive: ogni modifica passa da un'API del backend, e le regole negano le scritture del client;
3. non contiene logica di business: converte il documento nel tipo della UI e basta;
4. non si apre senza utente o senza id, gestisce l'errore e chiude il listener quando il componente si smonta;
5. cita questo ADR nel commento ed è nell'elenco qui sotto.

Lo streaming delle risposte di SYD non rientra nell'eccezione: arriva dal backend.

## Punti d'uso

| Hook | Percorso Firestore | Regola di lettura |
|---|---|---|
| `useChatHistory` | `sessions/{id}/messages` | la sessione esiste ed è dell'utente |
| `useProjectRooms` | `projects/{id}/rooms` | il progetto esiste ed è dell'utente |
| `useHouseFiles` | `projects/{id}/files` | il progetto esiste ed è dell'utente |
| `useUserPreferences` | `users/{uid}/preferences/general` | `uid` è quello dell'utente |

Per tutti e quattro le regole hanno `allow write: if false`.

## Conseguenze

- Le regole Firestore sono il controllo di accesso di queste letture: una modifica a `firestore.rules` va trattata come una modifica di sicurezza.
- La forma dei documenti letti è un contratto tra backend e frontend: se il backend cambia un campo, va aggiornato anche l'hook.
- Se un dato richiede filtri o permessi che le regole non sanno esprimere, si passa dal backend.

## Storia

La prima versione è del 26 febbraio 2026 (`5d61ab62`) ed è uscita dal repository con `b907f8a1`, mentre il codice continuava a citarla. Da allora la vista `ProjectFilesView` è stata sostituita da `useHouseFiles` e si è aggiunto `useProjectRooms`.
