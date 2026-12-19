import { backendOrigin } from "@/lib/backend-origin";
import { authFetch } from "@/lib/auth-fetch";

export interface MilestoneSweepCohortResult {
  slug: string;
  title: string;
  dates: string;
  start_date: string;
  days_until: number;
  milestone: "T-60" | "T-30" | "T-14" | "T-7";
  active_guests: number;
  staged_count: number;
}

export interface MilestoneSweepResponse {
  success: boolean;
  date: string;
  dry_run: boolean;
  matched_cohorts: MilestoneSweepCohortResult[];
  staged_count: number;
  skipped_duplicates: number;
  staged_drafts: Array<{
    cohort_slug: string;
    milestone: string;
    days_until: number;
    trip_id: string;
    guest_name: string;
    recipient_email: string;
    missing_items: string[];
  }>;
}

/**
 * Triggers the T-60 / T-30 / T-14 / T-7 pre-departure milestone sweep.
 * Idempotently stages missing-item reminder drafts in /portal/drafts without sending autonomously.
 */
export async function triggerPreDepartureMilestoneSweep(options?: {
  dry_run?: boolean;
  target_slug?: string;
  reference_date?: string;
}): Promise<MilestoneSweepResponse> {
  const res = await authFetch(`${backendOrigin()}/api/v1/sidecar/crm/run-milestone-sweep`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options || { dry_run: false }),
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Failed to run milestone sweep.");
  }
  return res.json();
}
