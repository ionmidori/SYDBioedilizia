import { useEffect, useState } from 'react';
import { useConfirmations } from './use-confirmations';

/** How long the card waits for an answer to the question about the photo. */
export const CARD_WAIT_MS = 2 * 60 * 1000;
// How long it waits for the state, or for the next reply to reach the history.
const READ_LIMIT_MS = 5000;
const NONE: readonly string[] = [];

interface CardHoldInput {
  /** `null`: a guest or no project, nothing is read. */
  projectId: string | null;
  /** The reply the card goes under. */
  cardMessageId: string | null;
  /** Its visible text. */
  replyText: string;
  /** Written in this page, not read from the history. */
  live: boolean;
  /** SYD is answering. */
  busy: boolean;
  /** Another message came after that reply. */
  answered: boolean;
  /** The newest reply of this page is not in the history yet: the card may be about to move under it. */
  replyPending: boolean;
}

interface CardHold {
  held: boolean;
  /** The open questions to write above the card: SYD's reply no longer keeps them in sight. */
  reminder: readonly string[];
}

/** Letters and digits only, in lower case: the model may add bold or change the punctuation. */
function wordsOf(text: string): string {
  return ` ${text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()} `;
}

function repeats(reply: string, questions: readonly string[]): boolean {
  const said = wordsOf(reply);
  return questions.every((question) => said.includes(wordsOf(question)));
}

/**
 * The card with "Invia richiesta" waits while SYD asks about the windows the photo shows
 * (1.1-bis), only in the page where the reply was written: a reload or another device shows it,
 * as does leaving the page while it waits. In doubt it is shown: a failure never leaves the
 * client without the button.
 */
export function useCardHold({
  projectId,
  cardMessageId,
  replyText,
  live,
  busy,
  answered,
  replyPending,
}: CardHoldInput): CardHold {
  // The cards already shown in this page, never hidden again (the send dialog may be open on
  // one), each with whether the open question goes above it.
  const [shown, setShown] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  // Cards on screen for a reply read from the history. The signals of the card add no message, so
  // the turn one starts counts that reply as written now: its card must not be taken away.
  const [fromHistory, setFromHistory] = useState<ReadonlySet<string>>(() => new Set());
  if (cardMessageId !== null && !live && !fromHistory.has(cardMessageId)) {
    setFromHistory(new Set(fromHistory).add(cardMessageId));
  }
  const writtenNow = live && cardMessageId !== null && !fromHistory.has(cardMessageId);
  // The questions a reply has already put in front of the client on this page.
  const [read, setRead] = useState<ReadonlySet<string>>(() => new Set());
  const reading = projectId !== null && cardMessageId !== null && !busy && !answered;
  const { data, isError, isFetchedAfterMount, refetch } = useConfirmations(reading ? projectId : null);
  const questions = (reading && data?.photo_questions) || NONE;
  const said = repeats(replyText, questions);
  if (said && questions.some((question) => !read.has(question))) setRead(new Set([...read, ...questions]));
  // Neither this reply nor an earlier one shows it: it goes above the card.
  const missed = !said && !questions.every((question) => read.has(question));
  const waiting = writtenNow && projectId !== null && !shown.has(cardMessageId);

  // Only the state read after the turn decides (`isFetchedAfterMount`): a copy from before is not enough.
  useEffect(() => {
    if (reading) void refetch({ cancelRefetch: false });
  }, [reading, cardMessageId, refetch]);

  // How long the card stays hidden from now; null: nothing to count.
  let after: number | null = null;
  let remind = false;
  if (waiting && !busy) {
    if (answered) after = replyPending ? READ_LIMIT_MS : 0;
    else if (!isFetchedAfterMount) after = READ_LIMIT_MS;
    else if (isError || questions.length === 0) after = 0;
    else if (said) {
      after = CARD_WAIT_MS;
      remind = true;
    } else {
      after = 0;
      remind = missed;
    }
  }

  useEffect(() => {
    if (after === null || cardMessageId === null) return;
    const show = (withQuestion: boolean) => setShown((prev) => new Map(prev).set(cardMessageId, withQuestion));
    if (after !== CARD_WAIT_MS) {
      // A timer even for "now": the state is never set while the effect runs.
      const timer = setTimeout(() => show(remind), after);
      return () => clearTimeout(timer);
    }
    const start = () => setTimeout(() => show(true), CARD_WAIT_MS);
    let timer = start();
    const restart = () => {
      clearTimeout(timer);
      timer = start();
    };
    // The client left the page: back on it, the card is there.
    const showIfLeft = () => {
      if (document.visibilityState === 'hidden') show(false);
    };
    const alreadyLeft = setTimeout(showIfLeft);
    window.addEventListener('input', restart);
    document.addEventListener('visibilitychange', showIfLeft);
    return () => {
      clearTimeout(timer);
      clearTimeout(alreadyLeft);
      window.removeEventListener('input', restart);
      document.removeEventListener('visibilitychange', showIfLeft);
    };
  }, [after, remind, cardMessageId]);

  const remindNow = writtenNow ? shown.get(cardMessageId) === true : missed;
  return { held: waiting, reminder: !waiting && remindNow ? questions : NONE };
}
