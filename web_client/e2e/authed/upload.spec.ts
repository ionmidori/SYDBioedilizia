import { test, expect, jsonRoute } from './fixtures/authed-test';
import { chatStreamHandler } from './fixtures/ui-message-stream';

/**
 * Chat attachment upload.
 *
 * Asserts the limits the code actually enforces
 * (`lib/validation/file-upload-schema.ts` + `ChatInput`), NOT the ones quoted
 * in the roadmap — images cap at 10MB, and a single selection is capped at 3
 * files, not 5.
 *
 * Selection-limit errors surface through the inline `ComposerAlert`
 * (`data-testid="composer-file-error"`), without blocking `window.alert`.
 */

const IMAGE_ASSET = {
  id: 'asset-1',
  asset_type: 'image' as const, // load-bearing: ChatWidget filters on this to build mediaUrls
  url: 'https://firebasestorage.googleapis.com/v0/b/demo/o/e2e.jpg?alt=media',
  filename: 'e2e.jpg',
  mime_type: 'image/jpeg',
  size_bytes: 2048,
  file_path: 'uploads/e2e.jpg',
  width: 64,
  height: 64,
  created_at: '2026-02-14T09:00:00Z',
};

/** Smallest valid PNG (1x1, transparent). */
const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
);

const pngFile = (name: string) => ({ name, mimeType: 'image/png', buffer: TINY_PNG });

test.describe('chat file upload', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/', { waitUntil: 'load' });
    await page.getByRole('button', { name: 'Apri chat' }).click();
    await expect(page.getByTestId('chat-window')).toBeVisible();
    // The composer takes files only once the user's chat is known.
    await expect(page.getByLabel('Messaggio chat')).toBeEnabled();
  });

  test('uploads an image and attaches it to the next message', async ({ page }) => {
    await page.route('**/api/py/upload/image', jsonRoute(IMAGE_ASSET));
    await page.route('**/api/chat', chatStreamHandler('Ho ricevuto la foto.'));

    await page.getByTestId('chat-file-input').setInputFiles(pngFile('room.png'));

    const preview = page.getByTestId('file-preview');
    await expect(preview).toHaveCount(1);
    // Await the state, never a timeout.
    await expect(preview).toHaveAttribute('data-upload-status', 'success');

    const chatRequest = page.waitForRequest((r) => r.url().includes('/api/chat'));
    await page.getByLabel('Messaggio chat').fill('Ecco la stanza');
    await page.getByRole('button', { name: 'Invia messaggio' }).click();

    expect((await chatRequest).postDataJSON().mediaUrls).toEqual([IMAGE_ASSET.url]);

    // Previews are cleared once the turn is submitted.
    await expect(page.getByTestId('file-preview')).toHaveCount(0);
  });

  test('rejects an image above the 10MB cap', async ({ page }) => {
    await page.getByTestId('chat-file-input').setInputFiles({
      name: 'huge.png',
      mimeType: 'image/png',
      buffer: Buffer.alloc(11 * 1024 * 1024),
    });

    const preview = page.getByTestId('file-preview');
    await expect(preview).toHaveAttribute('data-upload-status', 'error');
    await expect(page.getByTestId('upload-errors')).toHaveText(
      'Il file supera la dimensione massima consentita.',
    );
    await expect(preview.getByRole('button', { name: 'Riprova il caricamento' })).toHaveCount(0);
  });

  test('rejects an unsupported file type', async ({ page }) => {
    await page.getByTestId('chat-file-input').setInputFiles({
      name: 'notes.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('hello'),
    });

    const preview = page.getByTestId('file-preview');
    await expect(preview).toHaveAttribute('data-upload-status', 'error');
    await expect(page.getByTestId('upload-errors')).toHaveText(
      'Formato file non supportato. Se ti serve aiuto, contatta SYD Bioedilizia.',
    );
    await expect(preview.getByRole('button', { name: 'Riprova il caricamento' })).toHaveCount(0);
  });

  test('caps a single selection at 3 files', async ({ page }) => {
    await page.route('**/api/py/upload/image', jsonRoute(IMAGE_ASSET));

    await page
      .getByTestId('chat-file-input')
      .setInputFiles([pngFile('a.png'), pngFile('b.png'), pngFile('c.png'), pngFile('d.png')]);

    await expect(page.getByTestId('composer-file-error')).toContainText('al massimo 3 file');

    // The first 3 are still accepted — the cap truncates, it does not abort.
    await expect(page.getByTestId('file-preview')).toHaveCount(3);
  });

  test('surfaces a failed upload instead of dropping it silently', async ({ page }) => {
    await page.route('**/api/py/upload/image', (route) =>
      route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' }),
    );

    await page.getByTestId('chat-file-input').setInputFiles(pngFile('room.png'));

    await expect(page.getByTestId('file-preview')).toHaveAttribute('data-upload-status', 'error');
  });

  test('tells the user when the daily quota is used up, with no pointless retry', async ({ page }) => {
    const message = 'Hai raggiunto il limite giornaliero di caricamenti foto. Riprova domani dopo le 09:10.';
    await page.route('**/api/py/upload/image', (route) =>
      route.fulfill({
        status: 429,
        contentType: 'application/json',
        headers: { 'Retry-After': '3600' },
        body: JSON.stringify({ error_code: 'QUOTA_EXCEEDED', message, detail: { period: 'daily' } }),
      }),
    );

    await page.getByTestId('chat-file-input').setInputFiles(pngFile('room.png'));

    const preview = page.getByTestId('file-preview');
    await expect(preview).toHaveAttribute('data-upload-status', 'error');
    // The full reason sits under the thumbnails (a 80px preview would clip it).
    await expect(page.getByTestId('upload-errors')).toHaveText(message);
    await expect(preview.getByRole('button', { name: 'Riprova il caricamento' })).toHaveCount(0);
  });

  test('keeps the retry button when the quota service is only briefly unavailable', async ({ page }) => {
    await page.route('**/api/py/upload/image', (route) =>
      route.fulfill({
        status: 503,
        contentType: 'application/json',
        headers: { 'Retry-After': '300' },
        body: JSON.stringify({
          error_code: 'QUOTA_UNAVAILABLE',
          message: 'Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.',
        }),
      }),
    );

    await page.getByTestId('chat-file-input').setInputFiles(pngFile('room.png'));

    const preview = page.getByTestId('file-preview');
    await expect(preview).toHaveAttribute('data-upload-status', 'error');
    await expect(preview.getByRole('button', { name: 'Riprova il caricamento' })).toBeVisible();
  });
});
