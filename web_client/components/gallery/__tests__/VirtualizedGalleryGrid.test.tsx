import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { VirtualizedGalleryGrid } from '../VirtualizedGalleryGrid';

// react-window lays cells out by measured size: here every cell is drawn, the layout is not under test.
jest.mock('react-window', () => ({
  Grid: ({
    cellComponent: Cell,
    cellProps,
    columnCount,
    rowCount,
  }: {
    cellComponent: React.ComponentType<Record<string, unknown>>;
    cellProps: Record<string, unknown>;
    columnCount: number;
    rowCount: number;
  }) => (
    <div>
      {Array.from({ length: rowCount * columnCount }, (_, i) => (
        <Cell
          key={i}
          {...cellProps}
          rowIndex={Math.floor(i / columnCount)}
          columnIndex={i % columnCount}
          style={{}}
          ariaAttributes={{ role: 'gridcell', 'aria-colindex': (i % columnCount) + 1 }}
        />
      ))}
    </div>
  ),
}));

const ITEMS = [
  { id: 'a', url: 'https://example.test/bagno.png', title: 'bagno.png', type: 'image' as const },
  { id: 'b', url: 'https://example.test/pianta.pdf', title: 'pianta.pdf', type: 'quote' as const },
];

beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 });
});

describe('VirtualizedGalleryGrid', () => {
  it('opens and deletes with two sibling buttons, never one inside the other (axe nested-interactive)', () => {
    render(<VirtualizedGalleryGrid items={ITEMS} onItemClick={jest.fn()} onDeleteClick={jest.fn()} columnCount={2} />);

    const open = screen.getByRole('button', { name: 'Apri bagno.png' });
    const remove = screen.getByRole('button', { name: 'Elimina bagno.png' });
    expect(open.tagName).toBe('BUTTON');
    expect(open).not.toContainElement(remove);
    expect(remove).not.toContainElement(open);
  });

  it('a click on "Elimina" deletes without opening', async () => {
    const onItemClick = jest.fn();
    const onDeleteClick = jest.fn();
    render(<VirtualizedGalleryGrid items={ITEMS} onItemClick={onItemClick} onDeleteClick={onDeleteClick} columnCount={2} />);

    await userEvent.click(screen.getByRole('button', { name: 'Elimina pianta.pdf' }));

    expect(onDeleteClick).toHaveBeenCalledWith(ITEMS[1]);
    expect(onItemClick).not.toHaveBeenCalled();
  });

  it('opens an item with a click or the keyboard', async () => {
    const onItemClick = jest.fn();
    render(<VirtualizedGalleryGrid items={ITEMS} onItemClick={onItemClick} columnCount={2} />);

    await userEvent.click(screen.getByRole('button', { name: 'Apri bagno.png' }));
    screen.getByRole('button', { name: 'Apri pianta.pdf' }).focus();
    await userEvent.keyboard('{Enter}');

    expect(onItemClick.mock.calls).toEqual([
      [ITEMS[0], 0],
      [ITEMS[1], 1],
    ]);
  });
});
