// Golden Sync with backend_python/src/schemas/transcription.py
import { z } from 'zod';

/**
 * Response payload returned by `POST /api/py/transcribe`.
 */
export const transcriptionResponseSchema = z
  .object({
    text: z.string(),
    duration_ms: z.number().int().nonnegative(),
    language: z.string(),
  })
  .strict();

export type TranscriptionResponse = z.infer<typeof transcriptionResponseSchema>;
