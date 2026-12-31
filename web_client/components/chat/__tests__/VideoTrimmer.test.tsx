import { act, fireEvent, render, screen } from '@testing-library/react';
import { VideoTrimmer } from '../VideoTrimmer';

beforeAll(() => {
    global.URL.createObjectURL = jest.fn(() => 'blob:video');
    global.URL.revokeObjectURL = jest.fn();
    global.ResizeObserver ??= class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

const file = new File(['x'], 'bagno.mp4', { type: 'video/mp4' });

function open(duration: number | null) {
    const onConfirm = jest.fn();
    render(<VideoTrimmer file={file} isOpen onConfirm={onConfirm} onCancel={jest.fn()} />);
    act(() => {
        jest.runOnlyPendingTimers();
    });
    const video = document.querySelector('video') as HTMLVideoElement;
    if (duration === null) {
        fireEvent.error(video);
    } else {
        Object.defineProperty(video, 'duration', { value: duration, configurable: true });
        fireEvent.loadedMetadata(video);
    }
    return onConfirm;
}

const attach = () => fireEvent.click(screen.getByRole('button', { name: 'Allega video' }));

describe('VideoTrimmer', () => {
    it('selects at most 60 seconds of a long video', () => {
        const onConfirm = open(200);
        attach();
        expect(onConfirm).toHaveBeenCalledWith(file, { startSeconds: 0, endSeconds: 60 });
    });

    it('keeps the 60 seconds while a handle moves', () => {
        const onConfirm = open(200);
        const end = screen.getByRole('slider', { name: 'Fine della parte da guardare' });
        act(() => end.focus());
        fireEvent.keyDown(end, { key: 'End' });
        attach();
        expect(onConfirm).toHaveBeenCalledWith(file, { startSeconds: 140, endSeconds: 200 });
    });

    it('names both handles', () => {
        open(20);
        expect(screen.getByRole('slider', { name: 'Inizio della parte da guardare' })).toBeInTheDocument();
        expect(screen.getByRole('slider', { name: 'Fine della parte da guardare' })).toBeInTheDocument();
    });

    it('says what the chosen part is for, and that the whole video stays in the project', () => {
        open(20);
        expect(screen.getByText(/nella chat SYD guarda solo la parte scelta/i)).toBeInTheDocument();
        expect(screen.getByText(/per il preventivo può usare il video intero, che resta tra i file/i)).toBeInTheDocument();
    });

    describe('when the part is cut before the upload', () => {
        beforeEach(() => Object.assign(globalThis, { VideoEncoder: class {}, VideoDecoder: class {} }));
        afterEach(() => {
            Reflect.deleteProperty(globalThis, 'VideoEncoder');
            Reflect.deleteProperty(globalThis, 'VideoDecoder');
        });

        it('says that the chosen part is uploaded, and the whole video when it cannot be cut', () => {
            open(20);
            expect(screen.getByText(/caricheremo solo la parte scelta, al massimo 60 secondi/i)).toBeInTheDocument();
            expect(screen.getByText(/non riesce a tagliarla, caricheremo il video intero/i)).toBeInTheDocument();
        });

        it('promises only what SYD watches when the preview cannot be shown', () => {
            open(null);
            expect(screen.getByText(/SYD guarderà i primi 60 secondi/i)).toBeInTheDocument();
            expect(screen.getByText(/non riesce a tagliare il video, lo caricheremo intero/i)).toBeInTheDocument();
        });
    });

    it('cannot be confirmed until the video is read', () => {
        render(<VideoTrimmer file={file} isOpen onConfirm={jest.fn()} onCancel={jest.fn()} />);
        act(() => {
            jest.advanceTimersByTime(100);
        });
        expect(screen.getByRole('button', { name: 'Allega video' })).toBeDisabled();
    });

    it('stops waiting for a video the browser never reads', () => {
        const onConfirm = jest.fn();
        render(<VideoTrimmer file={file} isOpen onConfirm={onConfirm} onCancel={jest.fn()} />);
        act(() => {
            jest.advanceTimersByTime(10_000);
        });
        attach();
        expect(onConfirm).toHaveBeenCalledWith(file, undefined);
    });

    it('keeps the selection when the playback fails later', () => {
        const onConfirm = open(20);
        fireEvent.error(document.querySelector('video') as HTMLVideoElement);
        expect(screen.queryByText(/i primi 60 secondi/i)).not.toBeInTheDocument();
        attach();
        expect(onConfirm).toHaveBeenCalledWith(file, { startSeconds: 0, endSeconds: 20 });
    });

    it.each([null, Infinity])('attaches a video it cannot measure without a part, and says so (%s)', (duration) => {
        const onConfirm = open(duration);
        expect(screen.getByText(/SYD guarderà i primi 60 secondi/i)).toBeInTheDocument();
        attach();
        expect(onConfirm).toHaveBeenCalledWith(file, undefined);
    });
});
