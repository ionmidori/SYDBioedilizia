import {
  transcriptionResponseSchema,
  type TranscriptionResponse,
} from '@/types/transcription';

describe('transcriptionResponseSchema (Golden Sync)', () => {
  it('accepts a valid transcription response', () => {
    const payload = {
      text: 'Vorrei rifare il bagno con gres porcellanato',
      duration_ms: 1450,
      language: 'it-IT',
    };

    const parsed: TranscriptionResponse = transcriptionResponseSchema.parse(payload);
    expect(parsed).toEqual(payload);
  });

  it('accepts empty text for silent audio and zero duration_ms', () => {
    const payload = {
      text: '',
      duration_ms: 0,
      language: 'it-IT',
    };

    expect(transcriptionResponseSchema.parse(payload)).toEqual(payload);
  });

  it('rejects extra unknown properties (.strict())', () => {
    const payload = {
      text: 'Ciao',
      duration_ms: 250,
      language: 'it-IT',
      extra_field: true,
    };

    expect(() => transcriptionResponseSchema.parse(payload)).toThrow();
  });

  it.each([
    { text: 'Ciao', duration_ms: -1, language: 'it-IT' },
    { text: 'Ciao', duration_ms: 12.5, language: 'it-IT' },
    { text: 'Ciao', duration_ms: '100', language: 'it-IT' },
    { text: 123, duration_ms: 100, language: 'it-IT' },
    { text: 'Ciao', duration_ms: 100 },
  ])('rejects invalid payload %p', (payload) => {
    expect(transcriptionResponseSchema.safeParse(payload).success).toBe(false);
  });
});
