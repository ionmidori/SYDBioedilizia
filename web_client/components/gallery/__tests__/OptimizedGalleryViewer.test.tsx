import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { OptimizedGalleryViewer, type GalleryImage } from '../OptimizedGalleryViewer';

// The lightbox is not under test here.
jest.mock('../AdvancedLightbox', () => ({ AdvancedLightbox: () => null }));

const IMAGES: GalleryImage[] = [
  { id: 'a', url: 'https://example.test/bagno.png', title: 'bagno.png', type: 'image' },
  { id: 'b', url: 'https://example.test/pianta.pdf', title: 'pianta.pdf', type: 'quote' },
];

describe('OptimizedGalleryViewer without virtualization (the house media)', () => {
  it('opens and deletes with two sibling buttons, never one inside the other (axe nested-interactive)', () => {
    render(<OptimizedGalleryViewer images={IMAGES} enableVirtualization={false} onDeleteClick={jest.fn()} />);

    const open = screen.getByRole('button', { name: 'Apri bagno.png' });
    const remove = screen.getByRole('button', { name: 'Elimina bagno.png' });
    expect(open.tagName).toBe('BUTTON');
    expect(open).not.toContainElement(remove);
  });

  it('a click on "Elimina" deletes without opening', async () => {
    const onImageClick = jest.fn();
    const onDeleteClick = jest.fn();
    render(
      <OptimizedGalleryViewer images={IMAGES} enableVirtualization={false} onImageClick={onImageClick} onDeleteClick={onDeleteClick} />,
    );

    await userEvent.click(screen.getByRole('button', { name: 'Elimina pianta.pdf' }));

    expect(onDeleteClick).toHaveBeenCalledWith(expect.objectContaining({ id: 'b' }));
    expect(onImageClick).not.toHaveBeenCalled();
  });
});
