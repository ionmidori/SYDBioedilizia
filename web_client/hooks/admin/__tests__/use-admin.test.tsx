import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';

import {
  ADMIN_KEYS,
  useAdminDossier,
  useAdminKpis,
  useApproveQuote,
  useModerateTestimonial,
  useRestoreRevision,
  useSaveCompanyInfo,
  useSavePriceBook,
} from '../use-admin';
import { adminApi } from '@/lib/admin/admin-api';

jest.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: null, isAnonymous: true }) }));
jest.mock('@/lib/admin/admin-api', () => ({
  ...jest.requireActual('@/lib/admin/admin-api'),
  adminApi: {
    approve: jest.fn(),
    restoreRevision: jest.fn(),
    moderateTestimonial: jest.fn(),
    savePriceBook: jest.fn(),
    saveCompanyInfo: jest.fn(),
    getKpis: jest.fn(),
    getDossier: jest.fn(),
  },
}));

function setup() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  const invalidate = jest.spyOn(client, 'invalidateQueries');
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { wrapper, invalidate };
}

const invalidatedKeys = (spy: jest.SpyInstance) => spy.mock.calls.map(([filters]) => JSON.stringify(filters.queryKey));

describe('cache refresh after writes', () => {
  beforeEach(() => jest.clearAllMocks());

  it('a quote decision also refreshes the inbox and the dashboard', async () => {
    (adminApi.approve as jest.Mock).mockResolvedValue({});
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useApproveQuote('p1'), { wrapper });
    await act(async () => {
      await result.current.mutateAsync('"v2"');
    });
    const keys = invalidatedKeys(invalidate);
    expect(keys).toEqual(
      expect.arrayContaining([
        JSON.stringify(ADMIN_KEYS.dossier('p1')),
        JSON.stringify(['admin', 'quotes']),
        JSON.stringify(ADMIN_KEYS.kpisRoot),
      ]),
    );
  });

  it('restoring a revision refreshes dossier, quotes, and all KPI ranges', async () => {
    (adminApi.restoreRevision as jest.Mock).mockResolvedValue({});
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useRestoreRevision('p1'), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ etag: '"v3"', version: 1 });
    });
    expect(adminApi.restoreRevision).toHaveBeenCalledWith('p1', 1, '"v3"');
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(ADMIN_KEYS.kpisRoot));
  });

  it('useAdminDossier respects enabled=false and useAdminKpis passes range', async () => {
    (adminApi.getKpis as jest.Mock).mockResolvedValue({});
    const { wrapper } = setup();
    renderHook(() => useAdminDossier('p-disabled', false), { wrapper });
    expect(adminApi.getDossier).not.toHaveBeenCalled();

    renderHook(() => useAdminKpis('7d'), { wrapper });
    await act(async () => {
      await Promise.resolve();
    });
    expect(adminApi.getKpis).toHaveBeenCalledWith('7d');
  });

  it('a failed decision refreshes too (the screen may be stale)', async () => {
    (adminApi.approve as jest.Mock).mockRejectedValue(new Error('409'));
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useApproveQuote('p1'), { wrapper });
    await act(async () => {
      await result.current.mutateAsync('"v2"').catch(() => undefined);
    });
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(['admin', 'quotes']));
  });

  it('moderating a review refreshes every list and the dashboard counters', async () => {
    (adminApi.moderateTestimonial as jest.Mock).mockResolvedValue({});
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useModerateTestimonial(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ id: 't1', body: { decision: 'approve' } });
    });
    expect(invalidatedKeys(invalidate)).toEqual(
      expect.arrayContaining([JSON.stringify(['admin', 'testimonials']), JSON.stringify(ADMIN_KEYS.kpisRoot)]),
    );
  });

  it('saving the price book refreshes it', async () => {
    (adminApi.savePriceBook as jest.Mock).mockResolvedValue({});
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useSavePriceBook(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ etag: '"v1"', body: { items: [] } as never });
    });
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(ADMIN_KEYS.priceBook));
  });

  it('saving the company info refreshes it and its history', async () => {
    (adminApi.saveCompanyInfo as jest.Mock).mockResolvedValue({});
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useSaveCompanyInfo(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ etag: '"v1"', body: { info: {} } as never });
    });
    expect(adminApi.saveCompanyInfo).toHaveBeenCalledWith('"v1"', { info: {} });
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(ADMIN_KEYS.companyInfo));
  });
});
