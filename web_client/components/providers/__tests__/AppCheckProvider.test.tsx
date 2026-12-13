import { render, screen } from '@testing-library/react';
import { AppCheckProvider } from '../AppCheckProvider';
import { markPageHydrated } from '@/lib/app-check-hydration';

jest.mock('@/lib/app-check-hydration', () => ({ markPageHydrated: jest.fn() }));

describe('AppCheckProvider', () => {
    it('lets reCAPTCHA start once the page is mounted', () => {
        render(<AppCheckProvider><p>contenuto</p></AppCheckProvider>);

        expect(screen.getByText('contenuto')).toBeInTheDocument();
        expect(markPageHydrated).toHaveBeenCalled();
    });
});
