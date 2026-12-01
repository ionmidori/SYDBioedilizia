import { adminKpisSchema, gdprStatusSchema, kpiRangeSchema } from '../admin-content';

const LEGACY_KPIS = {
  by_status: { pending_review: 2, in_review: 1, approved: 3, sent: 1, draft: 4, rejected: 0 },
  pending_value: 15000,
  pending_truncated: false,
  weekly_approvals: [{ week_start: '2026-11-23', approvals: 2 }],
  recent_approvals: [
    {
      project_id: 'p1',
      quote_number: 'PRV-2026-0001',
      client_display_name: 'Mario Rossi',
      grand_total: 8500,
      approved_at: '2026-11-28T10:00:00Z',
    },
  ],
  testimonials: { pending: 1, approved: 5, rejected: 0 },
  generated_at: '2026-11-30T08:00:00Z',
};

const LEGACY_GDPR = {
  phases: [{ phase: 1, months_inactive: 12, action: 'Email di avviso inattività' }],
  scheduler_secret_configured: true,
};

describe('admin-content Golden Sync schemas', () => {
  it('parses legacy KPI payloads with safe defaults for all v2 fields', () => {
    const parsed = adminKpisSchema.parse(LEGACY_KPIS);

    expect(parsed.range).toBe('30d');
    expect(parsed.approved_value).toBe(0);
    expect(parsed.median_response_hours).toBeNull();
    expect(parsed.conversion_rate).toBeNull();
    expect(parsed.sla_breaches_48h).toBe(0);
    expect(parsed.period_truncated).toBe(false);
    expect(parsed.funnel).toEqual({ drafts: 0, submitted: 0, approved: 0, sent: 0, rejected: 0 });
    expect(parsed.series).toEqual([]);
    expect(parsed.room_distribution).toEqual([]);
    expect(parsed.media_activity).toEqual({ photos: 0, renders: 0, videos: 0, links: 0 });
    expect(parsed.priority_queue).toEqual([]);
    expect(parsed.delivery_issues_count).toBe(0);
    expect(parsed.gdpr_health).toEqual({
      incomplete_erasure_jobs: 0,
      last_lifecycle_run_at: null,
      last_lifecycle_status: null,
    });
  });

  it('parses full v2 KPI payload and validates kpiRangeSchema', () => {
    expect(kpiRangeSchema.parse('7d')).toBe('7d');
    expect(() => kpiRangeSchema.parse('1y')).toThrow();

    const parsed = adminKpisSchema.parse({
      ...LEGACY_KPIS,
      range: '7d',
      approved_value: 24500.5,
      median_response_hours: 18.4,
      conversion_rate: 75.0,
      sla_breaches_48h: 1,
      period_truncated: true,
      funnel: { drafts: 4, submitted: 8, approved: 5, sent: 4, rejected: 1 },
      series: [
        {
          bucket_start: '2026-11-24',
          label: '24 Nov',
          submitted_count: 3,
          approved_count: 2,
          approved_value: 14500.5,
        },
      ],
      room_distribution: [{ room_type: 'Bagno', count: 5 }],
      media_activity: { photos: 12, renders: 4, videos: 1, links: 2 },
      priority_queue: [
        {
          project_id: 'p2',
          quote_number: 'PRV-2026-0002',
          client_display_name: 'Lucia Bianchi',
          status: 'pending_review',
          grand_total: 9200,
          age_hours: 51.2,
          sla_breached: true,
          has_followup: true,
          locked_by: 'admin-a',
          room_summary: 'Bagno, Cucina',
        },
      ],
      delivery_issues_count: 1,
      gdpr_health: {
        incomplete_erasure_jobs: 2,
        last_lifecycle_run_at: '2026-11-30T03:00:00Z',
        last_lifecycle_status: 'ok',
      },
    });

    expect(parsed.range).toBe('7d');
    expect(parsed.sla_breaches_48h).toBe(1);
    expect(parsed.priority_queue[0]?.sla_breached).toBe(true);
    expect(parsed.gdpr_health.incomplete_erasure_jobs).toBe(2);
  });

  it('parses legacy and full GDPR status payloads with safe defaults', () => {
    const legacy = gdprStatusSchema.parse(LEGACY_GDPR);
    expect(legacy.erasure_jobs).toEqual({ running: 0, failed: 0, completed: 0 });
    expect(legacy.last_run).toBeNull();

    const full = gdprStatusSchema.parse({
      ...LEGACY_GDPR,
      erasure_jobs: { running: 1, failed: 2, completed: 9 },
      last_run: {
        ran_at: '2026-11-30T03:00:00Z',
        status: 'partial_errors',
        warned: 3,
        disabled: 1,
        anonymized: 0,
        errors_count: 1,
        retention: {
          orphans_applied: false,
          guest_sessions: 4,
          expired_holds: 0,
          orphans: 12,
          orphans_kept: 1,
          made_permanent: 0,
          truncated: false,
        },
      },
    });
    expect(full.erasure_jobs.failed).toBe(2);
    expect(full.last_run?.errors_count).toBe(1);
    expect(full.last_run?.retention?.guest_sessions).toBe(4);
  });
});
