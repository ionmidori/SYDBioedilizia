import {
    canCompressVideoInBrowser,
    compressVideo,
    maxRawVideoBytes,
    planVideoCompression,
    type VideoMeta,
} from '../compress-video';

const MB = 1024 * 1024;

const mockSource = {
    width: 3840,
    height: 2160,
    duration: 30 as number,
    frameRate: 60,
    canDecode: true,
    canEncode: true,
    audioCodec: 'aac' as string | null,
};
const mockConversion = {
    isValid: true,
    discardedTracks: [] as unknown[],
    execute: jest.fn<Promise<void>, []>(),
    cancel: jest.fn<Promise<void>, []>(),
    onProgress: undefined as ((progress: number) => void) | undefined,
};
let mockOutputBytes = 2 * MB;
const mockInit = jest.fn();
const mockDispose = jest.fn();

jest.mock('mediabunny', () => ({
    MP4: {},
    QTFF: {},
    WEBM: {},
    MATROSKA: {},
    BlobSource: class {},
    Quality: class {
        constructor(public options: { bitrate: number }) {}
    },
    Mp4OutputFormat: class {},
    BufferTarget: class {
        buffer: ArrayBuffer | null = null;
    },
    Output: class {
        target: { buffer: ArrayBuffer | null };
        constructor({ target }: { target: { buffer: ArrayBuffer | null } }) {
            this.target = target;
        }
    },
    Input: class {
        dispose = mockDispose;
        getDurationFromMetadata = async () => mockSource.duration || null;
        computeDuration = async () => mockSource.duration;
        getPrimaryVideoTrack = async () => ({
            canDecode: async () => mockSource.canDecode,
            getDisplayWidth: async () => mockSource.width,
            getDisplayHeight: async () => mockSource.height,
            computePacketStats: async () => ({ averagePacketRate: mockSource.frameRate }),
        });
        getPrimaryAudioTrack = async () =>
            mockSource.audioCodec === null ? null : { getCodec: async () => mockSource.audioCodec };
    },
    canEncodeVideo: async () => mockSource.canEncode,
    Conversion: { init: (...args: unknown[]) => mockInit(...args) },
}));

function videoFile(bytes: number, name = 'IMG_0042.MOV', type = 'video/quicktime'): File {
    const file = new File(['v'], name, { type });
    Object.defineProperty(file, 'size', { value: bytes });
    return file;
}

function stubWebCodecs() {
    Object.assign(globalThis, { VideoEncoder: class {}, VideoDecoder: class {} });
}

function removeWebCodecs() {
    Reflect.deleteProperty(globalThis, 'VideoEncoder');
    Reflect.deleteProperty(globalThis, 'VideoDecoder');
}

/** What `Conversion.init` was given for this run. */
const initOptions = () => mockInit.mock.calls[0]![0];

beforeEach(() => {
    jest.clearAllMocks();
    stubWebCodecs();
    delete process.env.NEXT_PUBLIC_VIDEO_COMPRESSION;
    Object.assign(mockSource, {
        width: 3840,
        height: 2160,
        duration: 30,
        frameRate: 60,
        canDecode: true,
        canEncode: true,
        audioCodec: 'aac',
    });
    mockOutputBytes = 2 * MB;
    mockConversion.isValid = true;
    mockConversion.discardedTracks = [];
    mockConversion.onProgress = undefined;
    mockConversion.execute.mockReset();
    mockConversion.cancel.mockReset().mockResolvedValue(undefined);
    mockInit.mockImplementation(async ({ output }) => {
        mockConversion.execute.mockImplementationOnce(async () => {
            mockConversion.onProgress?.(1);
            output.target.buffer = new ArrayBuffer(mockOutputBytes);
        });
        return mockConversion;
    });
});

afterEach(removeWebCodecs);

describe('canCompressVideoInBrowser', () => {
    it('is true with WebCodecs, and raw videos may then weigh 1 GB', () => {
        expect(canCompressVideoInBrowser()).toBe(true);
        expect(maxRawVideoBytes()).toBe(1024 * MB);
    });

    it('is false without WebCodecs: the raw cap stays the upload cap', () => {
        removeWebCodecs();
        expect(canCompressVideoInBrowser()).toBe(false);
        expect(maxRawVideoBytes()).toBe(100 * MB);
    });

    it("is false when the kill switch is 'off'", () => {
        process.env.NEXT_PUBLIC_VIDEO_COMPRESSION = 'off';
        expect(canCompressVideoInBrowser()).toBe(false);
        expect(maxRawVideoBytes()).toBe(100 * MB);
    });
});

describe('planVideoCompression', () => {
    const meta = (over: Partial<VideoMeta> = {}): VideoMeta => ({
        width: 3840,
        height: 2160,
        durationSeconds: 30,
        sizeBytes: 300 * MB,
        frameRate: 60,
        ...over,
    });

    it('scales 4K to a 720 px short side, in both orientations, at 30 fps', () => {
        expect(planVideoCompression(meta())).toMatchObject({
            width: 1280,
            height: 720,
            videoBitrate: 2_500_000,
            frameRate: 30,
            outputSeconds: 30,
        });
        expect(planVideoCompression(meta({ width: 2160, height: 3840 }))).toMatchObject({
            width: 720,
            height: 1280,
        });
    });

    it('never upscales, keeps sides even and lowers the bitrate under 720p', () => {
        const plan = planVideoCompression(meta({ width: 641, height: 481, frameRate: 24 }));
        expect(plan).toMatchObject({ width: 640, height: 480, videoBitrate: 2_000_000 });
        // 24 fps is kept: asking for 30 would duplicate frames.
        expect(plan?.frameRate).toBeUndefined();
    });

    it('skips a small 720p video, also when the chosen part is the whole of it', () => {
        const small = meta({ width: 1280, height: 720, sizeBytes: 5 * MB, durationSeconds: 12 });
        expect(planVideoCompression(small)).toBeNull();
        expect(planVideoCompression(small, { startSeconds: 0, endSeconds: 12 })).toBeNull();
    });

    it('converts a small video when a part is cut out of it', () => {
        const small = meta({ width: 1280, height: 720, sizeBytes: 5 * MB, durationSeconds: 12 });
        expect(planVideoCompression(small, { startSeconds: 2, endSeconds: 8 })).toMatchObject({
            trim: { startSeconds: 2, endSeconds: 8 },
            outputSeconds: 6,
        });
    });

    it('takes the first 60 seconds of a longer video with no chosen part', () => {
        expect(planVideoCompression(meta({ durationSeconds: 600 }))).toMatchObject({
            trim: { startSeconds: 0, endSeconds: 60 },
            outputSeconds: 60,
        });
    });

    it('with an unknown duration, converts only a chosen part', () => {
        expect(planVideoCompression(meta({ durationSeconds: null }))).toBeNull();
        expect(
            planVideoCompression(meta({ durationSeconds: null }), { startSeconds: 0, endSeconds: 20 }),
        ).toMatchObject({ trim: { startSeconds: 0, endSeconds: 20 }, outputSeconds: 20 });
    });
});

describe('compressVideo', () => {
    it('returns a smaller MP4 named after the original', async () => {
        const onProgress = jest.fn();
        const result = await compressVideo(videoFile(300 * MB), { onProgress });

        expect(result?.trimmed).toBe(false);
        expect(result?.file.name).toBe('IMG_0042.mp4');
        expect(result?.file.type).toBe('video/mp4');
        expect(result?.file.size).toBe(2 * MB);
        expect(onProgress).toHaveBeenCalledWith(1);
        expect(initOptions()).toMatchObject({
            tracks: 'primary',
            video: { width: 1280, height: 720, fit: 'contain', codec: 'avc', frameRate: 30 },
        });
        expect(initOptions().video.quality.options).toEqual({ bitrate: 2_500_000 });
        expect(initOptions().trim).toBeUndefined();
        expect(mockDispose).toHaveBeenCalled();
    });

    it('copies AAC audio as it is, and converts other audio to AAC', async () => {
        await compressVideo(videoFile(300 * MB), {});
        expect(initOptions().audio).toEqual({ codec: 'aac' });

        mockInit.mockClear();
        mockSource.audioCodec = 'opus';
        await compressVideo(videoFile(300 * MB), {});
        expect(initOptions().audio.quality.options).toEqual({ bitrate: 128_000 });
    });

    it('cuts the chosen part, and says so', async () => {
        const result = await compressVideo(videoFile(300 * MB), {
            clip: { startSeconds: 3, endSeconds: 10 },
        });
        expect(result?.trimmed).toBe(true);
        expect(initOptions().trim).toEqual({ start: 3, end: 10 });
    });

    it.each([
        ['the browser cannot decode it', () => (mockSource.canDecode = false)],
        ['the browser cannot encode H.264', () => (mockSource.canEncode = false)],
        ['the conversion is not valid', () => (mockConversion.isValid = false)],
        ['a track would be lost', () => (mockConversion.discardedTracks = [{ reason: 'undecodable_source_codec' }])],
        ['the output is not smaller', () => (mockOutputBytes = 400 * MB)],
        ['the file cannot be read', () => mockInit.mockRejectedValue(new Error('bad file'))],
    ])('falls back to the original when %s', async (_reason, arrange) => {
        arrange();
        await expect(compressVideo(videoFile(300 * MB), {})).resolves.toBeNull();
    });

    it('keeps a cut part even when it is not smaller than the original', async () => {
        mockOutputBytes = 6 * MB;
        const result = await compressVideo(videoFile(5 * MB), { clip: { startSeconds: 3, endSeconds: 10 } });
        expect(result?.trimmed).toBe(true);
    });

    it('falls back, and stops the conversion, when it takes too long', async () => {
        mockInit.mockImplementation(async () => {
            mockConversion.execute.mockImplementationOnce(() => new Promise<void>(() => {}));
            return mockConversion;
        });
        await expect(compressVideo(videoFile(300 * MB), { timeoutMs: 10 })).resolves.toBeNull();
        expect(mockConversion.cancel).toHaveBeenCalled();
    });

    describe('a slow conversion that keeps advancing', () => {
        /** Reports progress every 20 s and ends after `seconds`. */
        function slowConversion(seconds: number) {
            mockInit.mockImplementation(async ({ output }) => {
                mockConversion.execute.mockImplementationOnce(async () => {
                    for (let t = 20; t <= seconds; t += 20) {
                        await new Promise((resolve) => setTimeout(resolve, 20_000));
                        mockConversion.onProgress?.(t / seconds);
                    }
                    output.target.buffer = new ArrayBuffer(mockOutputBytes);
                });
                return mockConversion;
            });
        }

        beforeEach(() => jest.useFakeTimers());
        afterEach(() => jest.useRealTimers());

        it('is awaited when the original is too big to upload', async () => {
            slowConversion(600);
            const run = compressVideo(videoFile(300 * MB), {});
            await jest.advanceTimersByTimeAsync(600_000);
            await expect(run).resolves.not.toBeNull();
        });

        it('is given up after the time limit when the original can be uploaded', async () => {
            slowConversion(600);
            const run = compressVideo(videoFile(90 * MB), {});
            await jest.advanceTimersByTimeAsync(600_000);
            await expect(run).resolves.toBeNull();
        });

        it('is given up when it stops advancing', async () => {
            mockInit.mockImplementation(async () => {
                mockConversion.execute.mockImplementationOnce(() => new Promise<void>(() => {}));
                return mockConversion;
            });
            const run = compressVideo(videoFile(300 * MB), {});
            await jest.advanceTimersByTimeAsync(60_000);
            await expect(run).resolves.toBeNull();
        });
    });

    it('says when a failure may not repeat', async () => {
        const onTemporaryFailure = jest.fn();
        mockInit.mockRejectedValue(new Error('chunk load'));
        await expect(compressVideo(videoFile(300 * MB), { onTemporaryFailure })).resolves.toBeNull();
        expect(onTemporaryFailure).toHaveBeenCalledTimes(1);
    });

    it('says nothing of the sort about a video that cannot be converted', async () => {
        const onTemporaryFailure = jest.fn();
        mockConversion.discardedTracks = [{ reason: 'undecodable_source_codec' }];
        await expect(compressVideo(videoFile(300 * MB), { onTemporaryFailure })).resolves.toBeNull();
        expect(onTemporaryFailure).not.toHaveBeenCalled();
    });

    it('cancels the conversion when the upload is removed', async () => {
        const controller = new AbortController();
        mockInit.mockImplementation(async () => {
            mockConversion.execute.mockImplementationOnce(() => {
                controller.abort();
                return new Promise<void>(() => {});
            });
            return mockConversion;
        });
        await expect(compressVideo(videoFile(300 * MB), { signal: controller.signal })).resolves.toBeNull();
        expect(mockConversion.cancel).toHaveBeenCalled();
    });

    it('converts one video at a time', async () => {
        let finishFirst: () => void = () => {};
        mockInit.mockImplementationOnce(async ({ output }) => {
            mockConversion.execute.mockImplementationOnce(
                () =>
                    new Promise<void>((resolve) => {
                        finishFirst = () => {
                            output.target.buffer = new ArrayBuffer(MB);
                            resolve();
                        };
                    }),
            );
            return mockConversion;
        });

        const first = compressVideo(videoFile(300 * MB), {});
        const second = compressVideo(videoFile(300 * MB), {});
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(mockInit).toHaveBeenCalledTimes(1);

        finishFirst();
        await expect(first).resolves.not.toBeNull();
        await expect(second).resolves.not.toBeNull();
        expect(mockInit).toHaveBeenCalledTimes(2);
    });

    it('does nothing when compression is off', async () => {
        process.env.NEXT_PUBLIC_VIDEO_COMPRESSION = 'off';
        await expect(compressVideo(videoFile(300 * MB), {})).resolves.toBeNull();
        expect(mockInit).not.toHaveBeenCalled();
    });
});
