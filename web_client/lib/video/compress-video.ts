/**
 * Client-side video compression before the upload: 720p H.264/AAC MP4, cut to
 * the chosen part, on the browser's own codecs (WebCodecs, through mediabunny).
 *
 * `null` always means "upload the original": nothing here fails an upload.
 */
import { MAX_VIDEO_SECONDS } from '@/lib/chat/video-clip';
import { logger } from '@/lib/logger';
import type { VideoRange } from '@/types/media';

const MB = 1024 * 1024;

/** Cap of the uploaded file. Golden Sync: MAX_VIDEO_SIZE in backend_python/src/core/media_policy.py. */
export const MAX_UPLOAD_VIDEO_BYTES = 100 * MB;
/** Cap of the picked file when it is compressed before the upload. */
const MAX_RAW_VIDEO_BYTES = 1024 * MB;

const MAX_SHORT_SIDE = 720;
const BITRATE_720P = 2_500_000;
const BITRATE_BELOW_720P = 2_000_000;
const AUDIO_BITRATE = 128_000;
const MAX_FRAME_RATE = 30;
/** Above this the source is really faster than 30 fps, not 30 with uneven timestamps. */
const FRAME_RATE_TOLERANCE = 31;
/** A video this light, already at 720p and not cut, is uploaded as it is. */
const SKIP_BYTES = 8 * MB;
/** A part that leaves out less than this is the whole video: durations differ a little between readers. */
const TRIM_TOLERANCE_SECONDS = 0.25;
const BASE_TIMEOUT_MS = 20_000;
const TIMEOUT_MS_PER_SECOND = 1_500;
/** With nothing to fall back on, only a conversion that stops advancing this long is given up. */
const STALL_TIMEOUT_MS = 30_000;

export function canCompressVideoInBrowser(): boolean {
    return (
        process.env.NEXT_PUBLIC_VIDEO_COMPRESSION !== 'off' &&
        typeof VideoEncoder !== 'undefined' &&
        typeof VideoDecoder !== 'undefined'
    );
}

/** How heavy a picked video may be. */
export function maxRawVideoBytes(): number {
    return canCompressVideoInBrowser() ? MAX_RAW_VIDEO_BYTES : MAX_UPLOAD_VIDEO_BYTES;
}

export interface VideoMeta {
    /** Displayed size (rotation applied). */
    width: number;
    height: number;
    durationSeconds: number | null;
    sizeBytes: number;
    frameRate: number | null;
}

export interface VideoCompressionPlan {
    width: number;
    height: number;
    videoBitrate: number;
    /** Set only to lower it. */
    frameRate?: number;
    /** Set only when something is left out. */
    trim?: VideoRange;
    /** Length of the output. */
    outputSeconds: number;
}

/** The part to cut out, or undefined when the whole video is kept. */
function resolveTrim(duration: number | null, clip?: VideoRange): VideoRange | undefined {
    if (duration === null) return clip;
    // No chosen part (the preview could not read the video): SYD watches the first seconds only.
    const startSeconds = Math.max(clip?.startSeconds ?? 0, 0);
    const endSeconds = Math.min(clip?.endSeconds ?? MAX_VIDEO_SECONDS, duration);
    const isWhole = startSeconds <= TRIM_TOLERANCE_SECONDS && endSeconds >= duration - TRIM_TOLERANCE_SECONDS;
    return isWhole ? undefined : { startSeconds, endSeconds };
}

const toEven = (value: number) => Math.max(2, Math.floor(value / 2) * 2);

/** What to do with a video, or null when it is best left as it is. */
export function planVideoCompression(meta: VideoMeta, clip?: VideoRange): VideoCompressionPlan | null {
    const duration = meta.durationSeconds;
    // With no duration and no chosen part there is no telling how long the conversion is.
    if (duration === null && !clip) return null;

    const trim = resolveTrim(duration, clip);
    const shortSide = Math.min(meta.width, meta.height);
    if (!trim && meta.sizeBytes <= SKIP_BYTES && shortSide <= MAX_SHORT_SIDE) return null;

    const scale = Math.min(1, MAX_SHORT_SIDE / shortSide);
    // The small addition absorbs the float error of 2160 * (720 / 2160).
    const width = toEven(meta.width * scale + 1e-6);
    const height = toEven(meta.height * scale + 1e-6);

    return {
        width,
        height,
        videoBitrate: Math.min(width, height) >= MAX_SHORT_SIDE ? BITRATE_720P : BITRATE_BELOW_720P,
        ...(meta.frameRate !== null && meta.frameRate > FRAME_RATE_TOLERANCE ? { frameRate: MAX_FRAME_RATE } : {}),
        ...(trim ? { trim } : {}),
        outputSeconds: trim ? trim.endSeconds - trim.startSeconds : (duration ?? MAX_VIDEO_SECONDS),
    };
}

export interface CompressVideoOptions {
    /** Part of the video the user chose. */
    clip?: VideoRange;
    signal?: AbortSignal;
    /** 0 to 1. */
    onProgress?: (progress: number) => void;
    /** The original is kept for a reason that may not repeat: a time limit, a failed load or run. */
    onTemporaryFailure?: () => void;
    /** Replaces the time limit, which otherwise grows with the seconds to convert. */
    timeoutMs?: number;
}

export interface CompressedVideo {
    file: File;
    /** The file holds only the chosen part: its offsets no longer apply. */
    trimmed: boolean;
}

/** One conversion at a time: a phone has few video decoders and little memory. */
let queue: Promise<unknown> = Promise.resolve();

export function compressVideo(file: File, options: CompressVideoOptions = {}): Promise<CompressedVideo | null> {
    const run = queue.then(() => convertWithLimit(file, options));
    queue = run.catch(() => undefined);
    return run;
}

async function convertWithLimit(file: File, options: CompressVideoOptions): Promise<CompressedVideo | null> {
    const { signal, timeoutMs } = options;
    if (!canCompressVideoInBrowser() || signal?.aborted) return null;

    const job: Job = { stopped: false };
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stop: (reason: string) => void = () => {};
    const stopped = new Promise<null>((resolve) => {
        stop = (reason) => {
            job.stopped = true;
            void job.cancel?.().catch(() => undefined);
            logger.debug(`[compressVideo] Original kept: ${reason}`);
            resolve(null);
        };
    });
    // Giving up only helps if the original can be uploaded instead. A slow device needs minutes for
    // a 4K video: over the upload cap, what ends the wait is a conversion that stops advancing.
    const hasFallback = file.size <= MAX_UPLOAD_VIDEO_BYTES;
    const arm = (ms: number) => {
        clearTimeout(timer);
        timer = setTimeout(() => {
            failed();
            stop('timeout');
        }, timeoutMs ?? ms);
    };
    const failed = () => {
        if (!signal?.aborted) options.onTemporaryFailure?.();
    };
    job.limit = (seconds) =>
        arm(hasFallback ? BASE_TIMEOUT_MS + TIMEOUT_MS_PER_SECOND * seconds : STALL_TIMEOUT_MS);
    job.advanced = () => {
        if (!hasFallback) arm(STALL_TIMEOUT_MS);
    };
    const onAbort = () => stop('cancelled');
    signal?.addEventListener('abort', onAbort, { once: true });
    job.limit(0);

    try {
        return await Promise.race([
            convert(file, options, job).catch((err: unknown) => {
                // Stopped on purpose: the cancellation it throws is not a failure of its own.
                if (!job.stopped) failed();
                logger.debug(`[compressVideo] Original kept: ${err instanceof Error ? err.name : 'error'}`);
                return null;
            }),
            stopped,
        ]);
    } finally {
        clearTimeout(timer);
        signal?.removeEventListener('abort', onAbort);
    }
}

interface Job {
    stopped: boolean;
    limit?: (seconds: number) => void;
    advanced?: () => void;
    cancel?: () => Promise<void>;
}

function keepOriginal(reason: string): null {
    logger.debug(`[compressVideo] Original kept: ${reason}`);
    return null;
}

async function convert(file: File, options: CompressVideoOptions, job: Job): Promise<CompressedVideo | null> {
    // Loaded with the first video, not with the page.
    const mb = await import('mediabunny');
    const input = new mb.Input({
        source: new mb.BlobSource(file),
        formats: [mb.MP4, mb.QTFF, mb.WEBM, mb.MATROSKA],
    });

    try {
        const videoTrack = await input.getPrimaryVideoTrack();
        if (!videoTrack || !(await videoTrack.canDecode())) return keepOriginal('video not decodable');

        const duration = (await input.getDurationFromMetadata()) ?? (await input.computeDuration());
        const stats = await videoTrack.computePacketStats(100);
        const plan = planVideoCompression(
            {
                width: await videoTrack.getDisplayWidth(),
                height: await videoTrack.getDisplayHeight(),
                durationSeconds: Number.isFinite(duration) && duration > 0 ? duration : null,
                sizeBytes: file.size,
                frameRate: stats.averagePacketRate,
            },
            options.clip,
        );
        if (!plan) return keepOriginal('nothing to gain');

        const { width, height } = plan;
        const quality = new mb.Quality({ bitrate: plan.videoBitrate });
        if (!(await mb.canEncodeVideo('avc', { width, height, quality }))) {
            return keepOriginal('H.264 not encodable');
        }

        // AAC is copied: asking for a bitrate would re-encode it, which not every browser can.
        const audioTrack = await input.getPrimaryAudioTrack();
        const audio =
            audioTrack && (await audioTrack.getCodec()) === 'aac'
                ? { codec: 'aac' as const }
                : { codec: 'aac' as const, quality: new mb.Quality({ bitrate: AUDIO_BITRATE }) };

        const target = new mb.BufferTarget();
        const conversion = await mb.Conversion.init({
            input,
            output: new mb.Output({ format: new mb.Mp4OutputFormat({ fastStart: 'in-memory' }), target }),
            // Primary tracks only: an iPhone also records a second, spatial audio track.
            tracks: 'primary',
            video: {
                width,
                height,
                fit: 'contain',
                codec: 'avc',
                quality,
                ...(plan.frameRate ? { frameRate: plan.frameRate } : {}),
            },
            audio,
            ...(plan.trim ? { trim: { start: plan.trim.startSeconds, end: plan.trim.endSeconds } } : {}),
            showWarnings: false,
        });
        // SYD needs the sound too: a lost track means the original.
        if (!conversion.isValid || conversion.discardedTracks.length > 0) return keepOriginal('track not convertible');
        if (job.stopped) return null;

        job.cancel = () => conversion.cancel();
        job.limit?.(plan.outputSeconds);
        conversion.onProgress = (progress) => {
            job.advanced?.();
            options.onProgress?.(progress);
        };
        await conversion.execute();

        const { buffer } = target;
        if (!buffer) return keepOriginal('empty output');
        if (!plan.trim && buffer.byteLength >= file.size) return keepOriginal('output not smaller');

        logger.debug(
            `[compressVideo] ${(file.size / MB).toFixed(1)} MB -> ${(buffer.byteLength / MB).toFixed(1)} MB`,
        );
        const name = `${file.name.replace(/\.[^.]*$/, '') || 'video'}.mp4`;
        return { file: new File([buffer], name, { type: 'video/mp4' }), trimmed: Boolean(plan.trim) };
    } finally {
        input.dispose();
    }
}
