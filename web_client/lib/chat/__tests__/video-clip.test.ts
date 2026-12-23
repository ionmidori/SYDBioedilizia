import { MAX_VIDEO_SECONDS, firstSelection, moveSelection, selectedRange } from '../video-clip';

describe('firstSelection', () => {
    it('takes the whole of a short video', () => {
        expect(firstSelection(12.4)).toEqual([0, 12.4]);
    });

    it('takes the first seconds of a long one', () => {
        expect(firstSelection(300)).toEqual([0, MAX_VIDEO_SECONDS]);
    });
});

describe('moveSelection', () => {
    it('keeps a selection within the limit as it is', () => {
        expect(moveSelection([0, 30], [5, 30])).toEqual([5, 30]);
    });

    it('moves the start along when the end goes too far', () => {
        expect(moveSelection([0, 60], [0, 90])).toEqual([30, 90]);
    });

    it('moves the end along when the start goes back too far', () => {
        expect(moveSelection([40, 100], [10, 100])).toEqual([10, 70]);
    });
});

describe('selectedRange', () => {
    it('gives the seconds of a selection', () => {
        expect(selectedRange([3, 8], 20)).toEqual({ startSeconds: 3, endSeconds: 8 });
    });

    it.each([0, NaN, Infinity])('gives nothing when the duration is not known (%s)', (duration) => {
        expect(selectedRange([0, 0], duration)).toBeUndefined();
    });

    it('gives nothing for an empty selection, which the backend refuses', () => {
        expect(selectedRange([5, 5], 20)).toBeUndefined();
    });
});
