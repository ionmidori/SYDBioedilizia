import React, { useState } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ResponsiveDrawer } from '../responsive-drawer';
import { useMediaQuery } from '@/hooks/use-media-query';

jest.mock('@/hooks/use-media-query', () => ({ useMediaQuery: jest.fn() }));
const mediaQuery = useMediaQuery as jest.Mock;

/** A page with the chat composer beside the opener: the panel must leave both usable. */
function Page({ kind }: { kind?: 'dialog' | 'side-panel' }) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState('');
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Scheda Bagno
      </button>
      <label>
        Messaggio
        <input value={typed} onChange={(e) => setTyped(e.target.value)} />
      </label>
      <ResponsiveDrawer kind={kind} open={open} onOpenChange={setOpen} title="Bagno" description="Scheda della stanza">
        <p>Contenuto della scheda</p>
      </ResponsiveDrawer>
    </>
  );
}

describe('ResponsiveDrawer kind="side-panel" on desktop', () => {
  beforeEach(() => mediaQuery.mockReturnValue(true));

  it('is a non-modal panel named by its title', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));

    const panel = await screen.findByRole('dialog', { name: 'Bagno' });
    expect(panel).not.toHaveAttribute('aria-modal', 'true');
    expect(screen.getByText('Contenuto della scheda')).toBeInTheDocument();
    // A modal would hide the rest of the page from assistive technology (getByRole skips it).
    expect(screen.getByRole('textbox', { name: 'Messaggio' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Scheda Bagno' })).toBeInTheDocument();
  });

  it('leaves the chat usable while open', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    await userEvent.type(screen.getByLabelText('Messaggio'), 'ciao');

    expect(screen.getByLabelText('Messaggio')).toHaveValue('ciao');
    expect(screen.getByRole('dialog', { name: 'Bagno' })).toBeInTheDocument();
  });

  it('closes with Esc and gives the focus back to the opener', async () => {
    render(<Page kind="side-panel" />);
    const opener = screen.getByRole('button', { name: 'Scheda Bagno' });
    await userEvent.click(opener);
    await screen.findByRole('dialog', { name: 'Bagno' });

    await userEvent.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Bagno' })).not.toBeInTheDocument());
    expect(opener).toHaveFocus();
  });

  it('closes with its X', async () => {
    render(<Page kind="side-panel" />);
    const opener = screen.getByRole('button', { name: 'Scheda Bagno' });
    await userEvent.click(opener);
    await screen.findByRole('dialog', { name: 'Bagno' });

    await userEvent.click(screen.getByRole('button', { name: 'Chiudi Bagno' }));

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Bagno' })).not.toBeInTheDocument());
    expect(opener).toHaveFocus();
  });
  it('fades its content at the bottom edge', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    const panel = await screen.findByRole('dialog', { name: 'Bagno' });

    expect(panel).toContainElement(screen.getByTestId('scroll-fade'));
  });
});

describe('ResponsiveDrawer kind="side-panel" on mobile', () => {
  beforeAll(() => {
    // vaul captures the pointer on press; JSDOM has no pointer capture.
    HTMLElement.prototype.setPointerCapture ??= jest.fn();
    HTMLElement.prototype.releasePointerCapture ??= jest.fn();
  });
  beforeEach(() => mediaQuery.mockReturnValue(false));

  it('is a drawer with the X on top and no "Chiudi" button at the bottom', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));

    await screen.findByRole('dialog', { name: 'Bagno' });
    expect(screen.getByRole('button', { name: 'Chiudi Bagno' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Chiudi' })).not.toBeInTheDocument();
    expect(screen.getByText('Contenuto della scheda')).toBeInTheDocument();
  });

  it('at half height has no scrim and leaves the chat behind usable', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    expect(document.querySelector('[data-vaul-overlay]')).toBeNull();
    const composer = screen.getByRole('textbox', { name: 'Messaggio' });
    expect(composer.closest('[aria-hidden="true"]')).toBeNull();
    await userEvent.type(composer, 'ciao');
    expect(composer).toHaveValue('ciao');
  });

  it('grows to full screen and back from its handle', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    const handle = screen.getByRole('button', { name: 'Schermo intero' });
    expect(handle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(handle);
    expect(handle).toHaveAttribute('aria-expanded', 'true');
    expect(handle).toHaveAccessibleName('Metà schermo');
    expect(screen.getByTestId('snap-drawer-body')).toHaveClass('overflow-y-auto');
  });

  it('closes with Esc and gives the focus back to the opener', async () => {
    render(<Page kind="side-panel" />);
    const opener = screen.getByRole('button', { name: 'Scheda Bagno' });
    await userEvent.click(opener);
    await screen.findByRole('dialog', { name: 'Bagno' });

    await userEvent.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Bagno' })).not.toBeInTheDocument());
    expect(opener).toHaveFocus();
  });

  it('at half height rests above the chat composer, at full height covers it', async () => {
    function Lifted() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Scheda Bagno
          </button>
          <ResponsiveDrawer kind="side-panel" open={open} onOpenChange={setOpen} title="Bagno" bottomInset={130}>
            <p>Contenuto della scheda</p>
          </ResponsiveDrawer>
        </>
      );
    }
    render(<Lifted />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    const sheet = await screen.findByRole('dialog', { name: 'Bagno' });

    expect(sheet).toHaveStyle({ bottom: '130px' });
    await userEvent.click(screen.getByRole('button', { name: 'Schermo intero' }));
    expect(sheet).toHaveStyle({ bottom: '0px' });
  });

  it('at half height its content scrolls', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    expect(screen.getByTestId('snap-drawer-body')).toHaveClass('overflow-y-auto');
  });

  it('fades its content at the bottom edge', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    expect(screen.getByTestId('snap-drawer-body')).toContainElement(screen.getByTestId('scroll-fade'));
    expect(screen.getByTestId('scroll-fade')).toHaveAttribute('aria-hidden', 'true');
  });

  it('closes with its X', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    await screen.findByRole('dialog', { name: 'Bagno' });

    await userEvent.click(screen.getByRole('button', { name: 'Chiudi Bagno' }));

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Bagno' })).not.toBeInTheDocument());
  });

  it('stacks above ChatWidget (z-[110]) without a duplicate bottom border', async () => {
    render(<Page kind="side-panel" />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
    const sheet = await screen.findByRole('dialog', { name: 'Bagno' });

    expect(sheet.className).toContain('z-[110]');
    expect(sheet.className).toContain('border-t');
    expect(sheet.className).toContain('border-x');
    expect(sheet.className).not.toMatch(/(?:^|\s)border(?:\s|$)/);
  });
});

describe('ResponsiveDrawer default kind (dialog), unchanged', () => {
  it('is a modal dialog on desktop', async () => {
    mediaQuery.mockReturnValue(true);
    render(<Page />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));

    expect(await screen.findByRole('dialog', { name: 'Bagno' })).toBeInTheDocument();
  });

  it('keeps the "Chiudi" button at the bottom on mobile', async () => {
    mediaQuery.mockReturnValue(false);
    render(<Page />);
    await userEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));

    await screen.findByRole('dialog', { name: 'Bagno' });
    expect(screen.getByRole('button', { name: 'Chiudi' })).toBeInTheDocument();
  });
});
