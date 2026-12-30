import { fireEvent, render, screen } from '@testing-library/react';
import { MutableRefObject } from 'react';
import { ChatMessages } from '../ChatMessages';
import { useCardHold } from '@/hooks/use-card-hold';
import type { Message, ToolInvocation } from '@/types/chat';

// When the card waits is the hook's job (use-card-hold.test.tsx): here what the chat tells it,
// and what it does with the answer.
jest.mock('@/hooks/use-card-hold', () => ({ useCardHold: jest.fn() }));
const useHold = useCardHold as jest.Mock;
let mockUser: { isAnonymous: boolean } | null = { isAnonymous: false };
jest.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: mockUser }) }));

beforeEach(() => {
  mockUser = { isAnonymous: false };
  useHold.mockReset();
  useHold.mockReturnValue({ held: false, reminder: [] });
});

// The card is MessageItem's job (MessageItem.test.tsx): here only what ChatMessages tells it.
jest.mock('@/components/chat/MessageItem', () => ({
  MessageItem: ({
    message,
    showConfirmations,
    cardReminder,
    onCardSignal,
  }: {
    message: Message;
    showConfirmations?: boolean;
    cardReminder?: string;
    onCardSignal?: (event: 'card_confirmed' | 'quote_sent') => void;
  }) => (
    <div data-testid={`message-${message.id}`} data-confirmations={String(Boolean(showConfirmations))}>
      {cardReminder && <p data-testid={`reminder-${message.id}`}>{cardReminder}</p>}
      <button type="button" onClick={() => onCardSignal?.('quote_sent')}>{`done-${message.id}`}</button>
    </div>
  ),
}));

const quoteTool = (state: ToolInvocation['state'] = 'result'): ToolInvocation => ({
  toolCallId: 'c1',
  toolName: 'suggest_quote_items',
  state,
  args: {},
});
const assistant = (id: string, toolInvocations?: ToolInvocation[]) =>
  ({ id, role: 'assistant', content: 'ok', toolInvocations }) as Message;
const user = (id: string) => ({ id, role: 'user', content: 'ciao' }) as Message;

const refs = {
  messagesContainerRef: {
    current: null,
  } as MutableRefObject<HTMLDivElement | null>,
  messagesEndRef: { current: null } as MutableRefObject<HTMLDivElement | null>,
};

const shown = (id: string) => screen.getByTestId(`message-${id}`).dataset.confirmations;

describe('ChatMessages — where the confirmation card goes', () => {
  it('only under the last reply that prepared the quote', () => {
    const messages = [assistant('a', [quoteTool()]), user('u'), assistant('b', [quoteTool()]), assistant('c')];
    render(<ChatMessages messages={messages} isLoading={false} sessionId="s1" {...refs} />);

    expect(shown('a')).toBe('false');
    expect(shown('b')).toBe('true');
    expect(shown('c')).toBe('false');
  });

  it('finds the tool in the history version of a live message (the AI SDK strips it)', () => {
    const live = {
      id: 'a',
      role: 'assistant',
      parts: [{ type: 'text', text: 'ok' }],
    } as Message;
    render(
      <ChatMessages
        messages={[live]}
        historyMessages={[assistant('a', [quoteTool()])]}
        isLoading={false}
        sessionId="s1"
        {...refs}
      />,
    );

    expect(shown('a')).toBe('true');
  });

  it('nowhere while the quote tool is still running', () => {
    render(<ChatMessages messages={[assistant('a', [quoteTool('call')])]} isLoading sessionId="s1" {...refs} />);

    expect(shown('a')).toBe('false');
  });
});

describe('ChatMessages — the signals of the card', () => {
  it('hands every message the callback of the chat', () => {
    const onCardSignal = jest.fn();
    render(
      <ChatMessages
        messages={[assistant('a', [quoteTool()])]}
        isLoading={false}
        sessionId="s1"
        onCardSignal={onCardSignal}
        {...refs}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'done-a' }));

    expect(onCardSignal).toHaveBeenCalledWith('quote_sent');
  });
});

describe('ChatMessages — the card that waits for an answer', () => {
  const QUESTION = 'In Camera vedo 3 finestre: le cambiamo tutte o una sola?';
  const REMINDER = `${QUESTION}\nPuoi rispondermi qui, oppure inviare già la richiesta.`;
  const asking = { id: 'b', role: 'assistant', parts: [{ type: 'text', text: QUESTION }] } as Message;
  const history = [assistant('b', [quoteTool()])];
  const chat = (props: Partial<React.ComponentProps<typeof ChatMessages>> = {}) => (
    <ChatMessages messages={[asking]} historyMessages={history} isLoading={false} sessionId="s1" {...refs} {...props} />
  );
  const told = () => useHold.mock.lastCall?.[0];

  it('draws no card while it is held', () => {
    useHold.mockReturnValue({ held: true, reminder: [] });
    render(chat());

    expect(shown('b')).toBe('false');
    expect(screen.queryByTestId('reminder-b')).not.toBeInTheDocument();
  });

  it('writes the open question on the reply with the card, and reads it out', () => {
    useHold.mockReturnValue({ held: false, reminder: [QUESTION] });
    render(chat({ messages: [assistant('a'), asking] }));

    expect(shown('b')).toBe('true');
    expect(screen.getByTestId('reminder-b')).toHaveTextContent(REMINDER, { normalizeWhitespace: false });
    expect(screen.queryByTestId('reminder-a')).not.toBeInTheDocument();
    expect(screen.getByRole('status').textContent).toBe(REMINDER);
  });

  it('has an empty status region until there is something to say', () => {
    render(chat());

    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });

  it('tells the hook which reply holds the card and what it says', () => {
    render(chat());

    expect(told()).toEqual({
      projectId: 's1',
      cardMessageId: 'b',
      replyText: QUESTION,
      live: false,
      busy: false,
      answered: false,
      replyPending: false,
    });
  });

  it('knows a reply written in this page, and SYD answering', () => {
    const view = render(chat({ isLoading: true, replyId: 'b' }));
    expect(told()).toMatchObject({ live: true, busy: true });
    // From the first render: a reply seen as read from the history is never held.
    expect(useHold.mock.calls.map(([input]) => input.live)).not.toContain(false);

    view.rerender(chat({ replyId: 'b' }));

    expect(told()).toMatchObject({ live: true, busy: false, answered: false, replyPending: false });
  });

  it('knows that the chat went on, even in another room', () => {
    render(chat({ replyId: 'z' }));

    expect(told()).toMatchObject({ answered: true });
  });

  it('knows that the new reply of this page is not in the history yet', () => {
    const next = { id: 'c', role: 'assistant', parts: [{ type: 'text', text: 'Aggiornata.' }] } as Message;
    const messages = [asking, user('u'), next];
    const view = render(chat({ messages, isLoading: true, replyId: 'c' }));

    view.rerender(chat({ messages, replyId: 'c' }));
    expect(told()).toMatchObject({ cardMessageId: 'b', answered: true, replyPending: true });

    view.rerender(chat({ messages, replyId: 'c', historyMessages: [...history, assistant('c')] }));
    expect(told()).toMatchObject({ replyPending: false });
  });

  it('asks nothing for a guest', () => {
    mockUser = { isAnonymous: true };
    render(chat());

    expect(told()).toMatchObject({ projectId: null });
  });
});
