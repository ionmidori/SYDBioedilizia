/**
 * Characterization: the data-driven /blog/[slug] route reproduces the former
 * hand-written pages (fixtures recorded from them before the refactor).
 *
 * Intended differences, and only these, are normalised before comparing:
 *  1. Literal HTML entities (&apos; &quot; &amp;) that leaked into the visible
 *     FAQ text are decoded — readers used to see "sull&apos;esistente".
 *  2. FAQ questions are <h3> (were <h4>, skipping a level under the <h2>).
 *  3. Callout text is wrapped in a <p> (one article had it bare in a <div>).
 *  4. JSON-LD URLs use SITE_URL (were https://sydbioedilizia.it) and a
 *     publisher logo that exists (was /images/logo.png, a 404).
 *  5. Articles that had no og:article:author now carry the company name;
 *     Article JSON-LD uses Person when post.author is set and Organization otherwise.
 *  6. Task 6 promoted keyPoints/takeaways boxes to <h2>, added a visible
 *     byline and cover image in the article header, and added fiscal
 *     documentation callouts on bonus/humidity articles (reflected in fixtures).
 *
 * Line breaks are part of the comparison: capture.ts turns <br> into a marker.
 */
import fs from "fs";
import path from "path";
import { render } from "@testing-library/react";
import BlogArticlePage, {
  generateMetadata,
  generateStaticParams,
} from "@/app/blog/[slug]/page";
import { BLOG_POSTS } from "@/lib/blog";
import { BLOG_LOGO_URL } from "@/lib/blog/seo";
import { SITE_NAME, SITE_URL } from "@/lib/site";
import { captureArticle, normalise } from "../__test-utils__/capture";

jest.mock("@/components/sections/Navbar", () => ({ Navbar: () => null }));
jest.mock("@/components/sections/Footer", () => ({ Footer: () => null }));
jest.mock("@/components/blog/BlogBackButton", () => ({
  BlogBackButton: () => null,
}));

interface Fixture {
  metadata: Record<string, string | string[] | undefined>;
  structure: string[];
  text: string;
  jsonLd: { "@graph": Array<Record<string, unknown>> };
}

/** Card titles of the original index (lib/blog-posts.ts before the refactor). */
const ORIGINAL_INDEX_TITLES: Record<string, string> = {
  "costi-ristrutturazione-casa-2026":
    "Quanto Costa Ristrutturare Casa nel 2026? Prezzi e ROI",
  "smart-remodel-ristrutturazione-senza-demolire":
    "Smart Remodel: Ristrutturare Senza Demolire",
  "tendenze-layout-interni-2026":
    "Tendenze Layout Interni 2026: Addio Open Space",
  "bonus-ristrutturazioni-2025-2026":
    "Bonus Ristrutturazioni 2026: La Guida Completa senza sorprese",
  "umidita-risalita-roma":
    "Come eliminare definitivamente l'umidità di risalita nei palazzi storici romani",
  "tendenze-bagno-2026":
    "Tendenze 2026 per il Bagno: Materiali Ecologici e Design Minimalista",
  "isolamento-acustico-interni":
    "Isolamento Acustico Naturale: Stop ai Rumori del Vicinato",
  "pavimenti-resina-vantaggi":
    "Pavimenti in Resina e Microcemento: Vantaggi e Applicazioni",
};

const fixturesDir = path.resolve(__dirname, "..", "__fixtures__");
const loadFixture = (slug: string): Fixture =>
  JSON.parse(fs.readFileSync(path.join(fixturesDir, `${slug}.json`), "utf8"));

const decode = (s: string) =>
  s
    .replace(/&apos;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&");
const plain = (s: string) => normalise(s.replace(/\*\*/g, ""));

async function renderArticle(slug: string) {
  const params = Promise.resolve({ slug });
  const element = await BlogArticlePage({ params });
  const { container } = render(element);
  return {
    capture: captureArticle(container),
    metadata: await generateMetadata({ params }),
  };
}

describe("blog route", () => {
  it("prerenders exactly the registered articles", () => {
    expect(generateStaticParams()).toEqual(
      BLOG_POSTS.map((p) => ({ slug: p.slug })),
    );
  });
});

describe.each(
  BLOG_POSTS.filter((p) => Object.hasOwn(ORIGINAL_INDEX_TITLES, p.slug)).map(
    (p) => [p.slug, p] as const,
  ),
)(
  "characterization: %s",
  (slug, post) => {
    const fixture = loadFixture(slug);
    const faqQuestions = new Set((post.faq ?? []).map((f) => normalise(f.question)));
    const calloutTexts = new Set(
      post.body.flatMap((b) =>
        b.type === "callout" ? [`p:${plain(b.text)}`] : [],
      ),
    );

    const normaliseStructure = (entries: string[]) =>
      entries
        .map(decode)
        .map((e) =>
          e.startsWith("h4:") && faqQuestions.has(e.slice(3))
            ? `h3:${e.slice(3)}`
            : e,
        )
        .filter((e) => !calloutTexts.has(e));

    it("keeps the same semantic structure and visible text", async () => {
      const { capture } = await renderArticle(slug);
      expect(normaliseStructure(capture.structure)).toEqual(
        normaliseStructure(fixture.structure),
      );
      expect(capture.text).toBe(decode(fixture.text));
    });

    it("keeps the same SEO metadata", async () => {
      const { metadata } = await renderArticle(slug);
      const og = metadata.openGraph as Record<string, unknown>;
      expect(metadata.title).toBe(fixture.metadata.title);
      expect(metadata.description).toBe(fixture.metadata.description);
      expect(og.title).toBe(fixture.metadata.ogTitle);
      expect(og.description).toBe(fixture.metadata.ogDescription);
      expect(metadata.alternates?.canonical).toBe(fixture.metadata.canonical);
      if (fixture.metadata.publishedTime)
        expect(og.publishedTime).toBe(fixture.metadata.publishedTime);
      expect(og.authors).toEqual(fixture.metadata.authors ?? [SITE_NAME]);
    });

    it("keeps the card title shown on the /blog index", () => {
      // Titles recorded from the original lib/blog-posts.ts on main.
      expect(post.indexTitle ?? post.title).toBe(ORIGINAL_INDEX_TITLES[slug]);
    });

    it("keeps the JSON-LD content, on the canonical host", async () => {
      const { capture } = await renderArticle(slug);
      const graph = (capture.jsonLd as Fixture["jsonLd"])["@graph"];
      const old = fixture.jsonLd["@graph"];
      const byType = (g: Array<Record<string, unknown>>, t: string) =>
        g.find((n) => n["@type"] === t)!;

      const article = byType(graph, "Article");
      const oldArticle = byType(old, "Article");
      expect(article.headline).toBe(oldArticle.headline);
      if (oldArticle.description)
        expect(article.description).toBe(oldArticle.description);
      expect(article.datePublished).toBe(oldArticle.datePublished);
      expect(article.dateModified).toBe(oldArticle.dateModified);
      expect((article.publisher as { logo: { url: string } }).logo.url).toBe(
        BLOG_LOGO_URL,
      );

      const crumbs = byType(graph, "BreadcrumbList").itemListElement as Array<{
        name: string;
        item: string;
      }>;
      const oldCrumbs = byType(old, "BreadcrumbList").itemListElement as Array<{
        name: string;
      }>;
      expect(crumbs.map((c) => c.name)).toEqual(oldCrumbs.map((c) => c.name));
      expect(crumbs[2].item).toBe(`${SITE_URL}/blog/${slug}`);

      const qa = (g: Array<Record<string, unknown>>) =>
        (
          byType(g, "FAQPage").mainEntity as Array<{
            name: string;
            acceptedAnswer: { text: string };
          }>
        ).map((q) => [decode(q.name), decode(q.acceptedAnswer.text)]);
      expect(qa(graph)).toEqual(qa(old));

      const serialized = JSON.stringify(capture.jsonLd);
      expect(serialized).not.toContain("sydbioedilizia.it");
      expect(serialized).not.toMatch(/&(apos|quot|amp);/);
    });
  },
);
