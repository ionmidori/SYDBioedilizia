import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AttachmentMenu, type AttachmentMenuProps } from '../AttachmentMenu';

jest.mock('framer-motion', () => ({
  motion: {
    div: ({
      children,
      ...rawProps
    }: React.PropsWithChildren<React.HTMLAttributes<HTMLDivElement> & Record<string, unknown>>) => {
      const props = { ...rawProps };
      delete props.variants;
      delete props.initial;
      delete props.animate;
      delete props.exit;
      delete props.transition;
      return <div {...props}>{children}</div>;
    },
  },
  AnimatePresence: ({ children }: React.PropsWithChildren<unknown>) => <>{children}</>,
  useReducedMotion: () => false,
}));

function makeProps(overrides: Partial<AttachmentMenuProps> = {}): AttachmentMenuProps {
  return {
    isOpen: true,
    onClose: jest.fn(),
    onGalleryPhotoClick: jest.fn(),
    onCameraClick: jest.fn(),
    onVideoClick: jest.fn(),
    onDocumentClick: jest.fn(),
    onCloudClick: jest.fn(),
    ...overrides,
  };
}

describe('AttachmentMenu', () => {
  it('focuses the first option on open and moves with ArrowDown, ArrowUp, Home and End (wrapping)', () => {
    render(<AttachmentMenu {...makeProps()} />);

    const items = screen.getAllByRole('menuitem');
    expect(items).toHaveLength(5);
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(items[0], { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[1]);

    fireEvent.keyDown(items[1], { key: 'End' });
    expect(document.activeElement).toBe(items[4]);

    fireEvent.keyDown(items[4], { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(items[0], { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[4]);

    fireEvent.keyDown(items[4], { key: 'Home' });
    expect(document.activeElement).toBe(items[0]);
  });

  it('closes on Escape and gives focus back to the trigger', () => {
    const trigger = document.createElement('button');
    document.body.appendChild(trigger);
    const onClose = jest.fn();

    try {
      render(<AttachmentMenu {...makeProps({ onClose, triggerRef: { current: trigger } })} />);

      fireEvent.keyDown(window, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(document.activeElement).toBe(trigger);
    } finally {
      trigger.remove();
    }
  });

  it('intercepts Escape in capture phase before earlier window bubble listeners (e.g. ChatWidget)', () => {
    const observedDefaultPrevented: boolean[] = [];
    const earlierBubbleListener = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        observedDefaultPrevented.push(event.defaultPrevented);
      }
    };
    window.addEventListener('keydown', earlierBubbleListener);

    try {
      const onClose = jest.fn();
      render(<AttachmentMenu {...makeProps({ onClose })} />);

      window.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }),
      );

      expect(onClose).toHaveBeenCalledTimes(1);
      expect(observedDefaultPrevented).toEqual([true]);
    } finally {
      window.removeEventListener('keydown', earlierBubbleListener);
    }
  });

  it('runs the option and closes the menu on click', async () => {
    const user = userEvent.setup();
    const props = makeProps();
    render(<AttachmentMenu {...props} />);

    await user.click(screen.getByRole('menuitem', { name: /galleria foto/i }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
    expect(props.onGalleryPhotoClick).toHaveBeenCalledTimes(1);
  });

  it('renders nothing when closed', () => {
    render(<AttachmentMenu {...makeProps({ isOpen: false })} />);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('options are plain touch-friendly buttons without transition-all', () => {
    render(<AttachmentMenu {...makeProps()} />);
    for (const item of screen.getAllByRole('menuitem')) {
      expect(item).toHaveAttribute('type', 'button');
      expect(item.className).toContain('touch-manipulation');
      expect(item.className).toContain('select-none');
      expect(item.className).not.toContain('transition-all');
    }
  });
});
