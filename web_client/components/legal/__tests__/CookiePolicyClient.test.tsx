import { render, screen, within } from '@testing-library/react';
import { BROWSER_AFFINITY_COOKIE } from '@/app/api/chat/affinity-cookie';
import { PASSKEY_DEVICE_COOKIE } from '@/lib/auth/passkey-device';
import { CookiePolicyClient } from '../CookiePolicyClient';

describe('CookiePolicyClient', () => {
    test('names every technical cookie the site sets, with provider, purpose and duration', () => {
        render(<CookiePolicyClient />);

        const table = screen.getByRole('table', { name: /Cookie tecnici/ });
        for (const name of [
            'syd_cookie_consent',
            'auth-token',
            PASSKEY_DEVICE_COOKIE,
            BROWSER_AFFINITY_COOKIE,
            'sidebar:state',
            'syd_admin_sidebar',
            '_GRECAPTCHA',
        ]) {
            const row = within(table).getByRole('rowheader', { name }).closest('tr')!;
            // Provider, purpose and duration are all filled in.
            const cells = within(row).getAllByRole('cell');
            expect(cells).toHaveLength(3);
            for (const cell of cells) expect(cell.textContent?.trim()).not.toBe('');
        }

        // The phone layout (one card per cookie) lists the same cookies, in the same order.
        const cards = screen.getAllByRole('listitem').filter((li) => li.querySelector('dl'));
        const rowNames = within(table).getAllByRole('rowheader').map((th) => th.textContent);
        expect(cards.map((li) => li.querySelector('p')?.textContent)).toEqual(rowNames);
    });
});
