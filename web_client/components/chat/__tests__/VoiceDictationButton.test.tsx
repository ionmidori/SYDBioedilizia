import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  VoiceDictationButton,
  type VoiceDictationButtonProps,
} from '../VoiceDictationButton';
import { triggerHaptic } from '@/lib/haptics';

jest.mock('lucide-react', () => ({
  Mic: (props: React.SVGProps<SVGSVGElement>) => <svg data-testid="icon-mic" {...props} />,
  Square: (props: React.SVGProps<SVGSVGElement>) => <svg data-testid="icon-square" {...props} />,
  Loader2: (props: React.SVGProps<SVGSVGElement>) => <svg data-testid="icon-loader" {...props} />,
  X: (props: React.SVGProps<SVGSVGElement>) => <svg data-testid="icon-x" {...props} />,
}));

let mockReducedMotion = false;
let mockHoldExitingChildren = false;

jest.mock('framer-motion', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const ReactActual = require('react') as typeof import('react');

  function MockAnimatePresence({ children }: React.PropsWithChildren<unknown>) {
    const prevChildRef = ReactActual.useRef<React.ReactElement | null>(null);
    const currentChild = ReactActual.isValidElement(children) ? children : null;

    if (
      mockHoldExitingChildren &&
      prevChildRef.current &&
      prevChildRef.current.key !== currentChild?.key &&
      (prevChildRef.current.props as { exit?: unknown })?.exit !== undefined
    ) {
      // Mirrors Framer Motion AnimatePresence mode="wait": while the same
      // AnimatePresence stays mounted, an exiting child remains in the DOM
      // until its exit animation finishes.
      return prevChildRef.current;
    }

    prevChildRef.current = currentChild;
    return <>{children}</>;
  }

  return {
    motion: {
      button: ({
        children,
        ...rawProps
      }: React.PropsWithChildren<
        React.ButtonHTMLAttributes<HTMLButtonElement> & {
          whileTap?: unknown;
          transition?: unknown;
        }
      >) => {
        const props = { ...rawProps };
        delete props.whileTap;
        delete props.transition;
        return <button {...props}>{children}</button>;
      },
      div: ({
        children,
        ...rawProps
      }: React.PropsWithChildren<
        React.HTMLAttributes<HTMLDivElement> & {
          initial?: unknown;
          animate?: unknown;
          exit?: unknown;
          transition?: unknown;
        }
      >) => {
        const props = { ...rawProps };
        delete props.initial;
        delete props.animate;
        delete props.exit;
        delete props.transition;
        return <div {...props}>{children}</div>;
      },
      span: ({
        children,
        ...rawProps
      }: React.PropsWithChildren<
        React.HTMLAttributes<HTMLSpanElement> & {
          animate?: unknown;
          transition?: unknown;
        }
      >) => {
        const props = { ...rawProps };
        delete props.animate;
        delete props.transition;
        return <span {...props}>{children}</span>;
      },
    },
    AnimatePresence: MockAnimatePresence,
    useReducedMotion: () => mockReducedMotion,
  };
});

jest.mock('@/lib/haptics', () => ({
  triggerHaptic: jest.fn(),
}));

const DEFAULT_TAILWIND_PALETTE_REGEX =
  /\b(?:bg|text|border|ring)-(?:white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)(?:-\d{2,3})?(?:\/\d+)?\b/;

function makeProps(
  overrides: Partial<VoiceDictationButtonProps> = {},
): VoiceDictationButtonProps {
  return {
    status: 'idle',
    isSupported: true,
    elapsedSeconds: 0,
    remainingSeconds: 60,
    disabled: false,
    onStart: jest.fn(),
    onStop: jest.fn(),
    onCancel: jest.fn(),
    ...overrides,
  };
}

describe('VoiceDictationButton', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockReducedMotion = false;
    mockHoldExitingChildren = false;
  });

  it('returns null when browser does not support voice recording', () => {
    const { container } = render(
      <VoiceDictationButton {...makeProps({ isSupported: false })} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('renders idle microphone button with WCAG attributes and starts on click', async () => {
    const user = userEvent.setup();
    const props = makeProps();
    render(<VoiceDictationButton {...props} />);

    const button = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    expect(button).toBeEnabled();
    expect(screen.getByTestId('icon-mic')).toBeInTheDocument();

    await user.click(button);
    expect(triggerHaptic).toHaveBeenCalledTimes(1);
    expect(props.onStart).toHaveBeenCalledTimes(1);
  });

  it('renders retryable microphone button when status is error', async () => {
    const user = userEvent.setup();
    const props = makeProps({ status: 'error' });
    render(<VoiceDictationButton {...props} />);

    const button = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
    expect(button).toBeEnabled();
    await user.click(button);
    expect(props.onStart).toHaveBeenCalledTimes(1);
  });

  it('disables idle button when disabled prop is true', async () => {
    const user = userEvent.setup();
    const props = makeProps({ disabled: true });
    render(<VoiceDictationButton {...props} />);

    const button = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
    expect(button).toBeDisabled();
    await user.click(button);
    expect(props.onStart).not.toHaveBeenCalled();
  });

  it('shows requesting indicator and announces microphone permission request', () => {
    render(<VoiceDictationButton {...makeProps({ status: 'requesting' })} />);

    const statusRegion = screen.getByRole('status');
    expect(statusRegion).toHaveTextContent('Richiesta accesso al microfono…');
    expect(screen.getByTestId('icon-loader')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Richiesta accesso al microfono...' }),
    ).toBeDisabled();
  });

  it('shows elapsed timer, stop and cancel controls, and announces listening during recording', async () => {
    const user = userEvent.setup();
    const props = makeProps({
      status: 'recording',
      elapsedSeconds: 5,
      remainingSeconds: 55,
    });
    render(<VoiceDictationButton {...props} />);

    expect(screen.getByText('0:05')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Sto ascoltando…');

    const stopButton = screen.getByRole('button', {
      name: 'Ferma registrazione e trascrivi',
    });
    expect(stopButton).toHaveAttribute('aria-pressed', 'true');
    await user.click(stopButton);
    expect(triggerHaptic).toHaveBeenCalledTimes(1);
    expect(props.onStop).toHaveBeenCalledTimes(1);

    const cancelButton = screen.getByRole('button', {
      name: 'Annulla registrazione',
    });
    await user.click(cancelButton);
    expect(props.onCancel).toHaveBeenCalledTimes(1);
  });

  it('switches to explicit countdown in final 15 seconds and announces milestones', () => {
    const { rerender } = render(
      <VoiceDictationButton
        {...makeProps({
          status: 'recording',
          elapsedSeconds: 45,
          remainingSeconds: 15,
        })}
      />,
    );

    expect(screen.getByText('-0:15')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Ancora 15 secondi disponibili.',
    );

    // 1 second later (14s remaining): must NOT revert to "Sto ascoltando…" and re-announce.
    rerender(
      <VoiceDictationButton
        {...makeProps({
          status: 'recording',
          elapsedSeconds: 46,
          remainingSeconds: 14,
        })}
      />,
    );
    expect(screen.getByText('-0:14')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Ancora 15 secondi disponibili.',
    );

    rerender(
      <VoiceDictationButton
        {...makeProps({
          status: 'recording',
          elapsedSeconds: 55,
          remainingSeconds: 5,
        })}
      />,
    );

    expect(screen.getByText('-0:05')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Ancora 5 secondi disponibili.',
    );

    // 1 second later (4s remaining): must stay sticky on the 5s warning.
    rerender(
      <VoiceDictationButton
        {...makeProps({
          status: 'recording',
          elapsedSeconds: 56,
          remainingSeconds: 4,
        })}
      />,
    );
    expect(screen.getByText('-0:04')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Ancora 5 secondi disponibili.',
    );
  });

  it('expands to full width inside the action bar during recording and transcribing without order-first hack', () => {
    const { container, rerender } = render(
      <VoiceDictationButton {...makeProps({ status: 'idle' })} />,
    );
    expect(container.firstElementChild?.className).not.toContain('w-full');

    rerender(<VoiceDictationButton {...makeProps({ status: 'recording' })} />);
    expect(container.firstElementChild?.className).toContain('w-full');
    expect(container.firstElementChild?.className).not.toContain('order-first');

    rerender(<VoiceDictationButton {...makeProps({ status: 'transcribing' })} />);
    expect(container.firstElementChild?.className).toContain('w-full');
    expect(container.firstElementChild?.className).not.toContain('order-first');
  });

  it('cancels on Escape key during recording, requesting, and transcribing', () => {
    const recordingProps = makeProps({ status: 'recording' });
    const { rerender } = render(<VoiceDictationButton {...recordingProps} />);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(recordingProps.onCancel).toHaveBeenCalledTimes(1);

    const transcribingProps = makeProps({ status: 'transcribing' });
    rerender(<VoiceDictationButton {...transcribingProps} />);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(transcribingProps.onCancel).toHaveBeenCalledTimes(1);

    const requestingProps = makeProps({ status: 'requesting' });
    rerender(<VoiceDictationButton {...requestingProps} />);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(requestingProps.onCancel).toHaveBeenCalledTimes(1);
  });

  it('does not call onCancel on Escape when idle', () => {
    const props = makeProps({ status: 'idle' });
    render(<VoiceDictationButton {...props} />);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(props.onCancel).not.toHaveBeenCalled();
  });

  it('intercepts Escape in capture phase before earlier window bubble listeners (e.g. ChatWidget)', () => {
    const observedDefaultPrevented: boolean[] = [];
    const earlierChatWidgetListener = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        observedDefaultPrevented.push(event.defaultPrevented);
      }
    };
    window.addEventListener('keydown', earlierChatWidgetListener);

    try {
      const props = makeProps({ status: 'recording' });
      render(<VoiceDictationButton {...props} />);

      window.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }),
      );

      expect(props.onCancel).toHaveBeenCalledTimes(1);
      expect(observedDefaultPrevented).toEqual([true]);
    } finally {
      window.removeEventListener('keydown', earlierChatWidgetListener);
    }
  });

  it('shows transcribing spinner, live announcement, and active cancel button', async () => {
    const user = userEvent.setup();
    const props = makeProps({ status: 'transcribing' });
    render(<VoiceDictationButton {...props} />);

    expect(screen.getByTestId('icon-loader')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Trascrizione in corso...' }),
    ).toBeDisabled();
    expect(screen.getByRole('status')).toHaveTextContent('Trascrizione in corso…');

    const cancelButton = screen.getByRole('button', {
      name: 'Annulla trascrizione',
    });
    expect(cancelButton).toBeEnabled();
    await user.click(cancelButton);
    expect(props.onCancel).toHaveBeenCalledTimes(1);
  });

  it('uses only semantic M3 Expressive tokens, focus-visible ring, outline-hidden, and 44px touch targets', () => {
    const { container, rerender } = render(
      <VoiceDictationButton {...makeProps({ status: 'idle' })} />,
    );

    const assertCleanClasses = (root: HTMLElement) => {
      const elements = root.querySelectorAll<HTMLElement>('[class]');
      elements.forEach((el) => {
        const cls = el.className;
        if (typeof cls !== 'string') return;
        expect(cls).not.toMatch(DEFAULT_TAILWIND_PALETTE_REGEX);
        expect(cls).not.toContain('outline-none');
      });
    };

    const idleBtn = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
    expect(idleBtn.className).toContain('w-11');
    expect(idleBtn.className).toContain('h-11');
    expect(idleBtn.className).toContain('touch-manipulation');
    expect(idleBtn.className).toContain('select-none');
    expect(idleBtn.className).toContain('focus-visible:outline-hidden');
    expect(idleBtn.className).toContain('focus-visible:ring-2');
    expect(idleBtn.className).toContain('focus-visible:ring-ring');
    assertCleanClasses(container);

    rerender(
      <VoiceDictationButton
        {...makeProps({ status: 'recording', elapsedSeconds: 3, remainingSeconds: 57 })}
      />,
    );
    const stopBtn = screen.getByRole('button', {
      name: 'Ferma registrazione e trascrivi',
    });
    expect(stopBtn.className).toContain('w-11');
    expect(stopBtn.className).toContain('h-11');
    expect(stopBtn.className).toContain('touch-manipulation');
    expect(stopBtn.className).toContain('select-none');
    expect(stopBtn.className).toContain('focus-visible:outline-hidden');
    expect(stopBtn.className).toContain('focus-visible:ring-2');
    expect(stopBtn.className).toContain('focus-visible:ring-ring');
    assertCleanClasses(container);

    rerender(<VoiceDictationButton {...makeProps({ status: 'transcribing' })} />);
    assertCleanClasses(container);
  });

  it('stops spinner animation when user prefers reduced motion', () => {
    mockReducedMotion = true;
    render(<VoiceDictationButton {...makeProps({ status: 'transcribing' })} />);
    const loader = screen.getByTestId('icon-loader');
    expect(loader.getAttribute('class') ?? '').not.toContain('animate-spin');
  });

  it.each([
    ['transcribing', 'idle'],
    ['recording', 'idle'],
    ['transcribing', 'error'],
  ] as const)(
    'unmounts the full-width voice bar immediately on %s -> %s without lingering in the flex row',
    (fromStatus, toStatus) => {
      mockHoldExitingChildren = true;
      const { rerender } = render(
        <VoiceDictationButton {...makeProps({ status: fromStatus })} />,
      );

      rerender(<VoiceDictationButton {...makeProps({ status: toStatus })} />);

      expect(screen.queryByText('Trascrizione in corso…')).not.toBeInTheDocument();
      expect(screen.queryByText('In ascolto…')).not.toBeInTheDocument();
      expect(
        screen.getByRole('button', { name: 'Avvia dettatura vocale' }),
      ).toBeInTheDocument();
    },
  );
});
