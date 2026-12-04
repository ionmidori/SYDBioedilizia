import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import { QuoteItemsEditor } from '../QuoteItemsEditor';
import type { QuoteItem, QuoteRoom } from '@/types/quote';

const base: QuoteItem = {
  sku: 'PIT-001',
  description: 'Pittura pareti',
  unit: 'mq',
  qty: 10,
  unit_price: 12.5,
  total: 125,
  manual_override: false,
  ai_reasoning: 'Superficie dichiarata dal cliente',
};

function setup(overrides: Partial<React.ComponentProps<typeof QuoteItemsEditor>> = {}) {
  const onChange = jest.fn();
  render(
    <QuoteItemsEditor
      items={[base]}
      saved={[base]}
      errors={new Map()}
      readOnly={false}
      onChange={onChange}
      {...overrides}
    />,
  );
  return onChange;
}

describe('QuoteItemsEditor', () => {
  it('renders legacy items without rooms collapsed by default as 4.1, 4.2 disclosures and reveals inputs on expand', () => {
    const onChange = setup();
    const trigger = screen.getByRole('button', { name: /4\.1.*Pittura pareti/i });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(trigger).toHaveTextContent('125,00');
    expect(screen.queryByTestId('item-qty-0')).not.toBeInTheDocument();

    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('item-total-0')).toHaveTextContent('125,00');

    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '12' } });
    expect(onChange).toHaveBeenCalledWith([expect.objectContaining({ sku: 'PIT-001', qty: 12 })]);
  });

  it('highlights only the lines that differ from the saved version', () => {
    setup({
      items: [base, { ...base, sku: 'PIT-002', description: 'Stuccatura', qty: 3 }],
      saved: [base, { ...base, sku: 'PIT-002', description: 'Stuccatura', qty: 2 }],
    });
    const rows = screen.getAllByTestId('items-row');
    expect(rows[0]).not.toHaveAttribute('data-changed');
    expect(rows[1]).toHaveAttribute('data-changed', 'true');
    expect(rows[1]).toHaveTextContent('modificata');
  });

  it('shows the AI reasoning when expanded and adds a manual line that auto-expands', () => {
    const onChange = jest.fn();
    const { rerender } = render(
      <QuoteItemsEditor
        items={[base]}
        saved={[base]}
        errors={new Map()}
        readOnly={false}
        onChange={onChange}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /4\.1.*Pittura pareti/i }));
    expect(screen.getByText('Superficie dichiarata dal cliente')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('add-item'));
    expect(onChange).toHaveBeenCalledWith([
      base,
      expect.objectContaining({ sku: 'MANUALE-001', manual_override: true }),
    ]);

    const addedItem = onChange.mock.calls[0][0][1] as QuoteItem;
    rerender(
      <QuoteItemsEditor
        items={[base, addedItem]}
        saved={[base]}
        errors={new Map()}
        readOnly={false}
        onChange={onChange}
      />,
    );
    expect(screen.getByTestId('item-description-1')).toBeInTheDocument();
  });

  it('marks a line priced from the regional prezzario, with its full source once expanded', () => {
    const source = 'Prezzario Regionale Lazio 2023 · art. A 3.01.15.f.';
    const prz: QuoteItem = { ...base, sku: 'PRZ A 3.01.15.f.', description: 'Vespaio aerato', price_source: source };
    setup({ items: [prz], saved: [prz] });

    const trigger = screen.getByRole('button', { name: /4.1.*Vespaio aerato/i });
    expect(within(trigger).getByText('Prezzario')).toBeInTheDocument();
    fireEvent.click(trigger);
    expect(screen.getByText(source)).toBeInTheDocument();
  });

  it('drops the prezzario source once the team changes the price or the unit', () => {
    const prz: QuoteItem = { ...base, sku: 'PRZ A.1', description: 'Vespaio aerato', price_source: 'Prezzario X' };
    const onChange = setup({ items: [prz], saved: [prz] });
    fireEvent.click(screen.getByRole('button', { name: /4\.1.*Vespaio aerato/i }));

    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '12' } });
    expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ qty: 12, price_source: 'Prezzario X' })]);
    fireEvent.change(screen.getByTestId('item-price-0'), { target: { value: '45' } });
    expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ unit_price: 45, price_source: null })]);
  });

  it('has no prezzario mark on a price-book line', () => {
    setup();
    expect(screen.queryByText('Prezzario')).not.toBeInTheDocument();
  });

  it('removes a line once expanded', () => {
    const onChange = setup();
    fireEvent.click(screen.getByRole('button', { name: /4\.1.*Pittura pareti/i }));
    fireEvent.click(screen.getByRole('button', { name: /Rimuovi la voce Pittura pareti/ }));
    expect(onChange).toHaveBeenCalledWith([]);
  });

  it('is read-only when the quote cannot be edited', () => {
    setup({ readOnly: true });
    fireEvent.click(screen.getByRole('button', { name: /4\.1.*Pittura pareti/i }));
    expect(screen.getByTestId('item-qty-0')).toBeDisabled();
    expect(screen.queryByTestId('add-item')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Rimuovi/ })).not.toBeInTheDocument();
  });

  it('auto-expands items with validation errors so per-field alerts are immediately visible', () => {
    setup({ errors: new Map([[0, { qty: 'Quantità non valida' }]]) });
    expect(screen.getByRole('alert')).toHaveTextContent('Quantità non valida');
    expect(screen.getByTestId('item-qty-0')).toHaveAttribute('aria-invalid', 'true');
  });

  describe('multi-room quote', () => {
    const rooms: QuoteRoom[] = [
      { room_id: 'bagno1', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 0 },
      { room_id: 'cucina1', room_label: 'Cucina', room_type: 'cucina', room_subtotal: 0 },
      { room_id: 'generale', room_label: 'Generale', room_type: 'altro', room_subtotal: 0 },
    ];
    const bagno1 = { ...base, sku: 'BAG-001', description: 'Rimozione sanitari', room_id: 'bagno1' };
    const bagno2 = { ...base, sku: 'BAG-002', description: 'Rimozione rivestimento', qty: 5, unit_price: 20, room_id: 'bagno1' };
    const cucina = { ...base, sku: 'CUC-TOP-001', description: 'Top cucina', qty: 2, unit_price: 85, room_id: 'cucina1' };

    it('renders rooms collapsed by default as 4.1, 4.2, 4.3 with visible subtotals and expands to 4.1.1, 4.1.2 items', () => {
      setup({ items: [bagno1, bagno2, cucina], saved: [bagno1, bagno2, cucina], rooms });
      const sections = screen.getAllByTestId('room-section');
      expect(sections.map((s) => s.getAttribute('aria-label'))).toEqual([
        'Stanza Bagno',
        'Stanza Cucina',
        'Stanza Generale',
      ]);

      // Subtotals remain visible even while collapsed
      expect(screen.getByTestId('room-subtotal-bagno1')).toHaveTextContent('225,00');
      expect(screen.getByTestId('room-subtotal-cucina1')).toHaveTextContent('170,00');
      expect(screen.getByTestId('room-subtotal-generale')).toHaveTextContent('0,00');
      expect(screen.queryByTestId('item-description-0')).not.toBeInTheDocument();
      expect(screen.queryByTestId('add-item')).not.toBeInTheDocument();

      // Expand 4.1 Bagno -> reveals collapsed 4.1.1 and 4.1.2 items
      const bagnoTrigger = screen.getByRole('button', { name: /4\.1.*Bagno/i });
      expect(bagnoTrigger).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(bagnoTrigger);
      expect(bagnoTrigger).toHaveAttribute('aria-expanded', 'true');

      const item1Trigger = within(sections[0]).getByRole('button', { name: /4\.1\.1.*Rimozione sanitari/i });
      const item2Trigger = within(sections[0]).getByRole('button', { name: /4\.1\.2.*Rimozione rivestimento/i });
      expect(item1Trigger).toHaveAttribute('aria-expanded', 'false');
      expect(item2Trigger).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByTestId('item-description-0')).not.toBeInTheDocument();

      // Expand 4.1.1 -> reveals inputs
      fireEvent.click(item1Trigger);
      expect(within(sections[0]).getByDisplayValue('Rimozione sanitari')).toBeInTheDocument();
      expect(screen.getByTestId('item-qty-0')).toBeInTheDocument();
    });

    it('clicking + Voce on a collapsed room adds a manual line and auto-expands both room and new item', () => {
      const onChange = jest.fn();
      const { rerender } = render(
        <QuoteItemsEditor
          items={[bagno1, cucina]}
          saved={[bagno1, cucina]}
          errors={new Map()}
          readOnly={false}
          onChange={onChange}
          rooms={rooms}
        />,
      );

      const cucinaTrigger = screen.getByRole('button', { name: /^4\.2\s+Cucina/i });
      const addBtn = screen.getByTestId('add-item-cucina1');
      expect(cucinaTrigger.contains(addBtn)).toBe(false);

      fireEvent.click(addBtn);
      expect(onChange).toHaveBeenCalledWith([
        bagno1,
        cucina,
        expect.objectContaining({ sku: 'MANUALE-001', room_id: 'cucina1' }),
      ]);

      const added = onChange.mock.calls[0][0][2] as QuoteItem;
      rerender(
        <QuoteItemsEditor
          items={[bagno1, cucina, added]}
          saved={[bagno1, cucina]}
          errors={new Map()}
          readOnly={false}
          onChange={onChange}
          rooms={rooms}
        />,
      );

      expect(screen.getByRole('button', { name: /^4\.2\s+Cucina/i })).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByTestId('item-description-2')).toBeInTheDocument();
    });

    it('auto-expands collapsed room and offending item when errors exist', () => {
      setup({
        items: [bagno1, cucina],
        saved: [bagno1, cucina],
        rooms,
        errors: new Map([[1, { unit_price: 'Prezzo non valido' }]]),
      });

      expect(screen.getByRole('button', { name: /^4\.1\s+Bagno/i })).toHaveAttribute('aria-expanded', 'false');
      expect(screen.getByRole('button', { name: /^4\.2\s+Cucina/i })).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByRole('alert')).toHaveTextContent('Prezzo non valido');
      expect(screen.getByTestId('item-price-1')).toHaveAttribute('aria-invalid', 'true');
    });

    it('moves a line to another room once expanded', () => {
      const onChange = setup({ items: [bagno1, cucina], saved: [bagno1, cucina], rooms });
      fireEvent.click(screen.getByRole('button', { name: /4\.1.*Bagno/i }));
      fireEvent.click(screen.getByRole('button', { name: /4\.1\.1.*Rimozione sanitari/i }));
      fireEvent.change(screen.getByTestId('item-room-0'), { target: { value: 'generale' } });
      expect(onChange).toHaveBeenCalledWith([{ ...bagno1, room_id: 'generale' }, cucina]);
    });

    it('has no room picker when read-only', () => {
      setup({ items: [bagno1], saved: [bagno1], rooms, readOnly: true });
      fireEvent.click(screen.getByRole('button', { name: /4\.1.*Bagno/i }));
      fireEvent.click(screen.getByRole('button', { name: /4\.1\.1.*Rimozione sanitari/i }));
      expect(screen.queryByTestId('item-room-0')).not.toBeInTheDocument();
      expect(screen.queryByTestId('add-item-bagno1')).not.toBeInTheDocument();
    });
  });
});
