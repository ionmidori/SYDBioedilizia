import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { DossierDisclosure } from '../DossierDisclosure';
import { useDossierOutline } from '../useDossierOutline';

describe('DossierDisclosure', () => {
  it('renders closed by default with index, title, summary, and aria-expanded="false" without mounting children', () => {
    const onOpenChange = jest.fn();
    render(
      <DossierDisclosure
        indexLabel="1"
        title="Cosa chiede il cliente"
        summary={<span>2 lavori richiesti</span>}
        open={false}
        onOpenChange={onOpenChange}
        testId="section-request"
      >
        <div data-testid="inner-content">Dettagli nascosti</div>
      </DossierDisclosure>,
    );

    const trigger = screen.getByRole('button', { name: /1.*Cosa chiede il cliente/i });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    // WAI-ARIA APG valid HTML5: heading wraps button (never heading inside button)
    expect(trigger.closest('h2')).not.toBeNull();
    expect(trigger.querySelector('h2, h3, h4')).toBeNull();
    expect(screen.getByText('1')).toBeInTheDocument();
    expect(screen.getByText('Cosa chiede il cliente')).toBeInTheDocument();
    expect(screen.getByText('2 lavori richiesti')).toBeInTheDocument();
    expect(screen.queryByTestId('inner-content')).not.toBeInTheDocument();

    // Mobile & keyboard ergonomics (Emil Kowalski + WCAG 2.2 AA)
    expect(trigger.className).toContain('min-h-11');
    expect(trigger.className).toContain('touch-manipulation');
    expect(trigger.className).toContain('select-none');
    expect(trigger.className).toContain('focus-visible:ring-2');
  });

  it('calls onOpenChange(true) when clicked and links aria-controls to panel id when open', () => {
    const onOpenChange = jest.fn();
    const { rerender } = render(
      <DossierDisclosure
        indexLabel="2"
        title="Foto e render"
        open={false}
        onOpenChange={onOpenChange}
      >
        <div data-testid="inner-media">Galleria</div>
      </DossierDisclosure>,
    );

    const trigger = screen.getByRole('button', { name: /2.*Foto e render/i });
    fireEvent.click(trigger);
    expect(onOpenChange).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(true);

    rerender(
      <DossierDisclosure
        indexLabel="2"
        title="Foto e render"
        open={true}
        onOpenChange={onOpenChange}
      >
        <div data-testid="inner-media">Galleria</div>
      </DossierDisclosure>,
    );

    const expandedTrigger = screen.getByRole('button', { name: /2.*Foto e render/i });
    expect(expandedTrigger).toHaveAttribute('aria-expanded', 'true');
    const panelId = expandedTrigger.getAttribute('aria-controls');
    expect(panelId).toBeTruthy();
    const panel = document.getElementById(panelId!);
    expect(panel).toBeInTheDocument();
    expect(panel).toContainElement(screen.getByTestId('inner-media'));
  });

  it('keeps sibling header actions outside the trigger button so clicking them does not toggle the disclosure', () => {
    const onOpenChange = jest.fn();
    const onAction = jest.fn();

    render(
      <DossierDisclosure
        indexLabel="4.1"
        title="Bagno"
        level="group"
        headingLevel="h3"
        open={false}
        onOpenChange={onOpenChange}
        actions={
          <button type="button" onClick={onAction} data-testid="add-item-bagno">
            + Voce
          </button>
        }
      >
        <div>Voci bagno</div>
      </DossierDisclosure>,
    );

    const trigger = screen.getByRole('button', { name: /4\.1.*Bagno/i });
    const actionBtn = screen.getByTestId('add-item-bagno');
    // Valid HTML: action button must NOT be a descendant of trigger button
    expect(trigger.contains(actionBtn)).toBe(false);

    fireEvent.click(actionBtn);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it('applies danger and warning highlight styles when requested', () => {
    const { rerender } = render(
      <DossierDisclosure
        indexLabel="4.1.1"
        title="Rimozione sanitari"
        level="item"
        headingLevel="h4"
        highlight="danger"
        open={false}
        onOpenChange={jest.fn()}
        testId="item-disclosure"
      >
        <div>Dettagli</div>
      </DossierDisclosure>,
    );

    expect(screen.getByTestId('item-disclosure').className).toContain('border-danger');

    rerender(
      <DossierDisclosure
        indexLabel="4.1.1"
        title="Rimozione sanitari"
        level="item"
        headingLevel="h4"
        highlight="warning"
        open={false}
        onOpenChange={jest.fn()}
        testId="item-disclosure"
      >
        <div>Dettagli</div>
      </DossierDisclosure>,
    );

    expect(screen.getByTestId('item-disclosure').className).toContain('border-warning');
  });
});

describe('useDossierOutline', () => {
  it('starts completely collapsed and supports revealItem, revealItems, expandAll, and collapseAll', () => {
    const { result } = renderHook(() => useDossierOutline(3));

    expect(result.current.allExpanded).toBe(false);
    expect(result.current.isSectionOpen('request')).toBe(false);
    expect(result.current.isRoomOpen('bagno-1')).toBe(false);
    expect(result.current.isItemOpen(2)).toBe(false);

    act(() => {
      result.current.revealItem(2, 'bagno-1');
    });

    expect(result.current.isSectionOpen('items')).toBe(true);
    expect(result.current.isRoomOpen('bagno-1')).toBe(true);
    expect(result.current.isItemOpen(2)).toBe(true);
    expect(result.current.allExpanded).toBe(false);

    act(() => {
      result.current.expandAll(['request', 'media', 'items'], ['bagno-1', 'cucina-1'], 4);
    });

    expect(result.current.allExpanded).toBe(true);
    expect(result.current.isSectionOpen('request')).toBe(true);
    expect(result.current.isRoomOpen('cucina-1')).toBe(true);
    expect(result.current.isItemOpen(3)).toBe(true);

    act(() => {
      result.current.collapseAll();
    });

    expect(result.current.allExpanded).toBe(false);
    expect(result.current.openSections.size).toBe(0);
    expect(result.current.openRooms.size).toBe(0);
    expect(result.current.openItems.size).toBe(0);
  });

  it('revealItems opens items section plus all targeted rooms and indices', () => {
    const { result } = renderHook(() => useDossierOutline(4));

    act(() => {
      result.current.revealItems([0, 3], ['bagno', 'cucina']);
    });

    expect(result.current.isSectionOpen('items')).toBe(true);
    expect(result.current.isRoomOpen('bagno')).toBe(true);
    expect(result.current.isRoomOpen('cucina')).toBe(true);
    expect(result.current.isItemOpen(0)).toBe(true);
    expect(result.current.isItemOpen(3)).toBe(true);
    expect(result.current.isItemOpen(1)).toBe(false);
  });
});
