import { act, renderHook } from '@testing-library/react';
import { useStreamStatus } from '../useStreamStatus';

const status = (message: string) => ({ type: 'status', message });
const WAITING = status('Ci sto ancora lavorando…');

type Props = { data: unknown[]; isLoading: boolean };

function renderStatus(initialProps: Props) {
    return renderHook(({ data, isLoading }: Props) => useStreamStatus(data, isLoading), { initialProps });
}

beforeEach(() => {
    jest.useFakeTimers();
});

afterEach(() => {
    jest.useRealTimers();
});

describe('useStreamStatus', () => {
    it('keeps the last status on screen until something else arrives', () => {
        const { result, rerender } = renderStatus({ data: [], isLoading: true });

        rerender({ data: [WAITING], isLoading: true });
        act(() => jest.advanceTimersByTime(10_000));
        expect(result.current.currentStatus).toBe('Ci sto ancora lavorando…');

        rerender({ data: [WAITING, { type: 'tool_result' }], isLoading: true });
        act(() => jest.advanceTimersByTime(1_000));
        expect(result.current.currentStatus).toBeNull();
    });

    it('keeps the status of a tool while the tool runs', () => {
        // The backend sends the call right after its status, often in the same update.
        const running = [status('Syd sta preparando le voci del tuo preventivo...'), { type: 'tool_call' }];
        const { result, rerender } = renderStatus({ data: [], isLoading: true });

        rerender({ data: running, isLoading: true });
        act(() => jest.advanceTimersByTime(30_000));
        expect(result.current.currentStatus).toBe('Syd sta preparando le voci del tuo preventivo...');

        rerender({ data: [...running, { type: 'tool_result' }], isLoading: true });
        act(() => jest.advanceTimersByTime(1_000));
        expect(result.current.currentStatus).toBeNull();
    });

    it('never blinks while a status stays', () => {
        const shown: Array<string | null> = [];
        const data = [WAITING];
        const { rerender } = renderHook(
            (props: Props) => {
                const { currentStatus } = useStreamStatus(props.data, props.isLoading);
                shown.push(currentStatus);
            },
            { initialProps: { data: [] as unknown[], isLoading: true } },
        );
        rerender({ data, isLoading: true });
        act(() => jest.advanceTimersByTime(5_000));

        expect(shown.slice(shown.indexOf(WAITING.message))).not.toContain(null);
    });

    it('does not repeat the last status of a turn at the start of the next one', () => {
        const data = [WAITING];
        const { result, rerender } = renderStatus({ data: [], isLoading: true });
        rerender({ data, isLoading: true });
        rerender({ data, isLoading: false });
        act(() => jest.advanceTimersByTime(1_000));

        rerender({ data, isLoading: true });
        expect(result.current.currentStatus).toBeNull();

        rerender({ data: [...data, status('Syd sta analizzando la tua richiesta...')], isLoading: true });
        expect(result.current.currentStatus).toBe('Syd sta analizzando la tua richiesta...');
    });

    it('clears the status on request', () => {
        const { result, rerender } = renderStatus({ data: [], isLoading: true });
        rerender({ data: [WAITING], isLoading: true });
        rerender({ data: [], isLoading: false });

        act(() => result.current.clearStatus());

        expect(result.current.currentStatus).toBeNull();
    });
});
