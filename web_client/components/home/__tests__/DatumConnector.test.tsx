import { render } from '@testing-library/react';
import { DatumConnector } from '../DatumConnector';

describe('DatumConnector', () => {
  it('renders a decorative horizontal hairline with default dot marker', () => {
    const { container } = render(<DatumConnector variant="horizontal" />);
    const root = container.firstElementChild as HTMLElement;

    expect(root).toHaveAttribute('aria-hidden', 'true');
    expect(root).toHaveAttribute('data-datum-variant', 'horizontal');
    expect(root.querySelector('[data-datum-marker="dot"]')).toBeInTheDocument();
    expect(root.querySelector('[data-datum-line]')).toHaveClass('bg-line-strong');
  });

  it('renders a vertical hairline with registration cross marker when requested', () => {
    const { container } = render(<DatumConnector variant="vertical" marker="cross" />);
    const root = container.firstElementChild as HTMLElement;

    expect(root).toHaveAttribute('aria-hidden', 'true');
    expect(root).toHaveAttribute('data-datum-variant', 'vertical');
    expect(root.querySelector('[data-datum-marker="cross"]')).toBeInTheDocument();
    expect(root.querySelector('[data-datum-line]')).toHaveClass('bg-line-strong');
  });

  it('animates the pencil variant via scaleX with semantic on-scrim styling and reduced-motion safety', () => {
    const { container, rerender } = render(
      <DatumConnector variant="pencil" active={false} tone="on-scrim" />,
    );
    const root = container.firstElementChild as HTMLElement;
    const line = root.querySelector('[data-datum-line]') as HTMLElement;

    expect(root).toHaveAttribute('aria-hidden', 'true');
    expect(root).toHaveAttribute('data-datum-variant', 'pencil');
    expect(line).toHaveAttribute('data-active', 'false');
    expect(line).toHaveClass('scale-x-0');
    expect(line).toHaveClass('bg-on-scrim');
    expect(line).toHaveClass('motion-reduce:transition-none');

    rerender(<DatumConnector variant="pencil" active tone="on-scrim" />);
    expect(line).toHaveAttribute('data-active', 'true');
    expect(line).toHaveClass('scale-x-100');
  });
});
