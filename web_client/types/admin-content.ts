/**
 * Admin console content API — portfolio, testimonials, KPIs, GDPR.
 * Golden Sync with backend_python/src/schemas/admin_content.py (Phase 128, Fase 6.1b).
 *
 * IMPORTANT: Any change to the Pydantic models MUST be reflected here (1:1 parity).
 */
import { z } from 'zod';

// ── Portfolio ────────────────────────────────────────────────────────────────

export const PORTFOLIO_CATEGORIES = [
  'Soggiorno',
  'Cucina',
  'Bagno',
  'Camera da letto',
  'Ufficio',
  'Intero Appartamento',
  'Esterni',
  'Altro',
] as const;
export const portfolioCategorySchema = z.enum(PORTFOLIO_CATEGORIES);

export const portfolioStatsSchema = z
  .object({
    area: z.string().max(40).default(''),
    duration: z.string().max(40).default(''),
    budget: z.string().max(40).default(''),
  })
  .strict();
export type PortfolioStats = z.infer<typeof portfolioStatsSchema>;

export const portfolioWriteSchema = z
  .object({
    title: z.string().trim().min(1).max(120),
    category: portfolioCategorySchema,
    location: z.string().trim().min(1).max(120),
    description: z.string().trim().max(2000).default(''),
    stats: portfolioStatsSchema.default({ area: '', duration: '', budget: '' }),
    image_url: z.string().min(1).max(1000),
    active: z.boolean().default(true),
  })
  .strict();
export type PortfolioWrite = z.infer<typeof portfolioWriteSchema>;

export const portfolioPatchSchema = z
  .object({
    title: z.string().trim().min(1).max(120),
    category: portfolioCategorySchema,
    location: z.string().trim().min(1).max(120),
    description: z.string().trim().max(2000),
    stats: portfolioStatsSchema,
    image_url: z.string().min(1).max(1000),
    active: z.boolean(),
    order: z.number().int().min(1).max(10_000),
  })
  .partial()
  .strict()
  .refine((patch) => Object.keys(patch).length > 0, { message: 'Nessuna modifica da salvare' });
export type PortfolioPatch = z.infer<typeof portfolioPatchSchema>;

export const portfolioProjectSchema = z.object({
  id: z.string(),
  title: z.string(),
  category: z.string(),
  location: z.string(),
  description: z.string().default(''),
  stats: portfolioStatsSchema.default({ area: '', duration: '', budget: '' }),
  image_url: z.string().nullable().optional(),
  active: z.boolean().default(true),
  order: z.number().default(0),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
});
export type PortfolioProject = z.infer<typeof portfolioProjectSchema>;

export const portfolioImageUploadedSchema = z.object({
  image_url: z.string(),
  width: z.number(),
  height: z.number(),
  size_bytes: z.number(),
});
export type PortfolioImageUploaded = z.infer<typeof portfolioImageUploadedSchema>;

export const portfolioListSchema = z.object({
  items: z.array(portfolioProjectSchema),
  visible: z.number(),
});
export type PortfolioList = z.infer<typeof portfolioListSchema>;

// ── Testimonials ─────────────────────────────────────────────────────────────

export const testimonialStatusSchema = z.enum(['pending', 'approved', 'rejected']);
export type TestimonialStatus = z.infer<typeof testimonialStatusSchema>;

export const adminTestimonialSchema = z.object({
  id: z.string(),
  name: z.string(),
  location: z.string().default(''),
  text: z.string(),
  rating: z.number().default(5),
  status: testimonialStatusSchema,
  admin_notes: z.string().nullable().optional(),
  created_at: z.string().nullable().optional(),
  reviewed_at: z.string().nullable().optional(),
});
export type AdminTestimonial = z.infer<typeof adminTestimonialSchema>;

export const testimonialStatsSchema = z.object({
  pending: z.number().default(0),
  approved: z.number().default(0),
  rejected: z.number().default(0),
});
export type TestimonialStats = z.infer<typeof testimonialStatsSchema>;

export const testimonialListSchema = z.object({
  items: z.array(adminTestimonialSchema),
  stats: testimonialStatsSchema,
});
export type TestimonialList = z.infer<typeof testimonialListSchema>;

export const moderateBodySchema = z
  .object({
    decision: z.enum(['approve', 'reject']),
    notes: z.string().max(500).nullable().optional(),
  })
  .strict();
export type ModerateBody = z.infer<typeof moderateBodySchema>;

export const moderateResponseSchema = z.object({
  id: z.string(),
  status: testimonialStatusSchema,
  stats: testimonialStatsSchema,
});
export type ModerateResponse = z.infer<typeof moderateResponseSchema>;

// ── KPIs ─────────────────────────────────────────────────────────────────────

export const KPI_RANGES = ['7d', '30d', '90d', 'all'] as const;
export const kpiRangeSchema = z.enum(KPI_RANGES);
export type KpiRange = z.infer<typeof kpiRangeSchema>;

export const recentApprovalSchema = z.object({
  project_id: z.string(),
  quote_number: z.string().nullable().optional(),
  client_display_name: z.string().nullable().optional(),
  grand_total: z.number().default(0),
  approved_at: z.string().nullable().optional(),
});
export type RecentApproval = z.infer<typeof recentApprovalSchema>;

export const weeklyApprovalsSchema = z.object({
  week_start: z.string(),
  approvals: z.number(),
});
export type WeeklyApprovals = z.infer<typeof weeklyApprovalsSchema>;

export const kpiSeriesPointSchema = z.object({
  bucket_start: z.string(),
  label: z.string(),
  submitted_count: z.number().default(0),
  approved_count: z.number().default(0),
  approved_value: z.number().default(0),
});
export type KpiSeriesPoint = z.infer<typeof kpiSeriesPointSchema>;

export const quoteFunnelSchema = z.object({
  drafts: z.number().default(0),
  submitted: z.number().default(0),
  approved: z.number().default(0),
  sent: z.number().default(0),
  rejected: z.number().default(0),
});
export type QuoteFunnel = z.infer<typeof quoteFunnelSchema>;

export const roomDistributionItemSchema = z.object({
  room_type: z.string(),
  count: z.number(),
});
export type RoomDistributionItem = z.infer<typeof roomDistributionItemSchema>;

export const mediaActivitySchema = z.object({
  photos: z.number().default(0),
  renders: z.number().default(0),
  videos: z.number().default(0),
  links: z.number().default(0),
});
export type MediaActivity = z.infer<typeof mediaActivitySchema>;

export const priorityQueueItemSchema = z.object({
  project_id: z.string(),
  quote_number: z.string().nullable().optional(),
  client_display_name: z.string().nullable().optional(),
  status: z.string(),
  grand_total: z.number().default(0),
  age_hours: z.number().default(0),
  sla_breached: z.boolean().default(false),
  has_followup: z.boolean().default(false),
  locked_by: z.string().nullable().optional(),
  room_summary: z.string().default(''),
});
export type PriorityQueueItem = z.infer<typeof priorityQueueItemSchema>;

export const gdprHealthSchema = z.object({
  incomplete_erasure_jobs: z.number().default(0),
  last_lifecycle_run_at: z.string().nullable().default(null),
  last_lifecycle_status: z.string().nullable().default(null),
});
export type GdprHealth = z.infer<typeof gdprHealthSchema>;

export const adminKpisSchema = z.object({
  by_status: z.record(z.string(), z.number()),
  pending_value: z.number(),
  pending_truncated: z.boolean().default(false),
  weekly_approvals: z.array(weeklyApprovalsSchema),
  recent_approvals: z.array(recentApprovalSchema),
  testimonials: testimonialStatsSchema,
  generated_at: z.string(),
  range: kpiRangeSchema.default('30d'),
  approved_value: z.number().default(0),
  median_response_hours: z.number().nullable().default(null),
  conversion_rate: z.number().nullable().default(null),
  sla_breaches_48h: z.number().default(0),
  period_truncated: z.boolean().default(false),
  funnel: quoteFunnelSchema.default({ drafts: 0, submitted: 0, approved: 0, sent: 0, rejected: 0 }),
  series: z.array(kpiSeriesPointSchema).default([]),
  room_distribution: z.array(roomDistributionItemSchema).default([]),
  media_activity: mediaActivitySchema.default({ photos: 0, renders: 0, videos: 0, links: 0 }),
  priority_queue: z.array(priorityQueueItemSchema).default([]),
  delivery_issues_count: z.number().default(0),
  gdpr_health: gdprHealthSchema.default({
    incomplete_erasure_jobs: 0,
    last_lifecycle_run_at: null,
    last_lifecycle_status: null,
  }),
});
export type AdminKpis = z.infer<typeof adminKpisSchema>;

// ── GDPR ─────────────────────────────────────────────────────────────────────

export const gdprPhaseSchema = z.object({
  phase: z.number(),
  months_inactive: z.number(),
  action: z.string(),
});

/** What the retention phase erased. With `orphans_applied` false the orphan purge is off and `orphans` is what it would erase. */
export const retentionSummarySchema = z.object({
  orphans_applied: z.boolean(),
  guest_sessions: z.number(),
  expired_holds: z.number(),
  orphans: z.number(),
  orphans_kept: z.number(),
  made_permanent: z.number(),
  truncated: z.boolean(),
});
export type RetentionSummary = z.infer<typeof retentionSummarySchema>;

export const gdprErasureCountsSchema = z.object({
  running: z.number().default(0),
  failed: z.number().default(0),
  completed: z.number().default(0),
});
export type GdprErasureCounts = z.infer<typeof gdprErasureCountsSchema>;

export const gdprLastRunSchema = z.object({
  ran_at: z.string(),
  status: z.string(),
  warned: z.number().default(0),
  disabled: z.number().default(0),
  anonymized: z.number().default(0),
  errors_count: z.number().default(0),
  retention: retentionSummarySchema.nullable().default(null),
});
export type GdprLastRun = z.infer<typeof gdprLastRunSchema>;

export const gdprStatusSchema = z.object({
  phases: z.array(gdprPhaseSchema),
  scheduler_secret_configured: z.boolean(),
  erasure_jobs: gdprErasureCountsSchema.default({ running: 0, failed: 0, completed: 0 }),
  last_run: gdprLastRunSchema.nullable().default(null),
});
export type GdprStatus = z.infer<typeof gdprStatusSchema>;

export const gdprRunResultSchema = z.object({
  status: z.string(),
  warned: z.number(),
  disabled: z.number(),
  anonymized: z.number(),
  errors: z.array(z.string()),
  // null: the retention phase did not run. Absent (a backend older than this
  // frontend, e.g. while a release rolls out) means the same.
  retention: retentionSummarySchema.nullable().default(null),
});
export type GdprRunResult = z.infer<typeof gdprRunResultSchema>;
