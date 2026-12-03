import { useMutation, useQueryClient } from '@tanstack/react-query';
import { quotesApi } from '@/lib/quotes-api';
import { CONFIRMATIONS_QUERY_KEY } from './use-confirmations';
import { HOUSE_QUOTE_QUERY_KEY } from './use-house-quote';
import { QUOTES_QUERY_KEY } from './use-quotes';

/**
 * "Invia richiesta": the quote of the house goes to the team for review; with `proposal`, the change
 * asked in the chat while the admin has the quote (it waits for this button, decision of 2 Dec 2026).
 */
export function useSubmitQuote() {
    const queryClient = useQueryClient();

    return useMutation({
        mutationFn: ({ projectId, idempotencyKey, proposal = false }: {
            projectId: string;
            idempotencyKey: string;
            proposal?: boolean;
        }) =>
            proposal
                ? quotesApi.submitProposal(projectId, idempotencyKey)
                : quotesApi.submitQuote(projectId, idempotencyKey),
        // Read again after a refusal too: a 404/409 means the change no longer waits, the card hides the button.
        onSettled: () => {
            // The house shows the new quote status; the "Preventivi" page lists the request; the
            // chat's summary card turns read-only (the quote is with the team).
            queryClient.invalidateQueries({ queryKey: HOUSE_QUOTE_QUERY_KEY });
            queryClient.invalidateQueries({ queryKey: CONFIRMATIONS_QUERY_KEY });
            queryClient.invalidateQueries({ queryKey: QUOTES_QUERY_KEY });
        },
    });
}
