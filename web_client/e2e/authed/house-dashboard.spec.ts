import { readFileSync } from 'node:fs';
import type { Page, Route } from '@playwright/test';
import { audit } from '../theme/checks';
import { consentCookie } from '../theme/pages';
import { test, expect, jsonRoute } from './fixtures/authed-test';
import { SEEDED_MESSAGES, UID_FILE, USER_CHAT_ID } from './fixtures/constants';
import { clearHouse, seedHouse, type SeedFile, type SeedRoom } from './fixtures/emulator';

/**
 * Client area dashboard E2E contract (Desktop Modello B + Mobile 3):
 * - Single-page Overview (`/dashboard`) with KPI strip, PrecisionGauge, rooms list, media & quote cards
 * - URL-synced `/dashboard/gallery` with Radix dropdown filters & MediaDistributionBar
 * - Unified `/dashboard/quotes` with active house quote, simultaneous revisions & Radix dropdown
 * - Floating SYD chat & `?scheda=` RoomSheet preserved across all routes
 */

const ROOMS: readonly SeedRoom[] = [
  { id: 'bagno', label: 'Bagno', type: 'bagno' },
  { id: 'cucina', label: 'Cucina', type: 'cucina' },
];

const STORAGE = 'https://firebasestorage.googleapis.com/v0/b/demo/o';
const FILES: readonly SeedFile[] = [
  { id: 'file-bagno', name: 'bagno.png', type: 'image', url: `${STORAGE}/bagno.png?alt=media`, roomId: 'bagno' },
  { id: 'file-cucina', name: 'cucina.png', type: 'image', url: `${STORAGE}/cucina.png?alt=media`, roomId: 'cucina' },
  { id: 'file-pianta', name: 'pianta.pdf', type: 'document', url: `${STORAGE}/pianta.pdf?alt=media`, roomId: null },
];

/** Smallest valid PNG (1x1, transparent). */
const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
);

const item = (description: string, room_id: string) => ({
  sku: 'X', description, unit: 'mq', qty: 6, unit_price: 0, total: 0, room_id,
});

function draftQuote(uid: string, status = 'draft') {
  return {
    project_id: USER_CHAT_ID,
    user_id: uid,
    quote_number: 'PRV-2026-0007',
    status,
    items: [item('Rimozione piastrelle', 'bagno'), item('Tinteggiatura', 'cucina')],
    rooms: [
      { room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 0 },
      { room_id: 'cucina', room_label: 'Cucina', room_type: 'cucina', room_subtotal: 0 },
    ],
  };
}

/**
 * The backend of the house. The quote is a draft until "Invia richiesta"; then
 * the backend answers it is with the team, and so does the quote read again.
 */
async function stubHouseBackend(page: Page, uid: string) {
  let status = 'draft';
  const submits: string[] = [];
  await page.route('**/api/py/quote/user/**', jsonRoute([]));
  await page.route(`**/api/py/projects/${USER_CHAT_ID}`, jsonRoute({
    session_id: USER_CHAT_ID,
    title: 'Nuovo Progetto',
    user_id: uid,
    status: 'draft',
    message_count: SEEDED_MESSAGES.length,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:01:00Z',
    construction_details: null,
  }));
  await page.route(`**/api/py/quote/${USER_CHAT_ID}`, (route: Route) => jsonRoute(draftQuote(uid, status))(route));
  await page.route(`**/api/py/quote/${USER_CHAT_ID}/submit`, (route: Route) => {
    submits.push(route.request().headers()['idempotency-key'] ?? '');
    status = 'pending_review';
    return jsonRoute({ project_id: USER_CHAT_ID, status, quote_number: 'PRV-2026-0007', duplicate: false })(route);
  });
  await page.route(`${STORAGE}/**`, (route) => route.fulfill({ status: 200, contentType: 'image/png', body: TINY_PNG }));
  return { submits };
}

test.describe('the house', () => {
  test.beforeAll(async () => {
    await seedHouse(readFileSync(UID_FILE, 'utf8').trim(), ROOMS, FILES);
  });

  test.afterAll(async () => {
    await clearHouse(ROOMS, FILES);
  });

  test('on a desktop: Modello B Overview, RoomQuickPeekDrawer, Gallery Radix filters, and floating chat', async ({ page, uid }) => {
    await stubHouseBackend(page, uid);
    await page.route(`**/api/py/projects/${USER_CHAT_ID}/rooms/bagno/sheet`, jsonRoute({
      room: {
        room_id: 'bagno', label: 'Bagno', room_type: 'bagno', summary: 'Bagno da rifare',
        brief: { floor_mq: 6, criticalities: [], decisions: ['Doccia walk-in'], open_questions: [] },
        archived: false,
      },
      section: null,
      works: [{ description: 'Rimozione piastrelle', qty: 6, unit: 'mq' }],
      editable: true,
      precision: 60,
    }));
    await page.goto('/dashboard', { waitUntil: 'load' });

    const toggle = page.getByRole('button', { name: 'Apri chat' });
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('data-welcome-badge', 'off');
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(toggle).toHaveAttribute('aria-controls', 'syd-chat-window');
    await expect(page.getByTestId('chat-window')).toHaveCount(0);

    // Desktop Modello B breadcrumb & single-page Overview (no legacy tablist)
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Panoramica');
    await expect(page.getByRole('tablist')).toHaveCount(0);

    // Clicking a detected room opens RoomQuickPeekDrawer with zero €
    await page.getByRole('button', { name: /Bagno/ }).first().click();
    const peekDialog = page.getByRole('dialog');
    await expect(peekDialog).toBeVisible();
    await expect(peekDialog).not.toContainText('€');
    await page.keyboard.press('Escape');

    // Navigate to /dashboard/gallery and filter via Radix Stanza dropdown
    await page.getByRole('navigation', { name: 'Sezioni principali' }).getByRole('link', { name: /Media e Render/i }).click();
    await expect(page).toHaveURL(/\/dashboard\/gallery$/);
    const main = page.getByRole('main');
    await expect(main.getByRole('button', { name: /^Apri / })).toHaveCount(3);

    const stanzaDropdown = main.locator('button[aria-haspopup="menu"]', { hasText: /Stanza/i });
    await stanzaDropdown.click();
    await page.getByRole('menuitemradio', { name: /Bagno/i }).click();
    await expect(page).toHaveURL(/room=bagno/);
    await expect(main.getByRole('button', { name: /^Apri / })).toHaveCount(1);
    await expect(main.getByRole('button', { name: 'Apri bagno.png' })).toBeVisible();

    await stanzaDropdown.click();
    await page.getByRole('menuitemradio', { name: /Senza stanza/i }).click();
    await expect(main.getByRole('button', { name: 'Apri pianta.pdf' })).toBeVisible();

    // Floating chat opens/closes with Escape, Chiedi a SYD, and Riduci la chat
    await toggle.click();
    const chatDialog = page.getByTestId('chat-window');
    await expect(chatDialog).toHaveCount(1);
    await expect(chatDialog).toBeVisible();
    await expect(chatDialog).toHaveAttribute('role', 'dialog');
    await expect(chatDialog).toHaveAttribute('id', 'syd-chat-window');
    await expect(chatDialog).toContainText(SEEDED_MESSAGES[1].content);
    await expect(page.getByRole('button', { name: 'Chiudi chat' })).toHaveAttribute('aria-expanded', 'true');

    await page.keyboard.press('Escape');
    await expect(chatDialog).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Apri chat' })).toBeFocused();

    await page.getByRole('button', { name: 'Chiedi a SYD' }).click();
    await expect(chatDialog).toBeVisible();
    await page.getByRole('button', { name: 'Riduci la chat' }).click();
    await expect(chatDialog).toHaveCount(0);
  });

  test('on a desktop: the room sheet opens beside the chat, which stays usable (card-recap PR C)', async ({ page, context, baseURL, uid }, testInfo) => {
    await context.addCookies([consentCookie(baseURL!)]);
    await stubHouseBackend(page, uid);
    await page.route(`**/api/py/projects/${USER_CHAT_ID}/confirmations`, jsonRoute({ sections: [], editable: true, precision: 60 }));
    await page.route(`**/api/py/projects/${USER_CHAT_ID}/rooms/bagno/sheet`, jsonRoute({
      room: {
        room_id: 'bagno', label: 'Bagno', room_type: 'bagno', summary: 'Bagno da rifare',
        brief: { floor_mq: 6, criticalities: [], decisions: ['Doccia al posto della vasca'], open_questions: [] },
        archived: false,
      },
      section: {
        section_key: 'bagno', label: 'Bagno', pending: true, element_choices: [],
        measures: [{ name: 'mq_pareti', label: 'superficie pareti', value: null, source: null, proposed: null, candidates: [] }],
      },
      works: [{ description: 'Rimozione piastrelle', qty: 6, unit: 'mq' }],
      editable: true,
      precision: 60,
    }));
    await page.goto('/dashboard', { waitUntil: 'load' });
    await page.getByRole('button', { name: 'Apri chat' }).click();
    const chat = page.getByTestId('chat-window');
    await chat.getByTestId('rooms-launcher').click();
    await chat.getByRole('button', { name: /^Bagno/ }).click();

    await chat.getByRole('button', { name: 'Scheda Bagno' }).click();

    const sheet = page.getByRole('dialog', { name: 'Scheda Bagno' });
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/[?&]scheda=bagno/);
    await expect(sheet.getByText('Da completare')).toBeVisible();
    await expect(sheet.getByText('Rimozione piastrelle')).toBeHidden();
    await sheet.getByRole('heading', { name: 'Lavori' }).click();
    await expect(sheet.getByText('Rimozione piastrelle')).toBeVisible();
    // Words only: the quantity of a work is the team's.
    await expect(sheet.getByTestId('room-sheet-works').getByText('6 m²', { exact: true })).toHaveCount(0);
    await expect(sheet).not.toContainText('€');
    await chat.getByRole('textbox', { name: 'Messaggio chat' }).fill('ciao');
    await expect(chat.getByRole('textbox', { name: 'Messaggio chat' })).toHaveValue('ciao');
    await audit(page, 'room-sheet-desktop', testInfo);

    await sheet.getByRole('button', { name: 'Chiudi Scheda Bagno' }).click();
    await expect(sheet).toHaveCount(0);
    await expect(page).not.toHaveURL(/scheda=/);
    await expect(chat).toBeVisible();
  });

  test('on a desktop: legacy ?view= URLs resolve cleanly', async ({ page, uid }) => {
    await stubHouseBackend(page, uid);

    await page.goto('/dashboard?view=chat', { waitUntil: 'load' });
    const chatDialog = page.getByTestId('chat-window');
    await expect(chatDialog).toHaveCount(1);
    await expect(chatDialog).toBeVisible();
    await expect(chatDialog).toContainText(SEEDED_MESSAGES[1].content);
    await page.keyboard.press('Escape');
    await expect(chatDialog).toHaveCount(0);

    await page.goto('/dashboard?view=media', { waitUntil: 'load' });
    await expect(page).toHaveURL(/\/dashboard\/gallery$/);

    await page.goto('/dashboard?view=quote', { waitUntil: 'load' });
    await expect(page).toHaveURL(/\/dashboard\/quotes$/);

    await page.goto('/dashboard?view=house', { waitUntil: 'load' });
    await expect(page.getByRole('dialog')).toContainText('Dettagli della Casa');
  });

  test('on a desktop: the draft goes to the team from /dashboard/quotes', async ({ page, uid }) => {
    const { submits } = await stubHouseBackend(page, uid);
    await page.goto('/dashboard/quotes', { waitUntil: 'load' });

    const quotePage = page.getByTestId('quotes-page');
    await expect(quotePage.getByRole('region', { name: 'Bagno' })).toContainText('Rimozione piastrelle');
    await expect(quotePage.getByRole('region', { name: 'Cucina' })).toContainText('Tinteggiatura');
    await expect(quotePage).not.toContainText('€');

    await quotePage.getByTestId('submit-quote-button').click();
    const dialog = page.getByRole('dialog', { name: 'Invia richiesta' });
    await dialog.getByRole('button', { name: 'Invia richiesta' }).click();

    await expect(dialog.getByRole('status')).toContainText('Richiesta inviata');
    expect(submits).toHaveLength(1);
    expect(submits[0]).not.toBe('');
    await page.keyboard.press('Escape');
    await expect(quotePage.getByTestId('quote-with-team')).toHaveText('Inviato a SYD Bioedilizia, in lavorazione');
    await expect(quotePage.getByTestId('submit-quote-button')).toHaveCount(0);
  });

  test('on a desktop: the next revision of a quote received goes to the team, the quote received stays', async ({ page, uid }) => {
    const { submits } = await stubHouseBackend(page, uid);
    let revisionState = 'draft';
    const received = { ...draftQuote(uid, 'sent'), version: 3, sent_at: '2026-10-12T09:00:00Z' };
    await page.route(`**/api/py/quote/${USER_CHAT_ID}`, jsonRoute(received));
    await page.route('**/api/py/quote/user/**', jsonRoute([{
      project_id: USER_CHAT_ID, project_name: '', quote_number: 'PRV-2026-0007', status: 'sent',
      grand_total: 2440, item_count: 2, updated_at: '2026-10-12T09:00:00Z', pdf_available: true,
    }]));
    await page.route(`**/api/py/quote/${USER_CHAT_ID}/history`, (route: Route) => jsonRoute({
      in_progress: revisionState === 'draft'
        ? {
          state: revisionState,
          items: [item('Porta nuova', 'bagno')],
          rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 0 }],
        }
        : { state: revisionState, items: [], rooms: [] },
      sent: [
        { revision: 3, sent_at: '2026-10-12T09:00:00Z', grand_total: 2440, pdf_available: true },
        { revision: 2, sent_at: '2026-10-05T09:00:00Z', grand_total: 1464, pdf_available: true },
      ],
    })(route));
    await page.route(`**/api/py/quote/${USER_CHAT_ID}/submit`, (route: Route) => {
      submits.push(route.request().headers()['idempotency-key'] ?? '');
      revisionState = 'with_team';
      return jsonRoute({ project_id: USER_CHAT_ID, status: 'pending_review', quote_number: 'PRV-2026-0007', duplicate: false })(route);
    });
    await page.goto('/dashboard/quotes', { waitUntil: 'load' });

    const quotePage = page.getByTestId('quotes-page');
    const revision = quotePage.getByRole('region', { name: 'Nuova versione' });
    await expect(revision).toContainText('Porta nuova');
    await expect(revision).not.toContainText('€');
    await expect(quotePage.getByTestId('quote-card')).toHaveAttribute('data-quote-status', 'sent');

    // Older revisions Radix dropdown lists Rev. 2
    await quotePage.getByRole('button', { name: /Versioni precedenti \(1\)/i }).click();
    await expect(page.getByRole('menuitem', { name: /Versione 2/i })).toBeVisible();
    await page.keyboard.press('Escape');

    await revision.getByTestId('submit-quote-button').click();
    const dialog = page.getByRole('dialog', { name: 'Invia richiesta' });
    await dialog.getByRole('button', { name: 'Invia richiesta' }).click();
    await expect(dialog.getByRole('status')).toContainText('Richiesta inviata');
    await page.keyboard.press('Escape');

    expect(submits).toHaveLength(1);
    await expect(revision).toContainText('Inviata a SYD Bioedilizia, in lavorazione');
    await expect(revision).not.toContainText('Porta nuova');
    await expect(quotePage.getByTestId('submit-quote-button')).toHaveCount(0);
    await expect(quotePage.getByTestId('quote-card')).toHaveAttribute('data-quote-status', 'sent');
  });

  test('on a phone (Mobile 3): Top Segmented Control, Menu drawer, zero overflow, and floating chat across client routes', async ({ page, context, baseURL, uid }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await context.addCookies([consentCookie(baseURL!)]);
    await page.addInitScript(() => localStorage.setItem('syd_house_tour_completed', 'true'));
    await stubHouseBackend(page, uid);
    await page.route('**/api/py/passkey/check', jsonRoute({ has_passkeys: false }));
    await page.goto('/dashboard', { waitUntil: 'load' });

    const toggle = page.getByRole('button', { name: 'Apri chat' });
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('data-welcome-badge', 'off');
    await expect(page.getByTestId('chat-window')).toHaveCount(0);

    // Top Segmented Control switches cleanly across Panoramica / Media / Preventivi
    const segmentedNav = page.getByRole('navigation', { name: 'Sezioni area clienti' });
    await expect(segmentedNav.getByRole('link', { name: /Panoramica/i })).toHaveAttribute('aria-current', 'page');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await audit(page, 'dashboard-mobile-overview', testInfo);

    await segmentedNav.getByRole('link', { name: /Preventivi/i }).click();
    await expect(page).toHaveURL(/\/dashboard\/quotes$/);
    await expect(page.getByTestId('quotes-page')).toContainText('Rimozione piastrelle');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    await segmentedNav.getByRole('link', { name: /Media/i }).click();
    await expect(page).toHaveURL(/\/dashboard\/gallery$/);
    await expect(page.getByRole('main').getByRole('button', { name: /^Apri / })).toHaveCount(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    // Open Dettagli immobile drawer via Radix Menu dropdown
    await page.getByRole('button', { name: /Menu/i }).click();
    await page.getByRole('menuitem', { name: /Dettagli immobile/i }).click();
    const houseDrawer = page.getByRole('dialog');
    await expect(houseDrawer).toBeVisible();
    await expect(houseDrawer.getByRole('heading', { name: /Dettagli della Casa/ })).toBeVisible();
    const saveHouseBtn = houseDrawer.getByRole('button', { name: 'Salva Configurazione' });
    await expect(saveHouseBtn).toBeVisible();
    await saveHouseBtn.click();
    await expect(houseDrawer.getByText('Inserisci la metratura')).toBeVisible();
    await page.keyboard.press('Escape');

    // Open floating chat without losing route
    await toggle.click();
    const chat = page.getByTestId('chat-window');
    await expect(chat).toBeVisible();
    await expect(chat).toContainText(SEEDED_MESSAGES[1].content);
    await page.getByRole('button', { name: 'Riduci la chat' }).click();
    await expect(chat).toHaveCount(0);

    // 320px narrow viewport overflow check
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto('/dashboard', { waitUntil: 'load' });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    // Verify floating chat, zero overflow, and bottom CTA clickability on /dashboard/profile
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/dashboard/profile', { waitUntil: 'load' });
    const saveProfileBtn = page.getByRole('button', { name: 'Salva Modifiche' });
    await expect(saveProfileBtn).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const saveProfileBox = await saveProfileBtn.boundingBox();
    const toggleProfileBox = await toggle.boundingBox();
    expect(saveProfileBox).not.toBeNull();
    expect(toggleProfileBox).not.toBeNull();
    expect(saveProfileBox!.y + saveProfileBox!.height).toBeLessThanOrEqual(toggleProfileBox!.y);

    const nameInput = page.getByLabel('Nome Visualizzato');
    await nameInput.fill('Mario Rossi');
    await saveProfileBtn.click();
    const saveSection = page.getByTestId('profile-save-section');
    await expect(saveSection.getByRole('status')).toContainText('Profilo aggiornato con successo!');

    await page.reload({ waitUntil: 'load' });
    await expect(page.getByLabel('Nome Visualizzato')).toHaveValue('Mario Rossi');
  });
});
