import type { Page } from '@playwright/test';
import { audit } from '../theme/checks';
import { test, expect, jsonRoute, userChatRoute } from './fixtures/authed-test';
import { SEEDED_MESSAGES, USER_CHAT_ID } from './fixtures/constants';
import { clearHouse, seedHouse, seedSession } from './fixtures/emulator';

/**
 * One chat = one quote, one chat open at a time: a new chat starts empty, the one left is a click
 * away with its messages, and its quote stays in "Preventivi" with its photos.
 *
 * Real: Firebase Auth + Firestore emulators and rules, the whole client flow. Faked, like every
 * backend call in this suite: /api/me/chat and /api/me/chats, with the backend's state (which chat
 * is open). The freeze itself is covered by pytest.
 */

const PHOTO = { id: 'photo-1', name: 'Doccia.png', type: 'image', url: 'https://firebasestorage.googleapis.com/v0/b/demo/o/doccia.png?alt=media', roomId: null } as const;
/** Smallest valid PNG (1x1, transparent). */
const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
);
const TITLE = 'Bagno';

interface Backend {
  /** The chat open now, as another device sees it. */
  active: string;
  calls: string[];
}

async function fakeChats(page: Page, newChatId: string): Promise<Backend> {
  const backend: Backend = { active: USER_CHAT_ID, calls: [] };
  await page.route('**/api/py/me/chat', userChatRoute(() => backend.active));
  await page.route('**/api/py/me/chats', async (route) => {
    if (route.request().method() === 'POST') {
      backend.calls.push(`new from ${(route.request().postDataJSON() as { from_chat_id: string }).from_chat_id}`);
      backend.active = newChatId;
      return jsonRoute({ chat_id: newChatId, created: true })(route);
    }
    const chat = (chat_id: string, title: string, quote: string | null) => ({
      chat_id, title, updated_at: '2026-12-20T10:00:00Z', active: backend.active === chat_id,
      quote_number: quote, quote_status: quote && 'draft',
    });
    return jsonRoute({
      chats: [chat(newChatId, 'Nuova chat', null), chat(USER_CHAT_ID, TITLE, 'PRV-2026-0007')],
    })(route);
  });
  await page.route(`**/api/py/me/chats/${USER_CHAT_ID}/open`, async (route) => {
    backend.calls.push(`open ${USER_CHAT_ID}`);
    backend.active = USER_CHAT_ID;
    return jsonRoute({ chat_id: USER_CHAT_ID, created: false })(route);
  });
  return backend;
}

async function chooseFromMenu(page: Page, item: string) {
  await page.getByRole('button', { name: 'Altre azioni chat' }).click();
  await page.getByRole('menuitem', { name: item }).click();
}

test('starts a new chat, then goes back to the first one with one click', async ({ page, uid }, testInfo) => {
  const newChatId = `e2e-new-chat-${Date.now()}`;
  await seedSession(newChatId, uid, []);
  const backend = await fakeChats(page, newChatId);

  await page.goto('/', { waitUntil: 'load' });
  await page.getByRole('button', { name: 'Apri chat' }).click();
  const messages = page.getByTestId('chat-messages');
  await expect(messages).toContainText(SEEDED_MESSAGES[0].content);

  await chooseFromMenu(page, 'Inizia nuova chat');
  await expect(messages).not.toContainText(SEEDED_MESSAGES[0].content);
  await expect(page.getByText('Nuova chat aperta.')).toBeVisible();
  await expect(page.getByLabel('Messaggio chat')).toBeEnabled();

  await chooseFromMenu(page, 'Le tue chat');
  const list = page.getByRole('dialog', { name: 'Le tue chat' });
  const earlier = list.getByRole('button', { name: new RegExp(TITLE) });
  await expect(earlier).toContainText('PRV-2026-0007');
  await audit(page, 'chat-list', testInfo);

  await earlier.click();
  await expect(list).toBeHidden();
  await expect(messages).toContainText(SEEDED_MESSAGES[2].content);
  expect(backend.calls).toEqual([`new from ${USER_CHAT_ID}`, `open ${USER_CHAT_ID}`]);
});

test('a message written in a chat left on another device is given back, and the chat opens again', async ({ page, uid }) => {
  const newChatId = `e2e-other-device-${Date.now()}`;
  await seedSession(newChatId, uid, []);
  const backend = await fakeChats(page, newChatId);
  const sentTo: string[] = [];
  await page.route('**/api/chat', (route) => {
    sentTo.push((route.request().postDataJSON() as { sessionId: string }).sessionId);
    return route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ error_code: 'CHAT_FROZEN', message: 'Questa chat è in pausa.' }),
    });
  });

  await page.goto('/', { waitUntil: 'load' });
  await page.getByRole('button', { name: 'Apri chat' }).click();
  await expect(page.getByTestId('chat-messages')).toContainText(SEEDED_MESSAGES[0].content);
  backend.active = newChatId;

  await page.getByLabel('Messaggio chat').fill('Aggiungi la doccia');
  await page.getByRole('button', { name: 'Invia messaggio' }).click();

  await page.getByRole('button', { name: 'Riapri questa chat' }).click();
  await expect(page.getByRole('button', { name: 'Riapri questa chat' })).toBeHidden();
  await expect(page.getByLabel('Messaggio chat')).toHaveValue('Aggiungi la doccia');
  await expect(page.getByTestId('chat-messages')).not.toContainText('Aggiungi la doccia');
  expect(sentTo).toEqual([USER_CHAT_ID]);
  expect(backend.calls).toEqual([`open ${USER_CHAT_ID}`]);
});

test('"Preventivi" shows the quote of a chat in pause with its photos and opens it', async ({ page, uid }) => {
  const newChatId = `e2e-active-${Date.now()}`;
  await seedSession(newChatId, uid, []);
  await seedHouse(uid, [], [PHOTO]);
  try {
    await page.route('https://firebasestorage.googleapis.com/**', (route) =>
      route.fulfill({ status: 200, contentType: 'image/png', body: TINY_PNG }));
    const backend = await fakeChats(page, newChatId);
    backend.active = newChatId;
    await page.route(`**/api/py/quote/${newChatId}`, jsonRoute(null));
    await page.route(`**/api/py/quote/${USER_CHAT_ID}`, jsonRoute(null));
    await page.route(`**/api/py/quote/user/${uid}`, jsonRoute([{
      project_id: USER_CHAT_ID, project_name: '', quote_number: 'PRV-2026-0007', status: 'draft', grand_total: 0,
      item_count: 2, updated_at: '2026-12-10T09:00:00Z', pdf_available: false, chat_frozen: true,
    }]));

    await page.goto('/dashboard/quotes', { waitUntil: 'load' });
    const card = page.getByTestId('quote-card');
    await expect(card).toContainText('PRV-2026-0007');

    // Read with the production rules: the files of a chat left are still the user's.
    await card.getByRole('button', { name: 'Vedi foto e render' }).click();
    await expect(card.getByRole('button', { name: 'Apri Doccia.png' })).toBeVisible();

    await card.getByRole('button', { name: 'Apri chat' }).click();
    await expect(page.getByTestId('chat-messages')).toContainText(SEEDED_MESSAGES[0].content);
    expect(backend.calls).toEqual([`open ${USER_CHAT_ID}`]);
  } finally {
    await clearHouse([], [PHOTO]);
  }
});
