import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { SocialLink } from '@/lib/company-info/social';
import type { PortfolioCard } from '@/lib/portfolio';
import { CantiereStories } from '../CantiereStories';

const TEST_INSTAGRAM: SocialLink = {
  platform: 'instagram',
  handle: '@syd_test',
  url: 'https://www.instagram.com/syd_test/',
};

const REAL_PROJECT_1: PortfolioCard = {
  id: 'proj-1',
  title: 'Attico Parioli',
  category: 'Ristrutturazione',
  location: 'Roma, Parioli',
  image: 'https://storage.googleapis.com/syd-test/parioli.webp',
  description: 'Rifacimento completo zona giorno in travertino romano e rovere naturale.',
  stats: { area: '120 mq', duration: '90 giorni', budget: '' },
  isExample: false,
};

const REAL_PROJECT_2: PortfolioCard = {
  id: 'proj-2',
  title: 'Casa Prati',
  category: 'Bagno',
  location: 'Roma, Prati',
  image: 'https://storage.googleapis.com/syd-test/prati.webp',
  description: 'Nuova distribuzione degli ambienti con impianti certificati e finiture a calce.',
  stats: { area: '85 mq', duration: '60 giorni', budget: '' },
  isExample: false,
};

const EXAMPLE_PROJECT: PortfolioCard = {
  id: 'example-1',
  title: 'Progetto Esempio',
  category: 'Esempio',
  location: 'Roma',
  image: 'https://storage.googleapis.com/syd-test/example.webp',
  description: 'Esempio illustrativo.',
  stats: { area: '', duration: '', budget: '' },
  isExample: true,
};

describe('CantiereStories & StoryViewerDialog', () => {
  it('renders nothing when instagram is null and there are no real projects', () => {
    const { container } = render(<CantiereStories instagram={null} projects={[]} />);
    expect(container.firstChild).toBeNull();

    const { container: onlyExamples } = render(
      <CantiereStories instagram={null} projects={[EXAMPLE_PROJECT]} />,
    );
    expect(onlyExamples.firstChild).toBeNull();
  });

  it('renders only the Instagram profile ring when instagram is set and real projects are empty', () => {
    render(<CantiereStories instagram={TEST_INSTAGRAM} projects={[EXAMPLE_PROJECT]} />);

    const igLink = screen.getByRole('link', { name: /@syd_test/i });
    expect(igLink).toHaveAttribute('href', 'https://www.instagram.com/syd_test/');
    expect(igLink).toHaveAttribute('target', '_blank');
    expect(igLink).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });

  it('renders Instagram profile link plus highlight buttons strictly for real projects with photos', () => {
    const { container } = render(
      <CantiereStories
        instagram={TEST_INSTAGRAM}
        projects={[REAL_PROJECT_1, EXAMPLE_PROJECT, REAL_PROJECT_2]}
      />,
    );

    const igLink = screen.getByRole('link', { name: /@syd_test/i });
    expect(igLink).toHaveAttribute('href', TEST_INSTAGRAM.url);

    const storyButtons = screen.getAllByRole('button');
    expect(storyButtons).toHaveLength(2);
    expect(storyButtons[0]).toHaveAccessibleName(/Attico Parioli/i);
    expect(storyButtons[1]).toHaveAccessibleName(/Casa Prati/i);

    for (const btn of storyButtons) {
      expect(btn.className).toMatch(/min-h-11/);
      expect(btn.className).toMatch(/min-w-11/);
    }

    // Never leaks example items or AI scroll-sequence frames
    expect(screen.queryByText(/Progetto Esempio/i)).not.toBeInTheDocument();
    const imgs = Array.from(container.querySelectorAll('img'));
    for (const img of imgs) {
      expect(img.getAttribute('src') ?? '').not.toContain('/editorial/syd-sequence/');
    }
  });

  it('opens photo-only StoryViewerDialog, supports keyboard navigation, links to Instagram, and omits video controls', async () => {
    const user = userEvent.setup();
    render(
      <CantiereStories
        instagram={TEST_INSTAGRAM}
        projects={[REAL_PROJECT_1, REAL_PROJECT_2]}
      />,
    );

    await user.click(screen.getByRole('button', { name: /Attico Parioli/i }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('data-state', 'open');
    expect(dialog.className).toContain('z-[210]');
    expect(within(dialog).getByText(REAL_PROJECT_1.description)).toBeInTheDocument();

    const closeBtn = within(dialog).getByRole('button', { name: /^chiudi$/i });
    expect(closeBtn.className).toContain('hover:text-on-primary');

    const followLink = within(dialog).getByRole('link', { name: /segui su instagram/i });
    expect(followLink).toHaveAttribute('href', TEST_INSTAGRAM.url);
    expect(followLink).toHaveAttribute('target', '_blank');

    // Photo-only: zero inert video controls
    expect(within(dialog).queryByRole('button', { name: /play|pausa|riproduci|audio|muto/i })).not.toBeInTheDocument();

    // Keyboard navigation: ArrowRight -> slide 2, ArrowLeft -> slide 1, Escape -> close
    await user.keyboard('{ArrowRight}');
    expect(within(dialog).getByText(REAL_PROJECT_2.description)).toBeInTheDocument();

    await user.keyboard('{ArrowLeft}');
    expect(within(dialog).getByText(REAL_PROJECT_1.description)).toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('renders a single notch launcher that expands 3 vertical story notches on click', async () => {
    const user = userEvent.setup();
    render(
      <CantiereStories
        variant="notch"
        instagram={TEST_INSTAGRAM}
        projects={[REAL_PROJECT_1, REAL_PROJECT_2]}
      />,
    );

    const toggle = screen.getByRole('button', { name: /apri storie instagram/i });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('list')).not.toBeInTheDocument();

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    const menu = screen.getByRole('list', { name: /storie instagram/i });
    const items = within(menu).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(within(menu).getByRole('link', { name: /@syd_test/i })).toHaveAttribute(
      'href',
      TEST_INSTAGRAM.url,
    );

    // Clicking a project notch closes the stack and opens the StoryViewerDialog
    await user.click(within(menu).getByRole('button', { name: /Attico Parioli/i }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.queryByRole('list')).not.toBeInTheDocument();

    // Keyboard focus comes back to the launcher, from the viewer and from the menu
    await user.keyboard('{Escape}');
    await waitFor(() => expect(toggle).toHaveFocus());
    await user.click(toggle);
    await user.tab();
    expect(toggle).not.toHaveFocus();
    await user.keyboard('{Escape}');
    expect(toggle).toHaveFocus();
  });
});
