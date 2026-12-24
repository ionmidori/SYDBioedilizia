import { BLOG_POSTS } from "@/lib/blog";
import type { BlogBlock } from "@/lib/blog/types";

/**
 * Tax figures in the articles (Agenzia delle Entrate guides, 2026): 50% only for the owner's
 * main home and 36% otherwise, for the Ecobonus too; no deduction for fossil-fuel boilers.
 * No rate for 2027 until the budget law is published. Same rules as the chat knowledge
 * (`backend_python/tests/unit/test_normative_knowledge.py`).
 */

const blockTexts = (block: BlogBlock): string[] => {
  switch (block.type) {
    case "ul":
    case "takeaways":
      return block.items;
    case "keyPoints":
      return block.items.map((i) => `${i.title}: ${i.text}`);
    case "callout":
      return [`${block.title ?? ""} ${block.text}`];
    default:
      return [block.text];
  }
};

const TEXTS = BLOG_POSTS.flatMap((post) =>
  [
    post.title,
    post.subtitle,
    post.excerpt,
    ...Object.values(post.seo),
    ...post.body.flatMap(blockTexts),
    ...(post.faq ?? []).map((f) => `${f.question} ${f.answer}`),
  ].map((text) => `${post.slug}: ${text}`),
);
const TAX_TEXTS = TEXTS.filter((t) => /detra|bonus/i.test(t));

describe("tax figures in the blog", () => {
  it("reads the tax texts of the articles", () => {
    expect(TAX_TEXTS.length).toBeGreaterThan(10);
  });

  it("never gives the old 65% Ecobonus", () => {
    expect(TEXTS.filter((t) => /65\s?%/.test(t))).toEqual([]);
  });

  it("gives the 50% together with its limit", () => {
    const bare = TAX_TEXTS.filter(
      (t) => /50\s?%/.test(t) && !/36\s?%|fino al 50\s?%/.test(t),
    );
    expect(bare).toEqual([]);
  });

  it("names boilers only to say that they are not deductible", () => {
    const wrong = TEXTS.filter(
      (t) => /caldai/i.test(t) && !/caldaie[^.]*non sono più detraibili/.test(t),
    );
    expect(wrong).toEqual([]);
  });

  it("gives no rate for 2027", () => {
    expect(TEXTS.filter((t) => /2027[^.]*\d\s?%/.test(t))).toEqual([]);
  });
});
