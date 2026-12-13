/**
 * What the user reads when the backend refuses a request for a missing or
 * invalid App Check token (`APP_CHECK_FAILED`), in the chat, the API calls and
 * the uploads alike. The browser's security check (reCAPTCHA) did not pass:
 * private browsing is the first thing the user can change, then a reload.
 */
export const APP_CHECK_FAILED_MESSAGE =
    'La verifica di sicurezza del browser non è riuscita. Se stai navigando in incognito (navigazione privata), apri il sito in una finestra normale. Altrimenti ricarica la pagina e riprova.';
