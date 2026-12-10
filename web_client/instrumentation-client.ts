/**
 * Runs before the app becomes interactive (Next.js `instrumentation-client`).
 *
 * Zod 4 probes `Function("")` the first time it validates an object, to see
 * whether it may compile validators with `eval`. Our CSP has no
 * 'unsafe-eval', so the probe is blocked: Zod falls back to the plain
 * validator, but Chrome logs a CSP issue on every page and Lighthouse marks
 * it. `jitless` skips the probe; validation is unchanged.
 */
import { z } from 'zod';

z.config({ jitless: true });
