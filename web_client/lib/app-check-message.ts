/**
 * What the user reads when the backend refuses a request for a missing or
 * invalid App Check token (`APP_CHECK_FAILED`), in the chat, the API calls and
 * the uploads alike. The browser's security check (reCAPTCHA) did not pass:
 * private browsing is the first thing the user can change, then a reload, then
 * a content blocker that stops the reCAPTCHA script.
 */
export const APP_CHECK_FAILED_MESSAGE =
    'Verifica di sicurezza non riuscita. Se navighi in incognito, apri il sito in una finestra normale. Altrimenti ricarica la pagina; se non basta, disattiva i blocchi dei contenuti per questo sito.';
