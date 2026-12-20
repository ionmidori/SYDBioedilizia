import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ComposerAlert } from '../ComposerAlert';

describe('ComposerAlert', () => {
  it('announces the message and dismisses from a 24px focus-visible button', async () => {
    const user = userEvent.setup();
    const onDismiss = jest.fn();

    render(
      <ComposerAlert
        message="Puoi selezionare al massimo 3 file alla volta."
        onDismiss={onDismiss}
        dismissLabel="Chiudi avviso allegati"
        testId="composer-file-error"
      />,
    );

    const alert = screen.getByRole('alert');
    expect(alert).toHaveAttribute('data-testid', 'composer-file-error');
    expect(alert).toHaveTextContent('Puoi selezionare al massimo 3 file alla volta.');

    const closeBtn = screen.getByRole('button', { name: 'Chiudi avviso allegati' });
    expect(closeBtn).toHaveAttribute('type', 'button');
    expect(closeBtn.className).toContain('min-w-6');
    expect(closeBtn.className).toContain('min-h-6');
    expect(closeBtn.className).toContain('focus-visible:outline-hidden');
    expect(closeBtn.className).toContain('focus-visible:ring-2');
    expect(closeBtn.className).not.toContain('outline-none');

    await user.click(closeBtn);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
