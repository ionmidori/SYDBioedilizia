import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import { RevisionTimeline } from '../RevisionTimeline';
import { useAdminRevision } from '@/hooks/admin/use-admin';
import type { RevisionSummary } from '@/types/admin-quote';

jest.mock('@/hooks/admin/use-admin');
const mockRevision = useAdminRevision as jest.MockedFunction<typeof useAdminRevision>;

const REVISIONS: RevisionSummary[] = [
  { version: 1, actor_kind: 'ai', created_at: '2026-11-27T10:00:00Z', change_count: 6 },
  { version: 2, actor_kind: 'ai', created_at: '2026-11-27T11:00:00Z', change_count: 6 },
  { version: 3, actor_kind: 'ai', created_at: '2026-11-29T19:15:00Z', change_count: 16 },
] as RevisionSummary[];

function renderTimeline(props: Partial<React.ComponentProps<typeof RevisionTimeline>> = {}) {
  const onRestore = jest.fn();
  render(
    <RevisionTimeline
      projectId="p1"
      revisions={REVISIONS}
      currentVersion={3}
      canRestore
      restoringVersion={null}
      onRestore={onRestore}
      {...props}
    />,
  );
  return onRestore;
}

function open(version: number) {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(String.raw`^Rev\. ${version}\b`) }));
  return screen.getByTestId('revision-detail');
}

describe('RevisionTimeline — restore', () => {
  beforeEach(() => {
    mockRevision.mockReturnValue({ isPending: false, isError: false, data: { diff: [] } } as unknown as ReturnType<
      typeof useAdminRevision
    >);
  });

  it('restore button only on older revisions', () => {
    renderTimeline();
    expect(within(open(3)).queryByRole('button', { name: 'Ripristina questa revisione' })).not.toBeInTheDocument();
    expect(within(open(2)).getByRole('button', { name: 'Ripristina questa revisione' })).toBeInTheDocument();
  });

  it('restore asks confirmation then calls onRestore with the version', () => {
    const onRestore = renderTimeline();
    const detail = open(2);
    fireEvent.click(within(detail).getByRole('button', { name: 'Ripristina questa revisione' }));
    expect(onRestore).not.toHaveBeenCalled();
    expect(within(detail).getByRole('group', { name: 'Conferma ripristino revisione' })).toHaveTextContent(
      'Le voci tornano come nella revisione 2 (nuova revisione). IVA e note restano come sono.',
    );
    fireEvent.click(within(detail).getByRole('button', { name: 'Conferma' }));
    expect(onRestore).toHaveBeenCalledWith(2);
  });

  it('cancel closes the confirmation without restoring', () => {
    const onRestore = renderTimeline();
    const detail = open(1);
    fireEvent.click(within(detail).getByRole('button', { name: 'Ripristina questa revisione' }));
    fireEvent.click(within(detail).getByRole('button', { name: 'Annulla' }));
    expect(onRestore).not.toHaveBeenCalled();
    expect(within(detail).getByRole('button', { name: 'Ripristina questa revisione' })).toBeInTheDocument();
  });

  it('restore disabled with reason when canRestore is false', () => {
    renderTimeline({ canRestore: false, restoreDisabledReason: 'Salva o annulla prima le modifiche' });
    const button = within(open(2)).getByRole('button', { name: 'Ripristina questa revisione' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', 'Salva o annulla prima le modifiche');
    // Visible too: a disabled button shows no tooltip on touch, and screen readers skip it.
    expect(screen.getByText('Salva o annulla prima le modifiche')).toBeVisible();
    expect(button).toHaveAccessibleDescription('Salva o annulla prima le modifiche');
  });

  it('shows the restore in progress on its revision', () => {
    renderTimeline({ restoringVersion: 2 });
    expect(within(open(2)).getByRole('button', { name: 'Ripristina questa revisione' })).toBeDisabled();
  });

  it('renders a Skeleton instead of Loader2 while revision detail is pending', () => {
    mockRevision.mockReturnValue({ isPending: true, isError: false } as unknown as ReturnType<typeof useAdminRevision>);
    renderTimeline();
    const detail = open(2);
    const status = within(detail).getByRole('status', { name: 'Caricamento' });
    expect(status.querySelector('svg')).toBeNull();
  });
});
