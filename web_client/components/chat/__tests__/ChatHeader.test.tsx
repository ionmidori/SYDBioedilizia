import { useState } from 'react';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ChatHeader } from '../ChatHeader';
import { ClearChatDialog } from '../ClearChatDialog';

describe('ChatHeader', () => {
    const defaultProps = {
        onMinimize: jest.fn(),
    };

    beforeEach(() => {
        jest.clearAllMocks();
    });

    it('should render with all elements', () => {
        render(<ChatHeader {...defaultProps} />);

        // Check for title (component shows "SYD", not "Assistente SYD")
        expect(screen.getByText(/syd/i)).toBeInTheDocument();

        // Check for architect badge text
        expect(screen.getByText(/architetto personale/i)).toBeInTheDocument();

        // Check for minimize button (using icon presence instead of aria-label)
        const buttons = screen.getAllByRole('button');
        expect(buttons.length).toBeGreaterThan(0);
    });

    it('should call onMinimize when minimize button clicked', () => {
        render(<ChatHeader {...defaultProps} />);

        // The icon-only button is found by its accessible name, as assistive tech announces it.
        fireEvent.click(screen.getByRole('button', { name: 'Riduci la chat' }));

        expect(defaultProps.onMinimize).toHaveBeenCalledTimes(1);
    });

    it('should display architect badge text', () => {
        render(<ChatHeader {...defaultProps} />);

        // Look for "Architetto personale" badge text
        expect(screen.getByText(/architetto/i)).toBeInTheDocument();
    });

    it('should have header structure with avatar and subtitle', () => {
        const { container } = render(<ChatHeader {...defaultProps} />);

        // Check that header container exists
        const header = container.firstChild;
        expect(header).toBeInTheDocument();

        // Verify architect badge text is present
        expect(screen.getByText(/architetto personale/i)).toBeInTheDocument();

        // Verify SYD name is present
        expect(screen.getByText(/syd/i)).toBeInTheDocument();
    });

    it('renders a slim single-row inline header with compact 32px avatar and WCAG mobile touch targets', () => {
        const { container } = render(
            <ChatHeader
                {...defaultProps}
                clearActionLabel="Pulisci tutta la chat"
                onRequestClear={jest.fn()}
            />,
        );

        const avatarWrapper = container.querySelector('.w-8.h-8');
        expect(avatarWrapper).toBeInTheDocument();

        const title = screen.getByRole('heading', { name: 'SYD' });
        const subtitle = screen.getByText('Architetto personale');
        expect(title.parentElement).toBe(subtitle.parentElement);
        expect(title.parentElement?.className).toContain('flex');
        expect(title.parentElement?.className).not.toContain('flex-col');

        const menuButton = screen.getByRole('button', { name: 'Altre azioni chat' });
        const minimizeButton = screen.getByRole('button', { name: 'Riduci la chat' });
        for (const button of [menuButton, minimizeButton]) {
            expect(button.className).toContain('w-11');
            expect(button.className).toContain('h-11');
            expect(button.className).toContain('touch-manipulation');
            expect(button.className).toContain('select-none');
            expect(button.className).not.toContain('border-line');
            expect(button.className).not.toContain('outline-none');
            expect(button.className).not.toContain('transition-all');
        }
    });

    it('positions mobile drag handle inside the inner relative row below safe-area-inset-top', () => {
        const { container } = render(
            <ChatHeader {...defaultProps} onPointerDown={jest.fn()} />,
        );

        const outerHeader = container.firstElementChild as HTMLElement;
        const innerRow = outerHeader.firstElementChild as HTMLElement;
        expect(innerRow.className).toContain('relative');
        expect(innerRow.querySelector('.pointer-events-none')).toBeInTheDocument();
    });

    it('does not render overflow menu button when onRequestClear is omitted', () => {
        render(<ChatHeader {...defaultProps} clearActionLabel="Pulisci tutta la chat" />);

        expect(screen.queryByRole('button', { name: 'Altre azioni chat' })).not.toBeInTheDocument();
    });

    it('renders menu trigger with aria attributes and invokes onRequestClear when menuitem is clicked', async () => {
        const user = userEvent.setup();
        const onRequestClear = jest.fn();

        render(
            <ChatHeader
                {...defaultProps}
                clearActionLabel="Ricomincia chat di Bagno"
                onRequestClear={onRequestClear}
            />,
        );

        const trigger = screen.getByRole('button', { name: 'Altre azioni chat' });
        expect(trigger).toHaveAttribute('aria-haspopup', 'menu');
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
        expect(screen.queryByRole('menu')).not.toBeInTheDocument();

        await user.click(trigger);

        expect(trigger).toHaveAttribute('aria-expanded', 'true');
        const menu = screen.getByRole('menu');
        expect(menu).toBeInTheDocument();

        const item = screen.getByRole('menuitem', { name: 'Ricomincia chat di Bagno' });
        expect(item).toBeEnabled();

        await user.click(item);

        expect(onRequestClear).toHaveBeenCalledTimes(1);
        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
    });

    it('disables menu item and does not invoke onRequestClear when canClear is false', async () => {
        const user = userEvent.setup();
        const onRequestClear = jest.fn();

        render(
            <ChatHeader
                {...defaultProps}
                clearActionLabel="Pulisci tutta la chat"
                canClear={false}
                onRequestClear={onRequestClear}
            />,
        );

        await user.click(screen.getByRole('button', { name: 'Altre azioni chat' }));
        const item = screen.getByRole('menuitem', { name: 'Pulisci tutta la chat' });
        expect(item).toBeDisabled();

        await user.click(item);
        expect(onRequestClear).not.toHaveBeenCalled();
    });

    it('closes menu on Escape, calls stopPropagation/preventDefault, and returns focus to trigger', async () => {
        const user = userEvent.setup();
        const onRequestClear = jest.fn();
        const windowKeyDown = jest.fn();
        window.addEventListener('keydown', windowKeyDown);

        try {
            render(
                <ChatHeader
                    {...defaultProps}
                    clearActionLabel="Ricomincia chat di Bagno"
                    onRequestClear={onRequestClear}
                />,
            );

            const trigger = screen.getByRole('button', { name: 'Altre azioni chat' });
            await user.click(trigger);

            const menuItem = screen.getByRole('menuitem', { name: 'Ricomincia chat di Bagno' });
            expect(menuItem).toHaveFocus();

            const escapeEvent = new KeyboardEvent('keydown', {
                key: 'Escape',
                bubbles: true,
                cancelable: true,
            });
            const stopPropagationSpy = jest.spyOn(escapeEvent, 'stopPropagation');
            const preventDefaultSpy = jest.spyOn(escapeEvent, 'preventDefault');

            act(() => {
                menuItem.dispatchEvent(escapeEvent);
            });

            expect(stopPropagationSpy).toHaveBeenCalled();
            expect(preventDefaultSpy).toHaveBeenCalled();
            expect(windowKeyDown).not.toHaveBeenCalled();
            expect(screen.queryByRole('menu')).not.toBeInTheDocument();
            expect(trigger).toHaveFocus();
        } finally {
            window.removeEventListener('keydown', windowKeyDown);
        }
    });

    it('stops pointerDown propagation on menu trigger so drag-to-close is not triggered', () => {
        const onPointerDown = jest.fn();

        render(
            <ChatHeader
                {...defaultProps}
                onPointerDown={onPointerDown}
                clearActionLabel="Pulisci tutta la chat"
                onRequestClear={jest.fn()}
            />,
        );

        const trigger = screen.getByRole('button', { name: 'Altre azioni chat' });
        fireEvent.pointerDown(trigger);

        expect(onPointerDown).not.toHaveBeenCalled();
    });

    it('closes the open menu on outside pointerdown', async () => {
        const user = userEvent.setup();

        render(
            <div>
                <div data-testid="outside">Outside</div>
                <ChatHeader
                    {...defaultProps}
                    clearActionLabel="Pulisci tutta la chat"
                    onRequestClear={jest.fn()}
                />
            </div>,
        );

        await user.click(screen.getByRole('button', { name: 'Altre azioni chat' }));
        expect(screen.getByRole('menu')).toBeInTheDocument();

        fireEvent.pointerDown(screen.getByTestId('outside'));
        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    });

    it('keeps focus in header flow instead of dropping to document.body on Tab and Shift+Tab from open menu', async () => {
        const user = userEvent.setup();

        render(
            <div>
                <button type="button">Elemento precedente</button>
                <ChatHeader
                    {...defaultProps}
                    clearActionLabel="Pulisci tutta la chat"
                    onRequestClear={jest.fn()}
                />
            </div>,
        );

        const trigger = screen.getByRole('button', { name: 'Altre azioni chat' });
        await user.click(trigger);
        expect(screen.getByRole('menuitem', { name: 'Pulisci tutta la chat' })).toHaveFocus();

        await user.tab();

        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
        expect(document.body).not.toHaveFocus();
        expect(screen.getByRole('button', { name: 'Riduci la chat' })).toHaveFocus();

        await user.click(trigger);
        expect(screen.getByRole('menuitem', { name: 'Pulisci tutta la chat' })).toHaveFocus();

        await user.tab({ shift: true });

        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
        expect(document.body).not.toHaveFocus();
        expect(screen.getByRole('button', { name: 'Elemento precedente' })).toHaveFocus();
    });

    it('returns focus to "Altre azioni chat" trigger when ClearChatDialog closes via Escape or Annulla', async () => {
        const user = userEvent.setup();

        function UnmockedHarness() {
            const [open, setOpen] = useState(false);
            return (
                <>
                    <ChatHeader
                        {...defaultProps}
                        clearActionLabel="Ricomincia chat di Bagno"
                        onRequestClear={() => setOpen(true)}
                    />
                    <ClearChatDialog
                        open={open}
                        onOpenChange={setOpen}
                        roomLabel="Bagno"
                        isClearing={false}
                        errorMessage={null}
                        onConfirm={jest.fn()}
                    />
                </>
            );
        }

        render(<UnmockedHarness />);

        const trigger = screen.getByRole('button', { name: 'Altre azioni chat' });

        // Dismiss via Escape
        await user.click(trigger);
        await user.click(screen.getByRole('menuitem', { name: 'Ricomincia chat di Bagno' }));
        expect(await screen.findByRole('dialog')).toBeInTheDocument();

        await user.keyboard('{Escape}');
        await waitFor(() => {
            expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        });
        expect(trigger).toHaveFocus();

        // Dismiss via Annulla
        await user.click(trigger);
        await user.click(screen.getByRole('menuitem', { name: 'Ricomincia chat di Bagno' }));
        expect(await screen.findByRole('dialog')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Annulla' }));
        await waitFor(() => {
            expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        });
        expect(trigger).toHaveFocus();
    });
});
