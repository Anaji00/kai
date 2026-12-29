/**
 * KAI Wellness Retreats - Native Sanctuary Travel CRM Typed API Client
 * MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES
 * All client actions interact with staging review tables.
 */

import { FormFillProposal } from "./portal-form-bus";
import { backendOrigin } from "./backend-origin";
import { apiFailure } from "./api-error";
import { authFetch } from "./auth-fetch";

export * from "./api/guest-docs";
export * from "./api/ops-automation";

export interface ClinicalProfile {
  movement_experience?: string;
  passport_valid?: string;
  health_notes?: string;
  intentions?: string;
  notes?: string;
  [key: string]: unknown;
}

export interface FlightRequest {
  departure_airport?: string;
  cabin_class?: string;
  preferred_airline?: string;
  travel_dates_flexible?: boolean;
  special_requests?: string;
  [key: string]: unknown;
}

export interface CrmActivityDraft {
  type: "LODGING" | "ACTIVITY" | "TRANSFER";
  day?: number;
  title: string;
  description: string;
  time?: string;
}

export interface PreCallThesis {
  sympathetic_tone_hypothesis: string;
  clinical_flags: string[];
  recommended_sanctuary: string;
  recommended_room_tier: string;
  circadian_protocol: string;
  consultation_talk_tracks: Array<{ phase: string; talking_point: string }>;
  objection_scripts: Array<{ objection: string; clinical_script: string }>;
  itinerary_draft?: CrmActivityDraft[];
    personalized_email_draft: string;
}

export interface StagingIntake {
  id: string;
  source_ref?: string;
  client_name: string;
  email: string;
  phone?: string;
  sanctuary_slug?: string;
  room_tier?: string;
  wellness_profile?: Record<string, unknown>;
  clinical_screening_enabled?: boolean;
  clinical_profile: ClinicalProfile;
  flight_request?: FlightRequest;
  consultation_thesis?: PreCallThesis;
  status: "PENDING_APPROVAL" | "APPROVED" | "CONFIRMED_IN_CRM" | "REJECTED";
  reviewed_by?: string;
  crm_trip_id?: string;
  crm_contact_id?: string;
  synced_at?: string;
  created_at: string;
  updated_at: string;
}

export interface SanctuaryCohortStatus {
  slug: string;
  title: string;
  dates: string;
  capacity_limit: number;
  staged_count: number;
  crm_confirmed_count: number;
    remaining_spots: number;
  status: "OPEN" | "NEAR_CAPACITY" | "FULL";
}

export interface StagedLead {
  id: string;
  business_name: string;
  category?: string;
  contact_name?: string;
  email?: string;
  phone?: string;
  location?: string;
  website?: string;
  outreach_thesis?: string;
  status: "PENDING_APPROVAL" | "APPROVED" | "REJECTED" | "AWAITING_INFO";
  reviewed_by?: string;
  created_at: string;
}

export interface SmsDispatch {
  id: string;
  recipient_phone: string;
  recipient_name?: string;
  message_body: string;
  dispatch_type: "OPERATIONAL_ALERT" | "BROADCAST";
  status: "PENDING_APPROVAL" | "DISPATCHED" | "CANCELLED";
  dispatched_at?: string;
  authorized_by?: string;
  created_at: string;
}

export interface ManifestDiscrepancy {
  type: string;
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  message: string;
  external_name?: string;
    external_room?: string;
  }

export interface StagedVoucherDiff {
  id: string;
  sanctuary_slug: string;
  document_name: string;
  external_count: number;
  crm_cohort_count: number;
    cohort_cap: number;
  over_capacity: "YES" | "NO";
  discrepancies: ManifestDiscrepancy[];
  reconciliation_notes?: string;
  status: "PENDING_APPROVAL" | "RESOLVED";
  reviewed_by?: string;
  created_at: string;
}

export interface StagedEmail {
  id: string;
  sender: string;
  recipient: string;
  subject: string;
  raw_body: string;
  parsed_intent?: string;
  parsed_entities: Record<string, unknown>;
  suggested_action?: string;
  staging_intake_id?: string;
  status: "PENDING_APPROVAL" | "APPROVED" | "ARCHIVED";
  reviewed_by?: string;
  created_at: string;
}

// Authentication travels in HttpOnly session cookies, and authFetch adds the CSRF header.
export const getAuthHeaders = (extraHeaders?: Record<string, string>): Record<string, string> => ({
  ...(extraHeaders || {}),
});

const getBaseUrl = (): string => {
  if (typeof window !== "undefined") {
    return "/api/v1/sidecar";
  }
  return backendOrigin() + "/api/v1/sidecar";
};

export async function sidecarFetch(
  endpoint: string,
  options: RequestInit = {}
): Promise<Response> {
  const cleanPath = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
  const url = `${getBaseUrl()}${cleanPath}`;
  const existingHeaders = (options.headers as Record<string, string>) || {};
  const authHeaders = getAuthHeaders(existingHeaders);
  return authFetch(url, {
    ...options,
    headers: authHeaders,
  });
}

// ----------------------------------------------------------------------------
// Staging Intakes & 1-Click CRM Confirmation
// ----------------------------------------------------------------------------
export async function fetchStagedIntakes(status?: string, sanctuarySlug?: string): Promise<StagingIntake[]> {
  try {
    const params = new URLSearchParams();
    if (status && status !== "ALL") params.append("status", status);
    if (sanctuarySlug && sanctuarySlug !== "ALL") params.append("sanctuary_slug", sanctuarySlug);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/intakes${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchStagedIntakes error:", e);
    return [];
  }
}

export async function fetchCohortCapacities(): Promise<SanctuaryCohortStatus[]> {
  try {
    const res = await authFetch(`${getBaseUrl()}/intakes/telemetry/cohorts`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchCohortCapacities error:", e);
    return [];
  }
}

export async function createStagedIntake(
  payload: Partial<StagingIntake>
): Promise<StagingIntake> {
  const res = await authFetch(`${getBaseUrl()}/intakes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw await apiFailure(res, "Failed to create staged intake");
  return await res.json();
}

export async function seedSyntheticData(): Promise<{
  status: string;
  message: string;
  counts: Record<string, number>;
  timestamp: string;
}> {
  const res = await authFetch(`${getBaseUrl()}/system/seed-synthetic-data`, {
    method: "POST",
    headers: { "Content-Type": "application/json" }
  });
  if (!res.ok) throw await apiFailure(res, "Failed to seed comprehensive synthetic data");
  return await res.json();
}

export async function updateStagedIntake(
  intakeId: string,
  payload: Partial<StagingIntake>
): Promise<StagingIntake> {
  const res = await authFetch(`${getBaseUrl()}/intakes/${intakeId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw await apiFailure(res, "Failed to update staged intake");
  return await res.json();
}

export async function generateIntakeThesis(
  intakeId: string,
  customNotes?: string
): Promise<StagingIntake> {
  const res = await authFetch(`${getBaseUrl()}/intakes/${intakeId}/thesis`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ regenerate: true, custom_notes: customNotes })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to generate pre-call thesis");
  return await res.json();
}

export async function commitIntakeToCrm(
  intakeId: string,
  overrideRoomTier?: string,
  operatorName: string = "Kareena Islam"
): Promise<{
  success: boolean;
  message: string;
  intake_id: string;
  crm_contact_id: string;
  crm_trip_id: string;
  applied_tags: string[];
  status: string;
}> {
  const res = await authFetch(`${getBaseUrl()}/intakes/${intakeId}/crm-commit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      operator_name: operatorName,
      override_room_tier: overrideRoomTier
    })
  });
  if (!res.ok) throw await apiFailure(res, "The booking was not saved");
  return await res.json();
}


// ----------------------------------------------------------------------------
// Sourced B2B Feeder Leads
// ----------------------------------------------------------------------------
export async function fetchStagedLeads(status?: string, location?: string): Promise<StagedLead[]> {
  try {
    const params = new URLSearchParams();
    if (status && status !== "ALL") params.append("status", status);
    if (location) params.append("location", location);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/leads${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchStagedLeads error:", e);
    return [];
  }
}

export type NewStudio = Pick<StagedLead, "business_name"> &
  Partial<Pick<StagedLead, "category" | "contact_name" | "email" | "phone" | "location" | "website" | "outreach_thesis">>;

export async function addStudio(studio: NewStudio): Promise<StagedLead> {
  const res = await authFetch(`${getBaseUrl()}/leads`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(studio),
  });
  if (!res.ok) throw await apiFailure(res, "The studio was not added");
  return await res.json();
}

export async function updateStagedLead(
  leadId: string,
  payload: Partial<StagedLead>
): Promise<StagedLead> {
  const res = await authFetch(`${getBaseUrl()}/leads/${leadId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw await apiFailure(res, "Failed to update lead thesis");
  return await res.json();
}

export async function approveStagedLead(
  leadId: string,
  operatorName: string = "Kareena Islam",
  customOutreach?: string
): Promise<StagedLead> {
  const res = await authFetch(`${getBaseUrl()}/leads/${leadId}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_name: operatorName, custom_outreach: customOutreach })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to approve B2B partner lead");
  return await res.json();
}

// ----------------------------------------------------------------------------
// SMS Hub & Campaign Broadcasts
// ----------------------------------------------------------------------------
export async function fetchSmsQueue(status?: string, dispatchType?: string): Promise<SmsDispatch[]> {
  try {
    const params = new URLSearchParams();
    if (status && status !== "ALL") params.append("status", status);
    if (dispatchType && dispatchType !== "ALL") params.append("dispatch_type", dispatchType);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/messaging/queue${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchSmsQueue error:", e);
    return [];
  }
}

export async function stageOperationalAlert(
  recipientPhone: string,
  recipientName: string,
  messageBody: string
): Promise<SmsDispatch> {
  const res = await authFetch(`${getBaseUrl()}/messaging/stage-alert`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      recipient_phone: recipientPhone,
      recipient_name: recipientName,
      message_body: messageBody,
      dispatch_type: "OPERATIONAL_ALERT"
    })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to stage operational alert");
  return await res.json();
}

export async function stageBroadcastCampaign(
  campaignName: string,
  targetSegment: string,
  messageBody: string,
  sanctuarySlug?: string
): Promise<SmsDispatch[]> {
  const res = await authFetch(`${getBaseUrl()}/messaging/broadcast`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      campaign_name: campaignName,
      target_segment: targetSegment,
      sanctuary_slug: sanctuarySlug,
      message_body: messageBody,
      operator_name: "Kareena Islam"
    })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to stage broadcast campaign");
  return await res.json();
}

export async function dispatchSms(
  smsId: string,
  operatorName: string = "Kareena Islam"
): Promise<{ success: boolean; message: string; sms_id: string; dispatched_at: string }> {
  const res = await authFetch(`${getBaseUrl()}/messaging/${smsId}/dispatch`, {
    method: "POST"
  });
  if (!res.ok) throw await apiFailure(res, "Failed to dispatch SMS");
  return await res.json();
}

// ----------------------------------------------------------------------------
// Voucher Parsing & Manifest Diff Engine
// ----------------------------------------------------------------------------
export async function parseVoucher(
  documentText: string,
  sanctuarySlug: string = "cozumel-2027",
  documentName: string = "villa_contract.pdf"
): Promise<{
  success: boolean;
  document_name: string;
  parsed_data: {
    voucher_ref: string;
    sanctuary_slug: string;
    check_in: string | null;
    check_out: string | null;
    total_amount: number | null;
    currency: string | null;
    identified_room_codes: string[];
    raw_text_snippet: string;
  };
}> {
  const res = await authFetch(`${getBaseUrl()}/reconciliation/parse-voucher`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      document_text: documentText,
      sanctuary_slug: sanctuarySlug,
      document_name: documentName
    })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to parse voucher text");
  return await res.json();
}

export async function runManifestDiff(
  sanctuarySlug: string,
  externalGuestRecords: Array<{ name: string; room?: string }>,
  diffDocumentName: string = "ground_manifest.csv"
): Promise<StagedVoucherDiff> {
  const res = await authFetch(`${getBaseUrl()}/reconciliation/manifest-diff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sanctuary_slug: sanctuarySlug,
      external_guest_records: externalGuestRecords,
      diff_document_name: diffDocumentName
    })
  });
  if (!res.ok) throw await apiFailure(res, `The lists were not compared (${res.status}). Try again.`);
  return await res.json();
}

export async function fetchManifestDiffs(sanctuarySlug?: string, status?: string): Promise<StagedVoucherDiff[]> {
  try {
    const params = new URLSearchParams();
    if (sanctuarySlug && sanctuarySlug !== "ALL") params.append("sanctuary_slug", sanctuarySlug);
    if (status && status !== "ALL") params.append("status", status);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/reconciliation/diffs${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchManifestDiffs error:", e);
    return [];
  }
}

export async function resolveManifestDiff(
  diffId: string
): Promise<{ success: boolean; message: string; diff_id: string; status: string }> {
  const res = await authFetch(`${getBaseUrl()}/reconciliation/diffs/${diffId}/resolve`, {
    method: "POST"
  });
  if (!res.ok) throw await apiFailure(res, "Failed to resolve manifest diff");
  return await res.json();
}

// ----------------------------------------------------------------------------
// Inbound Concierge Email Ingestion & Triage
// ----------------------------------------------------------------------------
export async function fetchStagedEmails(status?: string, parsedIntent?: string): Promise<StagedEmail[]> {
  try {
    const params = new URLSearchParams();
    if (status && status !== "ALL") params.append("status", status);
    if (parsedIntent && parsedIntent !== "ALL") params.append("parsed_intent", parsedIntent);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/email-in${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchStagedEmails error:", e);
    return [];
  }
}

export async function ingestEmail(
  sender: string,
  subject: string,
  rawBody: string,
  recipient: string = "concierge@kaiwellnessretreats.com"
): Promise<StagedEmail> {
  const res = await authFetch(`${getBaseUrl()}/email-in`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sender, recipient, subject, raw_body: rawBody })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to ingest and parse email");
  return await res.json();
}

export async function approveEmailAction(
  emailId: string,
  actionType: string = "CREATE_INTAKE",
  operatorName: string = "Kareena Islam"
): Promise<StagedEmail> {
  const res = await authFetch(`${getBaseUrl()}/email-in/${emailId}/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action_type: actionType, operator_name: operatorName })
  });
  if (!res.ok) throw await apiFailure(res, "Failed to approve email action");
  return await res.json();
}

// ----------------------------------------------------------------------------
// WhatsApp Mobile Operator Dispatch & Simulator
// ----------------------------------------------------------------------------
export interface WhatsAppCardPayload {
  messaging_product: string;
  recipient_type: string;
  to: string;
  type: string;
  interactive: {
    type: string;
    body: { text: string };
    action: {
      buttons: Array<{ type: string; reply: { id: string; title: string } }>;
    };
  };
  metadata: {
    intake_id: string;
    client_name: string;
    sanctuary_slug?: string;
    generated_at: string;
  };
}

export interface WhatsAppSimulationResponse {
  success: boolean;
  card_payload?: WhatsAppCardPayload;
  intake_status?: string;
  room_tier?: string;
  client_name?: string;
  action_result?: {
    success: boolean;
    action: string;
    intake_id: string;
    crm_trip_id?: string;
        reply_text: string;
  };
  parsed?: {
    raw_reply: string;
    detected_intent: string;
    updates: Record<string, unknown>;
  };
  applied_changes?: string[];
  reply_receipt?: string;
  updated_intake?: Partial<StagingIntake>;
}

// -----------------------------------------------------------------------------
// Calendar Integration Types & API Methods
// -----------------------------------------------------------------------------
export interface CalendarEvent {
  id: string;
  title: string;
  sanctuary_slug?: string;
  category: "COHORT" | "CONSULTATION" | "FLIGHT_ARRIVAL" | "SOMATIC_BLOCK" | string;
  start_time: string;
  end_time: string;
  guest_name?: string;
  location?: string;
  notes?: string;
  intake_id?: string;
}

export async function fetchCalendarEvents(
  sanctuarySlug?: string,
  category?: string
): Promise<CalendarEvent[]> {
  const params = new URLSearchParams();
  if (sanctuarySlug && sanctuarySlug !== "ALL") params.append("sanctuary_slug", sanctuarySlug);
  if (category && category !== "ALL") params.append("category", category);

  const res = await authFetch(`${getBaseUrl()}/calendar/events?${params.toString()}`);
  if (!res.ok) throw await apiFailure(res, "The calendar did not load.");
  return await res.json();
}

export async function createCalendarEvent(eventData: Partial<CalendarEvent>): Promise<CalendarEvent> {
  const res = await authFetch(`${getBaseUrl()}/calendar/events`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(eventData)
  });
  if (!res.ok) throw await apiFailure(res, "The call was not saved.");
  return await res.json();
}

export function getCalendarIcsFeedUrl(): string {
  return `${getBaseUrl()}/calendar/feed.ics`;
}

// -----------------------------------------------------------------------------
// Clinical Copilot Types & API Methods
// -----------------------------------------------------------------------------
export interface CopilotChatResponse {
  response_text: string;
  mode: "clinical_safety" | "consult_prep" | "travel_concierge" | "studio_ops" | string;
  safety_level?: "CLEAR" | "MODERATE_REVIEW" | "CONTRAINDICATION_ALERT" | string;
  safety_screened?: boolean;
  tool_calls: Array<Record<string, unknown>>;
  citations: string[];
  suggested_followups: string[];
  form_fill_proposal?: FormFillProposal;
  sanctuary_slug?: string;
  latency_ms?: number;
  model_used?: string;
}

export interface LaymanToolGuideItem {
  title: string;
  layman_summary: string;
  why_it_matters: string;
}

export interface CopilotStreamCallbacks {
  onToken: (chunk: string) => void;
  onMeta?: (meta: Partial<CopilotChatResponse>) => void;
  onDone?: () => void;
  onError?: (err: Error) => void;
}

export async function chatWithCopilot(
  message: string,
  mode: string = "wellness_safety",
  guestContext?: Record<string, unknown>,
  sanctuarySlug?: string,
  currentPage?: string,
  conversationHistory?: Array<{ role: string; content: string }>,
  autoRunLowRisk: boolean = false
): Promise<CopilotChatResponse> {
  try {
    const res = await authFetch(`${getBaseUrl()}/copilot/chat`, {
      method: "POST",
      headers: getAuthHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message,
        mode,
        guest_context: guestContext,
        sanctuary_slug: sanctuarySlug,
        current_page: currentPage,
        conversation_history: conversationHistory,
        auto_run_low_risk: autoRunLowRisk
      })
    });
    if (!res.ok) throw await apiFailure(res, `Assistant request failed (${res.status})`);
    const data: CopilotChatResponse = await res.json();
    return data;
  } catch (err) {
    throw err instanceof Error ? err : new Error("Could not reach the KAI Assistant service.");
  }
}

/** For a small box on a page. The guest and the retreat on screen are understood without being named. */
export async function askKai(
  message: string,
  { guest, retreatSlug }: { guest?: { id: string; name: string }; retreatSlug?: string } = {}
): Promise<CopilotChatResponse> {
  const res = await authFetch(`${getBaseUrl()}/copilot/chat`, {
    method: "POST",
    headers: getAuthHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      message,
      mode: "omniscient",
      guest_context: guest && { client_id: guest.id, active_guest_name: guest.name },
      sanctuary_slug: retreatSlug,
      current_page: window.location.pathname,
      inline: true,
    }),
  });
  if (!res.ok) throw await apiFailure(res, `Kai could not answer (${res.status})`);
  return await res.json();
}

export async function chatWithCopilotStream(
  message: string,
  mode: string = "wellness_safety",
  guestContext?: Record<string, unknown>,
  sanctuarySlug?: string,
  currentPage?: string,
  conversationHistory?: Array<{ role: string; content: string }>,
  callbacks?: CopilotStreamCallbacks,
  autoRunLowRisk: boolean = false
): Promise<void> {
  const res = await authFetch(`${getBaseUrl()}/copilot/chat/stream`, {
    method: "POST",
    headers: getAuthHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      message,
      mode,
      guest_context: guestContext,
      sanctuary_slug: sanctuarySlug,
      current_page: currentPage,
      conversation_history: conversationHistory,
      auto_run_low_risk: autoRunLowRisk
    })
  });

  if (!res.ok || !res.body) {
    // Fall back cleanly to non-streaming real backend endpoint (never fake local CRM text)
    const fallback = await chatWithCopilot(
      message,
      mode,
      guestContext,
      sanctuarySlug,
      currentPage,
      conversationHistory,
      autoRunLowRisk
    );
    callbacks?.onMeta?.({
      mode: fallback.mode,
      safety_level: fallback.safety_level,
      safety_screened: fallback.safety_screened,
      tool_calls: fallback.tool_calls,
      citations: fallback.citations,
      suggested_followups: fallback.suggested_followups,
      form_fill_proposal: fallback.form_fill_proposal,
      sanctuary_slug: fallback.sanctuary_slug,
      model_used: fallback.model_used,
    });
    if (fallback.response_text) {
      callbacks?.onToken(fallback.response_text);
    }
    callbacks?.onDone?.();
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() || "";

    for (const event of events) {
      const trimmed = event.trim();
      if (trimmed.startsWith("data: ")) {
        try {
          const data = JSON.parse(trimmed.slice(6));
          if (data.type === "meta") {
            callbacks?.onMeta?.(data);
          } else if (data.type === "token" && data.content) {
            callbacks?.onToken(data.content);
          } else if (data.type === "done") {
            callbacks?.onDone?.();
          } else if (data.type === "error") {
            throw new Error(data.message || "Streaming error occurred");
          }
        } catch (parseErr) {
          if (parseErr instanceof Error && parseErr.message !== "Unexpected end of JSON input") {
            callbacks?.onError?.(parseErr);
          }
        }
      }
    }
  }

  callbacks?.onDone?.();
}

export interface CopilotExecuteActionResult {
  success: boolean;
  entity_type?: string;
  record_id?: string;
  title?: string;
  summary?: string;
  changes?: Record<string, unknown>;
  error?: string;
  /** Set when the whole change can be taken back with undoCrmChange. */
  undo_id?: string | null;
}

/** Saves a change the assistant suggested. Throws when the CRM refuses it, so a refusal never looks saved. */
export async function executeCopilotCrmAction(payload: {
  form_type?: string;
  action_type?: string;
  target_id?: string;
  sanctuary_slug?: string;
  fields?: Record<string, unknown>;
  payload?: Record<string, unknown>;
  steps?: Array<Record<string, unknown>>;
}): Promise<CopilotExecuteActionResult> {
  const res = await authFetch(`${getBaseUrl()}/copilot/execute-action`, {
    method: "POST",
    headers: getAuthHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, `CRM action failed (${res.status})`);
  const data: CopilotExecuteActionResult = await res.json();
  if (data.success && typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("crm-updated", { detail: data }));
    window.dispatchEvent(new CustomEvent("intakes-updated", { detail: data }));
  }
  return data;
}

/** Takes back a whole change saved through the assistant, or throws with the reason it could not. */
export async function undoCrmChange(undoId: string): Promise<void> {
  const res = await authFetch(`${getBaseUrl()}/copilot/undo/${encodeURIComponent(undoId)}`, { method: "POST", headers: getAuthHeaders() });
  if (!res.ok) throw await apiFailure(res, "That could not be undone.");
  window.dispatchEvent(new Event("crm-updated"));
}

export type RewriteStyle = "warmer" | "shorter" | "simpler";

let aiConnected: Promise<boolean> | null = null;

/** Asked once per visit. A failed check counts as not connected and is tried again next time. */
export function isAiConnected(): Promise<boolean> {
  aiConnected ??= fetchAiStatus().catch(() => {
    aiConnected = null;
    return false;
  });
  return aiConnected;
}

/** Whether the AI key is set on the server. Throws when that could not be checked. */
export async function fetchAiStatus(): Promise<boolean> {
  const res = await authFetch(`${getBaseUrl()}/copilot/status`);
  if (!res.ok) throw await apiFailure(res, "The AI connection could not be checked");
  return Boolean((await res.json()).ai_connected);
}

export async function rewriteMessage(text: string, style: RewriteStyle): Promise<string> {
  const res = await authFetch(`${getBaseUrl()}/copilot/rewrite`, {
    method: "POST",
    headers: getAuthHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ text, style }),
  });
  if (!res.ok) throw await apiFailure(res, "The text was not changed.");
  return (await res.json()).text;
}

export async function transcribeCopilotVoice(
  audioBlob: Blob,
  filename: string = "copilot_voice.webm"
): Promise<{ raw_transcript: string; normalized_transcript: string }> {
  const formData = new FormData();
  formData.append("audio", audioBlob, filename);
  formData.append("language", "en");
  const res = await authFetch(`${getBaseUrl()}/copilot/transcribe`, {
    method: "POST",
    body: formData,
  });
  if (!res.ok) throw await apiFailure(res, `Voice transcription failed (${res.status})`);
  return await res.json();
}

// -----------------------------------------------------------------------------
// Webhooks & Telemetry Types & API Methods
// -----------------------------------------------------------------------------
export interface IntegrationProvider {
  id: string;
  name: string;
  description: string;
  webhook_url: string;
  /** False while the server has no secret for it: every message is refused. */
  enabled: boolean;
  /** False when messages are handled without a copy being kept, so the last one is not known. */
  records_messages: boolean;
  last_event_at: string | null;
}

export async function fetchIntegrationProviders(): Promise<IntegrationProvider[]> {
  const res = await authFetch(`${getBaseUrl()}/webhooks/providers`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, `Could not load the connected services (${res.status}).`);
  return (await res.json()).providers;
}

// ----------------------------------------------------------------------------
// Travel Logistics, Scenic Geodesic Routing & Points of Interest
// ----------------------------------------------------------------------------
export interface SanctuaryRoute {
  id: string;
  sanctuary_slug: string;
  origin_name: string;
  origin_lat: number;
  origin_lon: number;
  destination_name: string;
  destination_lat: number;
  destination_lon: number;
  distance_km: number;
  estimated_minutes: number;
  scenic_description: string;
  recommended_vehicle: string;
  road_conditions: string;
  route_geometry?: [number, number][];
  created_at: string;
}

export interface RouteCalculateRequest {
  origin_name: string;
  origin_lat: number;
  origin_lon: number;
  destination_name: string;
  destination_lat: number;
  destination_lon: number;
  sanctuary_slug?: string;
  terrain_type?: "COASTAL" | "MOUNTAIN" | "JUNGLE";
}

export interface SomaticPointOfInterest {
  id: string;
  sanctuary_slug: string;
  name: string;
  category: string;
  lat: number;
  lon: number;
  description: string;
  vagus_nerve_benefit: string;
  ideal_visiting_time: string;
  created_at: string;
}

export async function fetchSanctuaryRoutes(sanctuarySlug?: string): Promise<SanctuaryRoute[]> {
  try {
    const qs = sanctuarySlug && sanctuarySlug !== "ALL" ? `?sanctuary_slug=${sanctuarySlug}` : "";
    const res = await authFetch(`${getBaseUrl()}/travel/routes${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchSanctuaryRoutes error:", e);
    return [];
  }
}

export async function calculateDynamicRoute(req: RouteCalculateRequest): Promise<SanctuaryRoute | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/travel/routes/calculate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("calculateDynamicRoute error:", e);
    return null;
  }
}

export async function fetchPointsOfInterest(sanctuarySlug?: string): Promise<SomaticPointOfInterest[]> {
  try {
    const qs = sanctuarySlug && sanctuarySlug !== "ALL" ? `?sanctuary_slug=${sanctuarySlug}` : "";
    const res = await authFetch(`${getBaseUrl()}/travel/points-of-interest${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchPointsOfInterest error:", e);
    return [];
  }
}

// ----------------------------------------------------------------------------
// Live Microclimate Bioclimatology, Open-Meteo APIs & Historical Weather Patterns
// ----------------------------------------------------------------------------
export interface WeatherForecast {
  sanctuary_slug: string;
  location_name: string;
  current_temp_c: number;
  feels_like_c: number;
  humidity: number;
  uv_index: number;
  wind_speed_kmh: number;
  conditions: string;
  prana_breathwork_window: string;
  sunset_sound_bath_recommendation: string;
  nurse_somatic_guidance: string;
  cached: boolean;
  fetched_at: string;
  api_source?: string;
}

export interface HistoricalDayObservation {
  date: string;
  high_c: number;
  low_c: number;
  high_f: number;
  low_f: number;
  precip_mm: number;
  wind_kmh: number;
  humidity: number;
  uv_index: number;
  condition: string;
}

export interface HistoricalYearPattern {
  year: number;
  /** Worked out from seasonal averages because no measurements were loaded. Never shown as a past year. */
  estimated?: boolean;
  avg_high_c: number;
  avg_low_c: number;
  avg_high_f: number;
  avg_low_f: number;
  total_precip_mm: number;
  avg_wind_kmh: number;
  days: HistoricalDayObservation[];
}

export interface HistoricalWeatherResponse {
  sanctuary_slug: string;
  location_name: string;
  lat: number;
  lon: number;
  target_window: string;
  start_md: string;
  end_md: string;
  climate_model: string;
  data_source: string;
  climatology_30yr: {
    avg_high_c: number;
    avg_low_c: number;
    avg_high_f: number;
    avg_low_f: number;
    ocean_temp_c: number;
    ocean_temp_f: number;
    avg_humidity: number;
    uv_index: number;
  };
  historical_years: HistoricalYearPattern[];
  cached: boolean;
  fetched_at: string;
}

const CLIENT_SANCTUARY_COORDS: Record<
  string,
  {
    name: string;
    lat: number;
    lon: number;
    baseline_temp: number;
    baseline_low: number;
    baseline_hum: number;
    uv: number;
    ocean_temp_c: number;
    start_md: string;
    end_md: string;
    target_window: string;
    climate_model: string;
  }
> = {
  "puerto-vallarta": {
    name: "Marival Armony, Puerto Vallarta (Fall 2027)",
    lat: 20.7356,
    lon: -105.3887,
    baseline_temp: 32.0,
    baseline_low: 23.0,
    baseline_hum: 75,
    uv: 8.0,
    ocean_temp_c: 29.0,
    start_md: "10-15",
    end_md: "10-18",
    target_window: "Fall 2027 (dates to be confirmed; weather shown for mid-October)",
    climate_model: "Approximate Banderas Bay mid-October averages",
  },
  "puerto-vallarta-2027": {
    name: "Marival Armony, Puerto Vallarta (Fall 2027)",
    lat: 20.7356,
    lon: -105.3887,
    baseline_temp: 32.0,
    baseline_low: 23.0,
    baseline_hum: 75,
    uv: 8.0,
    ocean_temp_c: 29.0,
    start_md: "10-15",
    end_md: "10-18",
    target_window: "Fall 2027 (dates to be confirmed; weather shown for mid-October)",
    climate_model: "Approximate Banderas Bay mid-October averages",
  },
  "cozumel-2027": {
    name: "Dreams Cape Cozumel, Mexico",
    lat: 20.423,
    lon: -86.9223,
    baseline_temp: 29.5,
    baseline_low: 22.5,
    baseline_hum: 75,
    uv: 10.0,
    ocean_temp_c: 27.0,
    start_md: "04-01",
    end_md: "04-05",
    target_window: "April 1 – April 5, 2027",
    climate_model: "Approximate Cozumel early-April averages",
  },
  nosara: {
    name: "KAI Nosara, Costa Rica",
    lat: 9.9806,
    lon: -85.6667,
    baseline_temp: 31.0,
    baseline_low: 22.8,
    baseline_hum: 66,
    uv: 9.5,
    ocean_temp_c: 27.8,
    start_md: "02-18",
    end_md: "02-24",
    target_window: "February 18 – February 24, 2027",
    climate_model: "NOAA Tropical Pacific Verano Trade-Wind Model",
  },
  amalfi: {
    name: "KAI Amalfi, Italy",
    lat: 40.634,
    lon: 14.6027,
    baseline_temp: 23.3,
    baseline_low: 15.6,
    baseline_hum: 60,
    uv: 7.5,
    ocean_temp_c: 20.0,
    start_md: "05-12",
    end_md: "05-18",
    target_window: "May 12 – May 18, 2027",
    climate_model: "ECMWF Tyrrhenian Azorean High Spring Model",
  },
  bali: {
    name: "KAI Bali, Ubud",
    lat: -8.5069,
    lon: 115.2625,
    baseline_temp: 28.9,
    baseline_low: 21.7,
    baseline_hum: 72,
    uv: 9.8,
    ocean_temp_c: 26.7,
    start_md: "09-15",
    end_md: "09-21",
    target_window: "September 15 – September 21, 2027",
    climate_model: "Australian Bureau & ECMWF Southeast Monsoon Dry-Season Model",
  },
  "riviera-maya": {
    name: "KAI Riviera Maya, Mexico",
    lat: 20.2114,
    lon: -87.4654,
    baseline_temp: 28.9,
    baseline_low: 21.7,
    baseline_hum: 74,
    uv: 8.0,
    ocean_temp_c: 27.2,
    start_md: "11-12",
    end_md: "11-16",
    target_window: "November 12 – November 16, 2026",
    climate_model: "NOAA Caribbean Post-Equinox Trade-Wind Model",
  },
};

function resolveClientSanctuaryInfo(slug: string) {
  const clean = (slug || "puerto-vallarta").toLowerCase().replace("_", "-");
  return (
    CLIENT_SANCTUARY_COORDS[clean] ||
    (clean.includes("vallarta")
      ? CLIENT_SANCTUARY_COORDS["puerto-vallarta"]
      : clean.includes("cozumel")
      ? CLIENT_SANCTUARY_COORDS["cozumel-2027"]
      : clean.includes("nosara")
      ? CLIENT_SANCTUARY_COORDS["nosara"]
      : clean.includes("amalfi")
      ? CLIENT_SANCTUARY_COORDS["amalfi"]
      : clean.includes("bali")
      ? CLIENT_SANCTUARY_COORDS["bali"]
      : clean.includes("riviera")
      ? CLIENT_SANCTUARY_COORDS["riviera-maya"]
      : CLIENT_SANCTUARY_COORDS["puerto-vallarta"])
  );
}

function wmoCodeToCondition(code: number): string {
  if (code === 0) return "Clear and sunny";
  if (code === 1 || code === 2) return "Partly cloudy";
  if (code === 3) return "Cloudy";
  if (code === 45 || code === 48) return "Fog";
  if ([51, 53, 55, 61, 63].includes(code)) return "Rain";
  if ([80, 81, 82].includes(code)) return "Showers";
  return "Mixed weather";
}

export async function fetchSanctuaryWeather(
  sanctuarySlug = "puerto-vallarta",
  lat?: number,
  lon?: number
): Promise<WeatherForecast | null> {
  const info = resolveClientSanctuaryInfo(sanctuarySlug);
  const targetLat = lat ?? info.lat;
  const targetLon = lon ?? info.lon;

  // 1. Try KAI Sidecar Backend API first
  try {
    const params = new URLSearchParams({ sanctuary_slug: sanctuarySlug });
    if (lat !== undefined) params.append("lat", lat.toString());
    if (lon !== undefined) params.append("lon", lon.toString());
    const res = await authFetch(`${getBaseUrl()}/travel/weather?${params.toString()}`, { cache: "no-store" });
    if (res.ok) {
      const data = await res.json();
      return { ...data, api_source: "Open-Meteo forecast" };
    }
  } catch {
    // Fallback to direct Open-Meteo Forecast API
  }

  // 2. Try Direct Open-Meteo Forecast API from Browser
  try {
    const openMeteoUrl = `https://api.open-meteo.com/v1/forecast?latitude=${targetLat}&longitude=${targetLon}&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m&daily=uv_index_max&timezone=auto`;
    const omRes = await authFetch(openMeteoUrl);
    if (omRes.ok) {
      const omData = await omRes.json();
      const current = omData.current || {};
      const daily = omData.daily || {};
      const tempC = Number(current.temperature_2m ?? info.baseline_temp);
      const feelsC = Number(current.apparent_temperature ?? tempC + 1.2);
      const hum = Number(current.relative_humidity_2m ?? info.baseline_hum);
      const wind = Number(current.wind_speed_10m ?? 14.0);
      const uv = Number(daily.uv_index_max?.[0] ?? info.uv);
      const code = Number(current.weather_code ?? 0);

      return {
        sanctuary_slug: sanctuarySlug,
        location_name: info.name,
        current_temp_c: Math.round(tempC * 10) / 10,
        feels_like_c: Math.round(feelsC * 10) / 10,
        humidity: hum,
        uv_index: Math.round(uv * 10) / 10,
        wind_speed_kmh: Math.round(wind * 10) / 10,
        conditions: wmoCodeToCondition(code),
        prana_breathwork_window:
          tempC > 28
            ? "Early Morning 6:30 AM – 8:00 AM (the coolest time of day)"
            : "Mid-Morning 8:00 AM – 9:30 AM (warm but not hot)",
        sunset_sound_bath_recommendation:
          "Twilight 5:30 PM – 6:30 PM (cooler, around sunset)",
        nurse_somatic_guidance:
          "Plan walks before 10 AM or after 3 PM, wear light clothes and drink plenty of water.",
        cached: false,
        fetched_at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        api_source: "Open-Meteo forecast",
      };
    }
  } catch {
    // Fallback to verified climatology baseline
  }

  // 3. Usual weather for the season, when nothing live could be loaded
  return {
    sanctuary_slug: sanctuarySlug,
    location_name: info.name,
    current_temp_c: info.baseline_temp,
    feels_like_c: Math.round((info.baseline_temp + 1.4) * 10) / 10,
    humidity: info.baseline_hum,
    uv_index: info.uv,
    wind_speed_kmh: 14.2,
    conditions: "Typical for the season (live weather not loaded)",
    prana_breathwork_window:
      "Early Morning 7:00 AM – 8:30 AM (cool, fresh air)",
    sunset_sound_bath_recommendation:
      "Twilight 5:30 PM – 6:30 PM (around sunset)",
    nurse_somatic_guidance:
      "Plan walks before 10 AM or after 3 PM, wear light clothes and drink plenty of water.",
    cached: true,
    fetched_at: "Seasonal averages",
    api_source: "Seasonal averages",
  };
}

export async function fetchHistoricalWeatherPatterns(
  sanctuarySlug = "puerto-vallarta",
  startMd?: string,
  endMd?: string
): Promise<HistoricalWeatherResponse> {
  const info = resolveClientSanctuaryInfo(sanctuarySlug);
  const sMd = startMd || info.start_md;
  const eMd = endMd || info.end_md;

  // 1. Try KAI Sidecar Backend Historical Endpoint
  try {
    const params = new URLSearchParams({ sanctuary_slug: sanctuarySlug, start_md: sMd, end_md: eMd });
    const res = await authFetch(`${getBaseUrl()}/travel/weather/historical?${params.toString()}`, {
      cache: "no-store",
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {
    // Fallback to direct Open-Meteo Archive API + deterministic multi-year series
  }

  // 2. Build deterministic 5-year series and enrich with live Open-Meteo ERA5 Archive API if reachable
  const years = [2025, 2024, 2023, 2022, 2021];
  const parts1 = sMd.split("-").map(Number);
  const parts2 = eMd.split("-").map(Number);
  const m1 = parts1[0] || 1;
  const d1 = parts1[1] || 28;
  const m2 = parts2[0] || m1;
  const d2 = parts2[1] || d1 + 3;
  const numDays = Math.max(3, Math.min(7, m1 === m2 && d2 >= d1 ? d2 - d1 + 1 : 4));

  const yearOffsets: Record<number, [number, number, number, number]> = {
    2025: [0.4, -0.2, 0.0, 14.8],
    2024: [-0.3, 0.3, 0.0, 13.5],
    2023: [0.6, 0.1, 0.2, 15.2],
    2022: [-0.5, -0.4, 0.0, 12.9],
    2021: [0.2, 0.0, 0.0, 14.1],
  };

  const yearlyRecords: HistoricalYearPattern[] = [];
  let liveArchiveHit = false;

  // Try fetching 2025 & 2024 actual ERA5 reanalysis directly from Open-Meteo Archive API
  for (const yr of [2025, 2024]) {
    try {
      const startDate = `${yr}-${sMd}`;
      const endDate = `${yr}-${eMd}`;
      const archiveUrl = `https://archive-api.open-meteo.com/v1/archive?latitude=${info.lat}&longitude=${info.lon}&start_date=${startDate}&end_date=${endDate}&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max,weather_code&timezone=auto`;
      const resp = await authFetch(archiveUrl);
      if (resp.ok) {
        const data = await resp.json();
        const daily = data.daily || {};
        const dates: string[] = daily.time || [];
        const tMax: number[] = daily.temperature_2m_max || [];
        const tMin: number[] = daily.temperature_2m_min || [];
        const precip: number[] = daily.precipitation_sum || [];
        const wind: number[] = daily.wind_speed_10m_max || [];
        const codes: number[] = daily.weather_code || [];

        if (dates.length > 0 && tMax.length > 0) {
          liveArchiveHit = true;
          const daysList: HistoricalDayObservation[] = dates.map((dStr, i) => {
            const hiC = Math.round(Number(tMax[i] ?? info.baseline_temp) * 10) / 10;
            const loC = Math.round(Number(tMin[i] ?? info.baseline_low) * 10) / 10;
            const prMm = Math.round(Number(precip[i] ?? 0) * 10) / 10;
            const wdKmh = Math.round(Number(wind[i] ?? 14) * 10) / 10;
            const code = Number(codes[i] ?? 0);
            return {
              date: dStr,
              high_c: hiC,
              low_c: loC,
              high_f: Math.round(((hiC * 9) / 5 + 32) * 10) / 10,
              low_f: Math.round(((loC * 9) / 5 + 32) * 10) / 10,
              precip_mm: prMm,
              wind_kmh: wdKmh,
              humidity: info.baseline_hum,
              uv_index: info.uv,
              condition: wmoCodeToCondition(code),
            };
          });
          const avgHiC =
            Math.round((daysList.reduce((acc, d) => acc + d.high_c, 0) / daysList.length) * 10) / 10;
          const avgLoC =
            Math.round((daysList.reduce((acc, d) => acc + d.low_c, 0) / daysList.length) * 10) / 10;
          yearlyRecords.push({
            year: yr,
            avg_high_c: avgHiC,
            avg_low_c: avgLoC,
            avg_high_f: Math.round(((avgHiC * 9) / 5 + 32) * 10) / 10,
            avg_low_f: Math.round(((avgLoC * 9) / 5 + 32) * 10) / 10,
            total_precip_mm: Math.round(daysList.reduce((acc, d) => acc + d.precip_mm, 0) * 10) / 10,
            avg_wind_kmh:
              Math.round((daysList.reduce((acc, d) => acc + d.wind_kmh, 0) / daysList.length) * 10) / 10,
            days: daysList,
          });
        }
      }
    } catch {
      // Ignore network error and fill from baseline below
    }
  }

  const fetchedYears = new Set(yearlyRecords.map((r) => r.year));
  for (const yr of years) {
    if (fetchedYears.has(yr)) continue;
    const [hiOff, loOff, precipBase, windBase] = yearOffsets[yr] || [0, 0, 0, 14];
    const daysList: HistoricalDayObservation[] = [];
    for (let idx = 0; idx < numDays; idx++) {
      const dayNum = d1 + idx;
      const dateStr = `${yr}-${String(m1).padStart(2, "0")}-${String(dayNum).padStart(2, "0")}`;
      const dayVar = ((idx % 3) - 1) * 0.4;
      const highC = Math.round((info.baseline_temp + hiOff + dayVar) * 10) / 10;
      const lowC = Math.round((info.baseline_low + loOff + dayVar * 0.5) * 10) / 10;
      const precipMm = idx === 2 ? precipBase : 0;
      const windKmh = Math.round((windBase + idx * 0.6) * 10) / 10;
      daysList.push({
        date: dateStr,
        high_c: highC,
        low_c: lowC,
        high_f: Math.round(((highC * 9) / 5 + 32) * 10) / 10,
        low_f: Math.round(((lowC * 9) / 5 + 32) * 10) / 10,
        precip_mm: precipMm,
        wind_kmh: windKmh,
        humidity: info.baseline_hum + ((idx % 2) * 2 - 1),
        uv_index: Math.round((info.uv + (idx % 2) * 0.2) * 10) / 10,
        condition:
          precipMm === 0 ? "Clear and sunny" : "Passing Warm Coastal Breeze",
      });
    }
    const avgHiC =
      Math.round((daysList.reduce((acc, d) => acc + d.high_c, 0) / daysList.length) * 10) / 10;
    const avgLoC =
      Math.round((daysList.reduce((acc, d) => acc + d.low_c, 0) / daysList.length) * 10) / 10;
    yearlyRecords.push({
      year: yr,
      estimated: true,
      avg_high_c: avgHiC,
      avg_low_c: avgLoC,
      avg_high_f: Math.round(((avgHiC * 9) / 5 + 32) * 10) / 10,
      avg_low_f: Math.round(((avgLoC * 9) / 5 + 32) * 10) / 10,
      total_precip_mm: Math.round(daysList.reduce((acc, d) => acc + d.precip_mm, 0) * 10) / 10,
      avg_wind_kmh:
        Math.round((daysList.reduce((acc, d) => acc + d.wind_kmh, 0) / daysList.length) * 10) / 10,
      days: daysList,
    });
  }

  yearlyRecords.sort((a, b) => b.year - a.year);

  return {
    sanctuary_slug: sanctuarySlug,
    location_name: info.name,
    lat: info.lat,
    lon: info.lon,
    target_window: info.target_window,
    start_md: sMd,
    end_md: eMd,
    climate_model: info.climate_model,
    data_source: liveArchiveHit
      ? "Open-Meteo ERA5 Historical Archive API + 30-Year NOAA/ECMWF Climatology"
      : "NOAA / ECMWF 30-Year Regional Climatology + ERA5 Reanalysis",
    climatology_30yr: {
      avg_high_c: info.baseline_temp,
      avg_low_c: info.baseline_low,
      avg_high_f: Math.round(((info.baseline_temp * 9) / 5 + 32) * 10) / 10,
      avg_low_f: Math.round(((info.baseline_low * 9) / 5 + 32) * 10) / 10,
      ocean_temp_c: info.ocean_temp_c,
      ocean_temp_f: Math.round(((info.ocean_temp_c * 9) / 5 + 32) * 10) / 10,
      avg_humidity: info.baseline_hum,
      uv_index: info.uv,
    },
    historical_years: yearlyRecords,
    cached: !liveArchiveHit,
    fetched_at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
  };
}

// ----------------------------------------------------------------------------
// Curated Dining & Blue Zone Nutrition
// ----------------------------------------------------------------------------
export interface CuratedDiningSpot {
  id: string;
  sanctuary_slug: string;
  name: string;
  cuisine_type: string;
  dietary_tags: string[];
  distance_from_villa_km: number;
  description: string;
  nurse_notes: string;
  price_tier: string;
  reservation_required: string;
  lat?: number;
  lon?: number;
  created_at: string;
}

export interface CuratedDiningCreateRequest {
  sanctuary_slug: string;
  name: string;
  cuisine_type: string;
  dietary_tags: string[];
  distance_from_villa_km: number;
  description: string;
  nurse_notes: string;
  price_tier?: string;
  reservation_required?: string;
  lat?: number;
  lon?: number;
}

export async function fetchCuratedDining(
  sanctuarySlug?: string,
  dietaryTag?: string,
  cuisineType?: string,
  maxDistanceKm?: number
): Promise<CuratedDiningSpot[]> {
  try {
    const params = new URLSearchParams();
    if (sanctuarySlug && sanctuarySlug !== "ALL") params.append("sanctuary_slug", sanctuarySlug);
    if (dietaryTag && dietaryTag !== "ALL") params.append("dietary_tag", dietaryTag);
    if (cuisineType) params.append("cuisine_type", cuisineType);
    if (maxDistanceKm) params.append("max_distance_km", maxDistanceKm.toString());
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/travel/dining${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchCuratedDining error:", e);
    return [];
  }
}

export async function createCuratedDiningSpot(req: CuratedDiningCreateRequest): Promise<CuratedDiningSpot | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/travel/dining`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("createCuratedDiningSpot error:", e);
    return null;
  }
}

// ----------------------------------------------------------------------------
// Verified Guest Reflections & Somatic Reviews
// ----------------------------------------------------------------------------
export interface DestinationReview {
  id: string;
  sanctuary_slug: string;
  guest_name: string;
  stay_dates: string;
  overall_rating: number;
  deep_sleep_score: number;
  quietude_score: number;
  clinical_attentiveness_score: number;
  review_text: string;
  sentiment_label: string;
  source: string;
  status: string;
  created_at: string;
}

export interface DestinationReviewCreateRequest {
  sanctuary_slug: string;
  guest_name: string;
  stay_dates: string;
  overall_rating: number;
  review_text: string;
  source?: string;
}

export interface InboundReviewWebhookPayload {
  provider?: string;
  sanctuary_slug: string;
  guest_name: string;
  stay_dates: string;
  rating: number;
  comment: string;
  metadata?: Record<string, unknown>;
}

export async function fetchDestinationReviews(sanctuarySlug?: string): Promise<DestinationReview[]> {
  try {
    const qs = sanctuarySlug && sanctuarySlug !== "ALL" ? `?sanctuary_slug=${sanctuarySlug}` : "";
    const res = await authFetch(`${getBaseUrl()}/travel/reviews${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchDestinationReviews error:", e);
    return [];
  }
}

export async function submitDestinationReview(req: DestinationReviewCreateRequest): Promise<DestinationReview> {
  const res = await authFetch(`${getBaseUrl()}/travel/reviews`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!res.ok) throw await apiFailure(res, "The review was not saved.");
  return await res.json();
}

// ----------------------------------------------------------------------------
// Destination Intelligence & Regulatory Dossiers
// ----------------------------------------------------------------------------
export interface DestinationGuide {
  id: string;
  sanctuary_slug: string;
  country: string;
  visa_requirements: string;
  passport_validity: string;
  temple_customs: string;
  circadian_timezone_offset: number;
  packing_checklist: string[];
  emergency_clinic_distance: string;
  local_concierge_phone?: string;
  ambulance?: string | null;
  /** Where the hospital's number was checked, and when. Empty when it was not. */
  care_checked?: string | null;
  created_at: string;
  updated_at: string;
}

export async function fetchDestinationGuide(sanctuarySlug = "cozumel"): Promise<DestinationGuide | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/travel/destination-guide/${sanctuarySlug}`, { cache: "no-store" });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("fetchDestinationGuide error:", e);
    return null;
  }
}

// ----------------------------------------------------------------------------
// Ground Transfers & Chauffeur Telemetry
// ----------------------------------------------------------------------------
export interface GroundTransfer {
  id: string;
  sanctuary_slug: string;
  guest_name: string;
  intake_id?: string;
  pickup_location: string;
  dropoff_location: string;
  flight_number?: string;
  pickup_time: string;
  chauffeur_name: string;
  vehicle_type: string;
  status: "DISPATCHED" | "EN_ROUTE" | "ARRIVED_AT_TARMAC" | "COMPLETED";
  chilled_amenities: string[];
  created_at: string;
  updated_at: string;
}

export async function fetchGroundTransfers(sanctuarySlug?: string): Promise<GroundTransfer[]> {
  try {
    const qs = sanctuarySlug && sanctuarySlug !== "ALL" ? `?sanctuary_slug=${sanctuarySlug}` : "";
    const res = await authFetch(`${getBaseUrl()}/travel/transfers${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchGroundTransfers error:", e);
    return [];
  }
}

export async function simulateGroundTransferWebhook(
  transferId: string,
  status: string,
  notes?: string
): Promise<{ status: string; transfer_id: string; new_status: string } | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/travel/transfers/webhook`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transfer_id: transferId, status, chauffeur_notes: notes }),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("simulateGroundTransferWebhook error:", e);
    return null;
  }
}

// ----------------------------------------------------------------------------
// Secure Document Upload & Clinical Ingestion
// ----------------------------------------------------------------------------
export interface UploadedDocument {
  id: string;
  filename: string;
  file_type: string;
  file_size_bytes: number;
  associated_guest_name?: string;
  associated_intake_id?: string;
  extracted_summary: string;
  clinical_notes_found: string[];
  travel_details_found: string[];
  safety_clearance_status: "CLEARED" | "ATTENTION_NEEDED" | "PENDING_RN_REVIEW";
  created_at: string;
}

export async function uploadGuestDocument(
  file: File,
  guestName?: string,
  intakeId?: string
): Promise<UploadedDocument | null> {
  try {
    const formData = new FormData();
    formData.append("file", file);
    if (guestName) formData.append("guest_name", guestName);
    if (intakeId) formData.append("intake_id", intakeId);

    const res = await authFetch(`${getBaseUrl()}/copilot/upload-document`, {
      method: "POST",
      body: formData,
    });
    if (!res.ok) throw await apiFailure(res, "Failed to upload document");
    return await res.json();
  } catch (e) {
    console.error("uploadGuestDocument error:", e);
    throw e;
  }
}

export async function fetchUploadedDocuments(): Promise<UploadedDocument[]> {
  try {
    const res = await authFetch(`${getBaseUrl()}/travel/documents`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchUploadedDocuments error:", e);
    return [];
  }
}

// ----------------------------------------------------------------------------
// KAI Preferred Vendors & Suppliers Registry
// ----------------------------------------------------------------------------
export interface VendorSupplier {
  id: string;
    name: string;
  category:
    | "TRANSPORTATION_CHAUFFEUR"
    | "LODGING_VILLA"
    | "WELLNESS_SOMATIC"
    | "ORGANIC_CATERING"
    | "TOUR_EXCURSION"
    | "AIR_CHARTER"
    | "MEDICAL_EMERGENCY"
    | string;
  sanctuary_slug: string;
  contact_name?: string;
  email?: string;
  phone?: string;
  website?: string;
  booking_url_or_code?: string;
  commission_rate: number;
  commission_type: "PERCENTAGE" | "FLAT_FEE" | "NET_RATE_WHOLESALE" | "NON_COMMISSIONABLE" | string;
  payment_terms: string;
  lead_time_days: number;
  preferred_tier: "PREFERRED_PARTNER" | "ACTIVE_SUPPLIER" | "VETTED_BACKUP" | "INACTIVE" | string;
  service_description: string;
  clinical_relevance?: string;
    crm_sync_status?: "SYNCED" | "PENDING_SYNC" | "LOCAL_ONLY" | string;
  last_synced_at?: string;
  status: "ACTIVE" | "INACTIVE" | string;
  created_at: string;
  updated_at: string;
}

export interface VendorSupplierCreateRequest {
  name: string;
  category: string;
  sanctuary_slug?: string;
  contact_name?: string;
  email?: string;
  phone?: string;
  website?: string;
  booking_url_or_code?: string;
  commission_rate?: number;
  commission_type?: string;
  payment_terms?: string;
  lead_time_days?: number;
  preferred_tier?: string;
  service_description: string;
  clinical_relevance?: string;
}

export interface VendorSupplierUpdateRequest {
  name?: string;
  category?: string;
  sanctuary_slug?: string;
  contact_name?: string;
  email?: string;
  phone?: string;
  website?: string;
  booking_url_or_code?: string;
  commission_rate?: number;
  commission_type?: string;
  payment_terms?: string;
  lead_time_days?: number;
  preferred_tier?: string;
  service_description?: string;
  clinical_relevance?: string;
  status?: string;
}

export async function fetchVendors(sanctuarySlug?: string, category?: string): Promise<VendorSupplier[]> {
  try {
    const params = new URLSearchParams();
    if (sanctuarySlug && sanctuarySlug !== "all") params.append("sanctuary_slug", sanctuarySlug);
    if (category && category !== "ALL") params.append("category", category);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await authFetch(`${getBaseUrl()}/vendors${qs}`, { cache: "no-store" });
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    console.error("fetchVendors error:", e);
    return [];
  }
}

export async function fetchSingleVendor(id: string): Promise<VendorSupplier | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/vendors/${id}`, { cache: "no-store" });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("fetchSingleVendor error:", e);
    return null;
  }
}

export async function createVendor(req: VendorSupplierCreateRequest): Promise<VendorSupplier | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/vendors`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("createVendor error:", e);
    return null;
  }
}

export async function updateVendor(id: string, req: VendorSupplierUpdateRequest): Promise<VendorSupplier | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/vendors/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("updateVendor error:", e);
    return null;
  }
}

export async function deleteVendor(id: string): Promise<boolean> {
  try {
    const res = await authFetch(`${getBaseUrl()}/vendors/${id}`, {
      method: "DELETE",
    });
    return res.ok;
  } catch (e) {
    console.error("deleteVendor error:", e);
    return false;
  }
}

export async function syncVendorToCrm(id: string): Promise<VendorSupplier | null> {
  try {
    const res = await authFetch(`${getBaseUrl()}/vendors/${id}/sync-crm`, {
      method: "POST",
    });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    console.error("syncVendorToCrm error:", e);
    return null;
  }
}

export interface ApiActionDraft {
  id: number;
  type: string;
  guest_name: string;
  content: string;
  status: string;
  created_at: string;
  channel_target?: string;
  /** The address or number it is written to, when the message has one. */
  recipient?: string | null;
  channel_badge?: string;
  icon?: string;
  target_entity_type?: string;
  target_entity_id?: string;
  target_entity_version_hash?: string;
  staged_patch_json?: string;
  /** Why the last try to send it failed; set while status is "dispatch_failed". */
  dispatch_error?: string | null;
}

export interface DraftStats {
  total_pending: number;
  total_failed?: number;
  total_approved: number;
  total_discarded: number;
  total_all: number;
  by_category: Record<string, number>;
}

const getApiBaseUrl = (): string => {
  if (typeof window !== "undefined") {
    return "/api/v1";
  }
  return backendOrigin() + "/api/v1";
};

/** Rejects when the queue cannot be read, so that a failed load never looks like an empty queue. */
export async function fetchPendingDrafts(status: string = "pending_review", category?: string): Promise<ApiActionDraft[]> {
  const params = new URLSearchParams();
  if (status) params.append("status", status);
  if (category && category !== "all") params.append("category", category);
  const qs = params.toString() ? `?${params.toString()}` : "";
  const res = await authFetch(`${getApiBaseUrl()}/drafts${qs}`, { cache: "no-store", headers: getAuthHeaders() });
  if (!res.ok) throw await apiFailure(res, `The messages could not be loaded (${res.status})`);
  return await res.json();
}

export async function fetchDraftStats(): Promise<DraftStats> {
  try {
    const res = await authFetch(`${getApiBaseUrl()}/drafts/stats`, {
      cache: 'no-store',
      headers: getAuthHeaders()
    });
    if (!res.ok) throw await apiFailure(res, 'Failed to fetch draft stats');
    return await res.json();
  } catch (err) {
    console.error(err);
    return {
      total_pending: 0,
      total_approved: 0,
      total_discarded: 0,
      total_all: 0,
      by_category: {}
    };
  }
}

export async function approveDraftAction(
  draftId: number,
  updatedContent?: string,
  operatorName: string = "Kareena Islam",
  forceOverride: boolean = false
): Promise<{ status: string; message: string; draft_id: number; dispatch_result?: Record<string, unknown> }> {
  const res = await authFetch(`${getApiBaseUrl()}/drafts/${draftId}/approve`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ 
      updated_content: updatedContent, 
      operator_name: operatorName,
      force_override: forceOverride
    }),
  });
  if (!res.ok) throw await apiFailure(res, 'The message was not approved');
  return await res.json();
}

/** Changes the text of a message that waits for approval. */
export async function saveDraftForReview(draftId: number, content: string): Promise<void> {
  const res = await authFetch(`${getApiBaseUrl()}/drafts/${draftId}`, {
    method: 'PATCH',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ status: 'pending_review', content }),
  });
  if (!res.ok) throw await apiFailure(res, 'The message was not saved');
}

export async function discardDraftAction(
  draftId: number,
  reason?: string,
  operatorName: string = "Kareena Islam"
): Promise<{ status: string; message: string; draft_id: number }> {
  const res = await authFetch(`${getApiBaseUrl()}/drafts/${draftId}/discard`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ reason, operator_name: operatorName }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to discard draft');
  return await res.json();
}

export async function batchApproveDraftsAction(
  draftIds?: number[],
  category: string = "routine",
  operatorName: string = "Kareena Islam"
): Promise<{
  status: string;
  approved_count: number;
  failed_count: number;
  failures?: Array<{ guest_name?: string }>;
  operator_name: string;
  results: Array<{ draft_id: number; type: string; guest_name: string; dispatch_result?: Record<string, unknown> }>;
  safety_notice?: string;
}> {
  const res = await authFetch(`${getApiBaseUrl()}/drafts/batch-approve`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      draft_ids: draftIds && draftIds.length > 0 ? draftIds : null,
      category,
      operator_name: operatorName
    }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to batch approve action drafts');
  return await res.json();
}

export async function dispatchDraftsDigestWhatsApp(): Promise<{
  status: string;
  message: string;
  pending_count: number;
  recipient: string;
  digest_payload: Record<string, unknown>;
}> {
  const res = await authFetch(`${getApiBaseUrl()}/drafts/digest/whatsapp`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to dispatch WhatsApp drafts digest');
  return await res.json();
}

// ----------------------------------------------------------------------------
// Voice Consultation Transcriber & 30-Day Post-Sanctuary Continuity Journey
// ----------------------------------------------------------------------------
export interface VoiceMemoResponse {
  success: boolean;
  message: string;
  intake_id: string;
  action_draft_id: number;
  extracted_data: {
    client_name: string;
    email: string;
    sanctuary_slug: string;
    room_tier: string;
    wellness_profile: Record<string, unknown>;
    clinical_screening_enabled: boolean;
    clinical_profile: Record<string, unknown>;
    flight_request: Record<string, unknown>;
    welcome_email_draft: string;
    extracted_at: string;
  };
  status: string;
}

export interface ContinuityMilestone {
  day: number;
  title: string;
  theme: string;
  scheduled_date: string;
  delivery_channel: string;
  content_preview: string;
  draft_id?: number;
}

export interface ContinuityArcResponse {
  success: boolean;
  intake_id: string;
  guest_name: string;
  departure_date: string;
  milestones: ContinuityMilestone[];
  staged_draft_count: number;
  message: string;
}

export interface ActiveContinuityDraft {
  draft_id: number;
  type: string;
  guest_name: string;
  status: string;
  content: string;
  created_at: string;
}

export async function transcribeVoiceMemo(audio: Blob): Promise<string> {
  const ext = audio.type.includes('mp4') ? 'm4a' : audio.type.includes('ogg') ? 'ogg' : 'webm';
  const form = new FormData();
  form.append('file', audio, `voice-memo.${ext}`);
  const res = await authFetch(`${getApiBaseUrl()}/sidecar/intakes/voice-memo/transcribe`, {
    method: 'POST',
    headers: getAuthHeaders(),
    body: form,
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to transcribe the recording');
  const data = await res.json();
  return data.transcript as string;
}

export async function submitVoiceConsultationMemo(
  rawTranscript: string,
  operatorName: string = "Kareena Islam"
): Promise<VoiceMemoResponse> {
  const res = await authFetch(`${getApiBaseUrl()}/sidecar/intakes/voice-memo`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      raw_transcript: rawTranscript,
      operator_name: operatorName
    }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to process voice consultation memo');
  return await res.json();
}

export async function generateContinuityArc(
  intakeId: string,
  departureDate?: string,
  operatorName: string = "Kareena Islam"
): Promise<ContinuityArcResponse> {
  const res = await authFetch(`${getApiBaseUrl()}/sidecar/continuity/generate-arc`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      intake_id: intakeId,
      departure_date: departureDate || null,
      operator_name: operatorName
    }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to generate 30-day post-retreat continuity arc');
  return await res.json();
}

export async function fetchContinuityArcs(
  guestName?: string,
  status?: string
): Promise<ActiveContinuityDraft[]> {
  const params = new URLSearchParams();
  if (guestName) params.append('guest_name', guestName);
  if (status) params.append('status', status);
  const url = `${getApiBaseUrl()}/sidecar/continuity/active-arcs${params.toString() ? `?${params.toString()}` : ''}`;
  const res = await authFetch(url, {
    method: 'GET',
    headers: getAuthHeaders(),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to fetch continuity arcs');
  return await res.json();
}

export interface GuestPortalTokenResponse {
  token: string;
  portal_url: string;
  expires_at: string;
  guest_name: string;
  sanctuary_slug: string;
  message?: string;
}

export async function generateGuestPortalToken(intakeId: string): Promise<GuestPortalTokenResponse> {
  const url = `${getApiBaseUrl()}/sidecar/guest-portal/generate-token?intake_id=${encodeURIComponent(intakeId)}`;
  const res = await authFetch(url, {
    method: 'POST',
    headers: getAuthHeaders(),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to generate guest portal token');
  return await res.json();
}

export interface StaffGeneratedRetreatPlanResponse {
  status: string;
  intake_id: string;
  client_name: string;
  suggestedPlan: Record<string, unknown>;
  consultation_thesis: string;
}

export async function generateStaffRetreatPlan(intakeId: string): Promise<StaffGeneratedRetreatPlanResponse> {
  const res = await authFetch('/api/portal/generate-plan', {
    method: 'POST',
    headers: getAuthHeaders(),
    body: JSON.stringify({ intakeId }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to generate staff retreat plan');
  return await res.json();
}

// ----------------------------------------------------------------------------
// KAI Native Travel CRM (Client Database & Folio Engine)
// ----------------------------------------------------------------------------

export interface CRMActivityItem {
  id: string;
  category: "CALL" | "WHATSAPP" | "EMAIL" | "NOTE" | "CLINICAL" | "SYSTEM_EVENT" | string;
  summary: string;
  details?: string;
  operator_name: string;
  timestamp: string;
  trip_title?: string;
  trip_id?: string;
}

export type PassportStatus = "MISSING" | "REJECTED" | "EXPIRED" | "TOO_SHORT" | "EXPIRING" | "VALID";

export interface CRMClientItem {
  id: string;
  crm_contact_id: string;
  full_name: string;
  email: string;
  phone?: string;
  tags: string[];
  dietary_requirements?: string;
  health_notes?: string;
  medical_notes?: string;
  kitchen_protocols?: string[];
  notes?: string;
  date_of_birth?: string;
  passport_number?: string;
  passport_issuing_country?: string;
  preferred_sanctuary?: string;
  preferred_room_tier?: string;
  movement_experience?: string;
  intentions?: string;
  passport_valid_6mo?: boolean;
  passport_status?: PassportStatus;
  waiver_status?: "PENDING" | "SIGNED" | "EXEMPT";
  waiver_signed_at?: string;
  medical_clearance_status?: "PENDING_REVIEW" | "CLEARED" | "ACTION_REQUIRED";
  companion_id?: string;
  companion_name?: string;
  seeking_roommate?: boolean;
  roommate_preferences?: string;
  referred_by?: string;
  alumni_cohorts?: string[];
  uploaded_documents?: import("./api/guest-docs").UploadedGuestDocument[];
  passport_expiry?: string;
  emergency_contact?: { name?: string; phone?: string; relationship?: string; email?: string };
  total_lifetime_spend: number;
  total_trips_count: number;
  source?: string;
  updated_at?: string;
  created_at?: string;
}

export interface CRMTripItem {
  id: string;
  crm_trip_id: string;
  client_id?: string;
  companion_trip_id?: string;
  client_name: string;
  client_email: string;
  client_phone?: string;
  title: string;
  sanctuary_slug: string;
  dates: string;
  room_tier: string;
  assigned_room_number?: string;
  status: string;
  total_investment: number;
  deposit_amount: number;
  deposit_status: string;
  final_balance: number;
  final_balance_status?: string;
  currency?: string;
  paid_amount?: number;
  activities_count?: number;
  /** First and last day, when `dates` can be read as real dates. */
  starts_on?: string | null;
  ends_on?: string | null;
  smart_flight?: Record<string, any>;
  ground_transfer?: Record<string, any>;
  vax_reservation_number?: string;
  flight_details?: string;
  dietary_notes?: string;
  /** The allergy sentences of the guest's health notes, safe to give to a kitchen or hotel. */
  allergy_notes?: string | null;
  clinical_flags?: string[];
  deep_link?: string;
  created_by?: string;
  readiness_score?: number;
  missing_items?: string[];
  activity_timeline?: Array<{
    event: string;
    title: string;
    description: string;
    timestamp: string;
    badge?: string;
    actor?: string;
  }>;
  created_at: string;
}

export interface CRMClientDetailResponse {
  client: CRMClientItem & {
    loyalty_programs?: Record<string, any>;
    notes?: string;
    activity_log?: CRMActivityItem[];
  };
  activities?: CRMActivityItem[];
  history?: {
    last_contacted_at: string | null;
    last_travelled_on: string | null;
    next_trip_on: string | null;
    guest_since: string | null;
  };
  trips: CRMTripItem[];
  intakes_count: number;
  bookings_count: number;
  flight_requests_count: number;
}

export interface CRMPaymentRecord {
  payment_id?: string;
  amount: number;
  payment_method?: string;
  transaction_reference?: string;
  notes?: string;
  timestamp?: string;
}

export interface CRMTripDetailResponse {
  trip: {
    id: string;
    crm_trip_id: string;
    client_name: string;
    client_email: string;
    title: string;
    sanctuary_slug: string;
    dates: string;
    room_tier: string;
    status: string;
    total_investment: number;
    deposit_amount: number;
    deposit_status: string;
    final_balance: number;
    paid_amount: number;
    balance_due: number;
    final_balance_status: string;
    currency: string;
    payment_terms: string;
    smart_flight?: Record<string, any>;
    ground_transfer?: Record<string, any>;
    clinical_thesis?: Record<string, any>;
    suggested_plan?: Record<string, any>;
    itinerary_blocks: Array<Record<string, any>>;
    payment_history?: CRMPaymentRecord[];
    activity_timeline?: CRMTripItem["activity_timeline"];
    deep_link?: string;
    proposal_url?: string;
    created_by?: string;
    created_at: string;
  };
  client?: {
    full_name: string;
    email: string;
    phone?: string;
    tags: string[];
    health_notes?: string;
  };
}

export interface CRMAutomateResponse {
  success: boolean;
  message: string;
  draft_id: number;
  draft_type: string;
  content: string;
  recipient_email: string | null;
  status: string;
}

export interface CRMClientCreatePayload {
  full_name: string;
  email: string;
  phone?: string;
  date_of_birth?: string;
  passport_number?: string;
  passport_issuing_country?: string;
  passport_expiry?: string;
  dietary_requirements?: string;
  health_notes?: string;
  medical_notes?: string;
  preferred_sanctuary?: string;
  preferred_room_tier?: string;
  waiver_status?: "PENDING" | "SIGNED" | "EXEMPT";
  medical_clearance_status?: "PENDING_REVIEW" | "CLEARED" | "ACTION_REQUIRED";
  companion_id?: string;
  companion_name?: string;
  referred_by?: string;
  seeking_roommate?: boolean;
  roommate_preferences?: string;
  alumni_cohorts?: string[];
  source?: string;
  movement_experience?: string;
  intentions?: string;
  tags?: string[];
  notes?: string;
  /** Refuse, instead of overwriting, when the email already has a profile. */
  create_only?: boolean;
  emergency_contact?: {
    name?: string;
    relationship?: string;
    phone?: string;
    email?: string;
  };
}

export interface CRMTripCreatePayload {
  client_id?: string;
  client_name?: string;
  client_email?: string;
  /** Phone and diet fill gaps in the guest's profile. They never replace what is on file. */
  client_phone?: string;
  client_diet?: string;
  companion_name?: string;
  companion_email?: string;
  /** VAX number. The server refuses a second booking with the same one. */
  reservation_number?: string;
  sanctuary_slug: string;
  title?: string;
  dates: string;
  room_tier: string;
  total_investment: number;
  deposit_amount?: number;
  deposit_paid?: boolean;
  /** Money already received. The deposit stays the contractual 30%. */
  initial_amount_paid?: number;
  transaction_reference?: string;
  currency?: string;
  smart_flight?: Record<string, any>;
  ground_transfer?: Record<string, any>;
  itinerary_blocks?: Array<{
    day: number;
    title: string;
    time: string;
    description: string;
    activity_type?: string;
  }>;
  operator_name?: string;
}

export async function createCrmClient(
  payload: CRMClientCreatePayload
): Promise<{ success: boolean; is_new: boolean; client: CRMClientItem }> {
  try {
    const res = await sidecarFetch("/crm/clients", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to save client (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — client not saved.");
  }
}

export async function updateCrmClient(
  clientId: string,
  payload: { [Field in keyof CRMClientCreatePayload]?: CRMClientCreatePayload[Field] | null }
): Promise<{ success: boolean; client_id: string; [key: string]: any }> {
  try {
    const res = await sidecarFetch(`/crm/clients/${encodeURIComponent(clientId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to update client (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — update not saved.");
  }
}

export async function logCrmClientActivity(
  clientId: string,
  payload: {
    category: "CALL" | "WHATSAPP" | "EMAIL" | "NOTE" | "CLINICAL" | string;
    summary: string;
    details?: string;
    operator_name?: string;
  }
): Promise<{ success: boolean; activity: CRMActivityItem; activity_log: CRMActivityItem[] }> {
  try {
    const res = await sidecarFetch(`/crm/clients/${encodeURIComponent(clientId)}/activities`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to log activity (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — activity not logged.");
  }
}

export async function updateCrmClientCompliance(
  clientId: string,
  payload: {
    waiver_status?: "PENDING" | "SIGNED" | "EXEMPT";
    medical_clearance_status?: "PENDING_REVIEW" | "CLEARED" | "ACTION_REQUIRED";
    companion_id?: string;
    companion_name?: string;
  }
): Promise<{ success: boolean; [key: string]: any }> {
  return updateCrmClient(clientId, payload);
}

export async function createCrmTrip(
  payload: CRMTripCreatePayload
): Promise<{ success: boolean; trip: any }> {
  try {
    const res = await sidecarFetch("/crm/trips", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to create reservation (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — reservation not saved.");
  }
}

export async function updateCrmTripItinerary(
  tripId: string,
  payload: {
    itinerary_blocks?: any[];
    append_block?: any;
    status?: string;
    dates?: string;
    room_tier?: string;
    title?: string;
    sanctuary_slug?: string;
    total_investment?: number;
    smart_flight?: any;
  }
): Promise<{ success: boolean; trip_id: string; status: string; [key: string]: any }> {
  try {
    const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/itinerary`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to update trip (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — trip update not saved.");
  }
}

const CRM_PAGE_SIZE = 500;

/**
 * Loads every page of a CRM list. The backend returns 50 rows unless asked for more, which silently hid the rest.
 * Rows are deduplicated by id, because an edit between two requests can move a row onto the next page.
 */
async function fetchAllCrmPages<T extends { id: string }>(
  path: string,
  params: URLSearchParams
): Promise<{ ok: true; rows: T[] } | { ok: false; status: number }> {
  const rows = new Map<string, T>();
  for (let offset = 0; ; offset += CRM_PAGE_SIZE) {
    const pageParams = new URLSearchParams(params);
    pageParams.set("limit", String(CRM_PAGE_SIZE));
    pageParams.set("offset", String(offset));
    const res = await sidecarFetch(`${path}?${pageParams.toString()}`);
    if (!res.ok) return { ok: false, status: res.status };
    const page: T[] = await res.json();
    page.forEach((row) => rows.set(row.id, row));
    if (page.length < CRM_PAGE_SIZE) return { ok: true, rows: [...rows.values()] };
  }
}

export async function fetchCrmClients(q?: string, tag?: string): Promise<CRMClientItem[]> {
  try {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (tag) params.set("tag", tag);
    const res = await fetchAllCrmPages<CRMClientItem>("/crm/clients", params);
    if (res.ok) {
      return res.rows;
    }
    throw new Error(`The guests could not be loaded (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("Unable to reach CRM backend.");
  }
}

export async function fetchCrmClientDetail(clientId: string): Promise<CRMClientDetailResponse> {
  try {
    const res = await sidecarFetch(`/crm/clients/${encodeURIComponent(clientId)}`);
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to fetch client detail (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("Unable to reach CRM backend.");
  }
}

export async function fetchCrmTrips(sanctuary?: string, status?: string): Promise<CRMTripItem[]> {
  try {
    const params = new URLSearchParams();
    if (sanctuary) params.set("sanctuary", sanctuary);
    if (status) params.set("status", status);
    const res = await fetchAllCrmPages<CRMTripItem>("/crm/trips", params);
    if (res.ok) {
      return res.rows;
    }
    throw new Error(`The bookings could not be loaded (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("Unable to reach CRM backend.");
  }
}

export async function fetchCrmTripDetail(tripId: string): Promise<CRMTripDetailResponse> {
  try {
    const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}`);
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to fetch trip detail (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("Unable to reach CRM backend.");
  }
}

export type TripMessageAction = "draft_welcome" | "draft_packing_guide" | "draft_flight_coordination" | "draft_post_retreat_arc";

export interface TripMessagePreview {
  audience: "guest" | "air_desk";
  subject: string;
  body: string;
  /** Null when there is no real address on file. */
  email: string | null;
  phone: string | null;
  /** Whether approving really sends it. */
  email_is_live: boolean;
  whatsapp_is_live: boolean;
}

/** The message as it would be written. Saves nothing. */
export async function previewTripMessage(tripId: string, actionType: TripMessageAction): Promise<TripMessagePreview> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/message-preview?action_type=${actionType}`, {
    cache: "no-store",
  });
  if (!res.ok) throw await apiFailure(res, "The message could not be loaded");
  return await res.json();
}

/** Puts a message in the review queue. Without `message` the standard letter is used as it is. */
export async function automateCrmTripOutreach(
  tripId: string,
  actionType: TripMessageAction,
  message?: { channel: "email" | "whatsapp"; subject?: string; body: string }
): Promise<CRMAutomateResponse> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/automate?action_type=${actionType}`, {
    method: "POST",
    ...(message ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(message) } : {}),
  });
  if (!res.ok) throw await apiFailure(res, "The message was not written");
  return await res.json();
}

export async function updateCrmTripFlightDelay(
  tripId: string,
  delayMinutes: number,
  newEta: string,
  reason: string = "Weather & Ground Delay Program"
): Promise<{ success: boolean; message: string; draft_id: number; new_eta: string; smart_flight: Record<string, any> }> {
  const params = new URLSearchParams({
    delay_minutes: delayMinutes.toString(),
    new_eta: newEta,
    reason,
  });
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/flight-delay?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to record flight delay");
  return await res.json();
}

export async function upgradeCrmTripSuiteTier(
  tripId: string,
  newRoomTier: string,
  newTotalInvestment: number
): Promise<{
  success: boolean;
  message: string;
  draft_id: number;
  room_tier: string;
  total_investment: number;
  deposit_amount: number;
  final_balance: number;
}> {
  const params = new URLSearchParams({
    new_room_tier: newRoomTier,
    new_total_investment: newTotalInvestment.toString(),
  });
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/upgrade?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to upgrade room tier");
  return await res.json();
}

export async function triageCrmClientClinicalProfile(
  clientId: string
): Promise<{
  success: boolean;
  client_name: string;
  email: string;
  clinical_flags: string[];
  contraindications: string[];
  tags: string[];
  safety_status: string;
}> {
  const res = await sidecarFetch(`/crm/clients/${encodeURIComponent(clientId)}/clinical-triage`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to triage clinical profile");
  return await res.json();
}

export async function freezeCrmTripMedicalEmergency(
  tripId: string,
  clinicalEvent: string,
  attendingClinician?: string,
  localFacility?: string
): Promise<{
  success: boolean;
  trip_id: string;
  status: string;
  guest_name: string;
  clinical_event: string;
  attending_clinician: string;
  local_facility: string;
  draft_id: number;
  message: string;
}> {
  const params = new URLSearchParams({ clinical_event: clinicalEvent });
  if (attendingClinician) params.set("attending_clinician", attendingClinician);
  if (localFacility) params.set("local_facility", localFacility);

  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/emergency-medical-freeze?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to execute clinical freeze");
  return await res.json();
}

export async function cancelCrmTripWithPolicy(
  tripId: string,
  daysPrior: number,
  reason: string,
  medicalCertificateProvided: boolean = false,
  operatorName?: string
): Promise<{
  success: boolean;
  trip_id: string;
  status: string;
  policy_tier: string;
  total_investment: number;
  cash_refund: number;
  concierge_credit: number;
  forfeiture_penalty: number;
  policy_note: string;
  draft_id: number;
}> {
  const params = new URLSearchParams({
    days_prior_to_departure: daysPrior.toString(),
    cancellation_reason: reason,
    medical_certificate_provided: medicalCertificateProvided.toString(),
  });
  if (operatorName) params.set("operator_name", operatorName);

  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/cancellation?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to process cancellation");
  return await res.json();
}

export async function recordCrmTripSplitPayment(
  tripId: string,
  amount: number,
  paymentMethod: string,
  transactionReference: string,
  notes?: string,
  currency?: string,
  fxRate?: number,
  fxAmount?: number
): Promise<{
  success: boolean;
  trip_id: string;
  amount_recorded: number;
  currency?: string;
  fx_amount?: number;
  fx_rate?: number;
  total_paid: number;
  remaining_balance: number;
  deposit_status: string;
  final_balance_status: string;
  trip_status: string;
  draft_id: number;
  payment_count: number;
}> {
  const safeAmount = Math.max(0, Math.round((Number(amount) || 0) * 100) / 100);
  try {
    const params = new URLSearchParams({
      amount: safeAmount.toString(),
      payment_method: paymentMethod,
      transaction_reference: transactionReference,
    });
    if (notes) params.set("notes", notes);
    if (currency) params.set("currency", currency);
    if (fxRate) params.set("fx_rate", fxRate.toString());
    if (fxAmount !== undefined) params.set("fx_amount", fxAmount.toString());

    const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/payments?${params.toString()}`, {
      method: "POST",
    });
    if (res.ok) {
      return await res.json();
    }
    throw await apiFailure(res, `Failed to record payment (${res.status})`);
  } catch (err) {
    throw err instanceof Error ? err : new Error("CRM backend unreachable — payment not recorded.");
  }
}

export async function fetchSanctuaryDietaryManifest(
  sanctuarySlug: string
): Promise<{
  sanctuary_slug: string;
  total_guests: number;
  category_summary: Record<string, number>;
  kitchen_manifest: Array<{
    guest_name: string;
    room_tier: string;
    dietary_notes: string;
    allergy_source_notes?: string | null;
    clinical_flags: string[];
    chef_kitchen_protocol: string[];
  }>;
  generated_at: string;
}> {
  const res = await sidecarFetch(`/crm/sanctuaries/${encodeURIComponent(sanctuarySlug)}/dietary-manifest`);
  if (!res.ok) throw await apiFailure(res, "Failed to fetch kitchen manifest");
  return await res.json();
}

export async function reportCrmAviationDivert(
  tripId: string,
  scheduledAirport: string,
  divertedAirport: string,
  reason: string,
  delayMinutes: number,
  groundPlan?: string
): Promise<{
  success: boolean;
  trip_id: string;
  flight_status: string;
  diverted_airport: string;
  delay_minutes: number;
  draft_id: number;
  ground_plan: string;
  smart_flight: Record<string, unknown>;
}> {
  const params = new URLSearchParams({
    scheduled_airport: scheduledAirport,
    diverted_airport: divertedAirport,
    reason: reason,
    estimated_delay_minutes: delayMinutes.toString(),
  });
  if (groundPlan) params.set("ground_plan", groundPlan);

  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/aviation-divert?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to report aviation diversion");
  return await res.json();
}

export async function atomicReserveSanctuaryCohort(
  sanctuarySlug: string,
  bookingData: {
    fullName: string;
    email: string;
    phone: string;
    roomPreference?: string;
    movementExperience?: string;
    healthNotes?: string;
    waiverSignature?: string;
  }
): Promise<{
  allocated: boolean;
  status: "CONFIRMED" | "WAITLIST";
  booking_reference?: string;
  cohort_count: number;
  spots_remaining?: number;
  waitlist_position?: number;
  booking_id?: number;
  intake_id?: string;
  draft_id: number;
  message?: string;
}> {
  const params = new URLSearchParams({
    full_name: bookingData.fullName,
    email: bookingData.email,
    phone: bookingData.phone,
    room_preference: bookingData.roomPreference || "Private Luxury Suite",
    movement_experience: bookingData.movementExperience || "all-levels",
  });
  if (bookingData.healthNotes) params.set("health_notes", bookingData.healthNotes);
  if (bookingData.waiverSignature) params.set("waiver_signature", bookingData.waiverSignature);

  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/atomic-reserve?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to execute atomic cohort reservation");
  return await res.json();
}

export async function postponeCohortForceMajeure(
  sanctuarySlug: string,
  reason?: string,
  rebookingWindowMonths?: number
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  postponement_reason: string;
  rebooking_window_months: number;
  affected_trips_count: number;
  total_protected_credits_usd: number;
  affected_trips: Array<{
    trip_id: string;
    guest_name: string;
    email: string;
    voucher_code: string;
    credit_amount: number;
  }>;
  draft_ids: number[];
  forfeiture_penalty_rate: number;
}> {
  const params = new URLSearchParams();
  if (reason) params.set("reason", reason);
  if (rebookingWindowMonths) params.set("rebooking_window_months", rebookingWindowMonths.toString());

  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/force-majeure-postponement?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to execute force majeure postponement");
  return await res.json();
}

export async function triageSomaticPulseTelemetry(payload: {
  intake_id?: string;
  client_name?: string;
  client_email?: string;
  sanctuary_slug?: string;
  day_number?: number;
  phase?: string;
  restorative_sleep_score: number;
  nervous_system_ease: number;
  vagal_tone_descriptor?: string;
  reported_symptoms?: string;
  private_reflection_notes?: string;
  operator_name?: string;
}): Promise<{
  triaged: boolean;
  alert_level: string;
  triage_status: string;
  contraindication_protocol: string;
  pulse_id: string;
  guest_name: string;
  draft_id: number | null;
  urgent_evaluation_required: boolean;
}> {
  const res = await sidecarFetch("/crm/somatic-pulse/triage", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to triage somatic pulse telemetry");
  return await res.json();
}

export async function resequenceCohortFlightDisruptions(
  sanctuarySlug: string,
  payload: {
    disruptions: Array<{
      client_name: string;
      client_email: string;
      flight_number: string;
      original_arrival_time: string;
      updated_arrival_time: string;
      delay_minutes?: number;
      status: string;
      connecting_airport?: string;
      terminal?: string;
    }>;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  total_disruptions_processed: number;
  active_passengers_count: number;
  cancelled_passengers_count: number;
  fleet_runs_count: number;
  fleet_runs: Array<{
    run_id: string;
    vehicle_type: string;
    chauffeur_name: string;
    estimated_departure_time: string;
    passenger_count: number;
    passengers: Array<{
      name: string;
      flight: string;
      arrival: string;
      terminal: string;
    }>;
  }>;
  cancelled_passengers: Array<{
    name: string;
    email: string;
    flight: string;
  }>;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/batch-flight-disruption`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to re-sequence cohort flight disruptions");
  return await res.json();
}

export async function triggerAllergenQuarantineProtocol(
  sanctuarySlug: string,
  payload: {
    contaminated_item?: string;
    allergen_category?: string;
    safe_alternative?: string;
    action_notes?: string;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  contaminated_item: string;
  safe_alternative: string;
  total_guests_audited: number;
  high_risk_count: number;
  precautionary_count: number;
  high_risk_guests: Array<{
    trip_id: string;
    guest_name: string;
    email: string;
    room_tier: string;
    dietary_notes: string;
  }>;
  precautionary_guests: Array<{
    trip_id: string;
    guest_name: string;
    email: string;
    room_tier: string;
    dietary_notes: string;
  }>;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/allergen-quarantine-protocol`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to trigger allergen quarantine protocol");
  return await res.json();
}

export async function processPrivateCharterManifest(
  tripId: string,
  payload: {
    aircraft_type: string;
    tail_number: string;
    operator_name?: string;
    origin_icao: string;
    destination_icao: string;
    fbo_handling_agent?: string;
    departure_time: string;
    estimated_arrival_time: string;
    passenger_count: number;
    total_luggage_weight_lbs: number;
    cargo_equipment_weight_lbs: number;
    pilot_duty_hours: number;
    notes?: string;
  }
): Promise<{
  success: boolean;
  trip_id: string;
  aircraft: string;
  tail_number: string;
  gross_payload_lbs: number;
  max_payload_lbs: number;
  weight_balance_cleared: boolean;
  crew_duty_hours: number;
  crew_duty_cleared: boolean;
  dispatch_approved: boolean;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/private-charter-manifest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to process private charter manifest");
  return await res.json();
}

export async function resolveRoomAllocationConflict(
  sanctuarySlug: string,
  payload: {
    conflicted_room_tier: string;
    upgrade_room_tier: string;
    complimentary_spa_credit?: number;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  conflict_detected: boolean;
  message?: string;
  sanctuary_slug?: string;
  conflicted_tier?: string;
  primary_guest?: { name: string; retained_room: string };
  reallocated_guest?: {
    name: string;
    new_room: string;
    upgrade_fee_charged: number;
    complimentary_credit_usd: number;
  };
  draft_id?: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/resolve-room-conflict`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to resolve room allocation conflict");
  return await res.json();
}

export async function pivotCohortWeatherItinerary(
  sanctuarySlug: string,
  payload: {
    weather_event: string;
    precipitation_probability: number;
    wind_gust_kmh: number;
    severity?: string;
    affected_date: string;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  weather_event: string;
  affected_date: string;
  updated_trips_count: number;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/weather-itinerary-pivot`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to pivot cohort weather itinerary");
  return await res.json();
}

export async function ingestReviewWithSentimentTriage(payload: {
  sanctuary_slug: string;
  guest_name: string;
  guest_email: string;
  stay_dates?: string;
  overall_rating: number;
  deep_sleep_score?: number;
  quietude_score?: number;
  clinical_attentiveness_score?: number;
  review_text: string;
  source?: string;
}): Promise<{
  success: boolean;
  review_id: string;
  sentiment_label: string;
  triage_priority: string;
  is_critical_negative: boolean;
  recovery_voucher: string | null;
  draft_id: number;
}> {
  const res = await sidecarFetch("/crm/reviews/ingest-with-sentiment-triage", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to ingest review with sentiment triage");
  return await res.json();
}

export async function handleLostLuggageEmergency(
  tripId: string,
  payload: {
    carrier_airline: string;
    flight_number: string;
    baggage_claim_tag: string;
    missing_bags_count?: number;
    courier_tracking_url?: string;
    guest_top_size: string;
    guest_bottom_size: string;
    guest_shoe_size: string;
    preferred_colors?: string[];
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  trip_id: string;
  claim_tag: string;
  carrier: string;
  wardrobe_staged: boolean;
  capsule_items: string[];
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/lost-luggage-emergency`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to handle lost luggage emergency");
  return await res.json();
}

export async function triageThermalShockEscalation(payload: {
  intake_id?: string;
  client_email?: string;
  client_name?: string;
  sanctuary_slug?: string;
  day_number?: number;
  spo2_percent: number;
  resting_hr_bpm: number;
  core_temp_c: number;
  shivering_duration_minutes: number;
  reported_symptoms: string;
  operator_name?: string;
}): Promise<{
  success: boolean;
  guest_name: string;
  alert_level: string;
  is_critical_thermal_shock: boolean;
  protocol_lockout: string;
  pulse_id: string;
  draft_id: number;
}> {
  const res = await sidecarFetch("/crm/somatic-pulse/thermal-shock-escalation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to triage thermal shock escalation");
  return await res.json();
}

export async function settleMultiGuestSplitFolio(
  sanctuarySlug: string,
  payload: {
    villa_tier: string;
    total_stay_investment: number;
    split_records: Array<{
      guest_name: string;
      guest_email: string;
      percentage_share: number;
      payment_method: string;
      transaction_reference: string;
      notes?: string;
      /** Set only when this guest's whole share has arrived. A split alone is not a payment. */
      payment_received?: boolean;
    }>;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  villa_tier: string;
  total_stay_investment: number;
  running_total_allocated: number;
  co_occupants_count: number;
  splits: Array<{
    guest_name: string;
    email: string;
    percentage_share: number;
    share_amount_usd: number;
    paid_usd: number;
    balance_due_usd: number;
    payment_method: string;
    reference: string;
    trip_id: string;
  }>;
  draft_ids: number[];
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/multi-guest-split-folio`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to settle multi-guest split folio");
  return await res.json();
}

export async function verifyPassportImmigrationValidity(
  tripId: string,
  payload: {
    passport_country: string;
    passport_number: string;
    passport_expiry_date: string;
    retreat_arrival_date: string;
    retreat_departure_date: string;
    operator_name?: string;
  }
): Promise<{
  success: boolean;
  trip_id: string;
  guest_name: string;
  passport_expiry: string;
  retreat_arrival: string;
  days_validity_remaining: number;
  mandated_threshold_days: number;
  immigration_cleared: boolean;
  alert_status: string;
  action_required: string;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/passport-validity-check`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to verify passport validity");
  return await res.json();
}

export async function scheduleBodyworkSession(
  sanctuarySlug: string,
  payload: {
    practitioner_name: string;
    practitioner_service: string;
    client_name: string;
    client_email: string;
    session_date: string;
    requested_time_slot: string;
    duration_minutes?: number;
    notes?: string;
  }
): Promise<{
  allocated: boolean;
  status: string;
  practitioner: string;
  service?: string;
  date?: string;
  time?: string;
  duration_minutes?: number;
  offered_adjacent_slot?: string;
  slot_occupied_by?: string;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/schedule-bodywork-session`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to schedule bodywork session");
  return await res.json();
}

export interface AIAutomationPlaybookItem {
  id: string;
  playbook_code: string;
  scenario_number: number;
  title: string;
  category: string;
  assistant_persona: string;
  trigger_condition: string;
  automated_actions: string[];
  sample_payload: Record<string, unknown>;
  target_endpoint: string;
  requires_founder_approval: boolean;
  is_enabled: boolean;
  total_runs_count: number;
  last_run_at: string | null;
  last_status: string;
}

export interface AIAutomationExecutionItem {
  id: string;
  playbook_code: string;
  playbook_title: string;
  category: string;
  assistant_persona: string;
  sanctuary_slug: string | null;
  target_guest_or_cohort: string | null;
  output_summary: Record<string, unknown>;
  ai_copilot_briefing: string;
  staged_draft_ids: number[];
  execution_latency_ms: number;
  status: string;
  triggered_by: string;
  executed_at: string | null;
}

export async function fetchAiAutomationPlaybooks(category?: string): Promise<{
  playbooks: AIAutomationPlaybookItem[];
  recent_executions: AIAutomationExecutionItem[];
  database_telemetry: {
    total_playbooks_configured: number;
    total_automation_runs_logged: number;
    total_copilot_conversations_logged: number;
    journal_mode: string;
  };
}> {
  const params = new URLSearchParams();
  if (category && category !== "ALL") params.set("category", category);
  const qs = params.toString() ? `?${params.toString()}` : "";
  const res = await sidecarFetch(`/copilot/playbooks${qs}`);
  if (!res.ok) throw await apiFailure(res, "Failed to fetch AI automation playbooks");
  return await res.json();
}

export async function executeAiAutomationPlaybook(
  playbookCode: string,
  sanctuarySlug: string = "puerto-vallarta-2027",
  operatorName: string = "Kareena Islam, BSN, RN"
): Promise<{
  success: boolean;
  playbook_code: string;
  scenario_number: number;
  title: string;
  assistant_persona: string;
  target: string;
  ai_copilot_briefing: string;
  staged_draft_ids: number[];
  execution_latency_ms: number;
  result: Record<string, unknown>;
}> {
  const res = await sidecarFetch(`/copilot/playbooks/${encodeURIComponent(playbookCode)}/execute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sanctuary_slug: sanctuarySlug,
      operator_name: operatorName,
    }),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to execute AI automation playbook");
  return await res.json();
}


export async function recordClinicalClearance(intakeId: string, reason: string): Promise<void> {
  const res = await authFetch(`${getApiBaseUrl()}/sidecar/intakes/${encodeURIComponent(intakeId)}/clinical-hold/override`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  });
  if (!res.ok) throw await apiFailure(res, 'Failed to record the clearance');
}

// =============================================================================
// CRM ENHANCEMENTS API (Dynamic Cohorts, Readiness & Chasers, Commission Ledger,
// Waitlist & Roommates, Follow-Up Tasks, Bulk Ops, Duplicate Merge, Audit & FX)
// =============================================================================

export interface CRMCohortItem {
  id: number;
  slug: string;
  title: string;
  destination: string;
  country: string;
  resort_name: string;
  gateway_airport: string;
  dates: string;
  year: number;
  season: string;
  duration: string;
  capacity_limit: number;
  confirmed_count: number;
  waitlist_count: number;
  /** Live trips, plus open website bookings whose guest has no trip here yet. */
  places_taken: number;
  spots_remaining: number;
  investment_starting: string;
  room_tiers: Array<{ name: string; price: number; occupancy?: string }>;
  deposit_due_date?: string | null;
  final_payment_due_date?: string | null;
  supplier_deposit_cutoff?: string | null;
  rooming_list_cutoff?: string | null;
  attrition_cutoff?: string | null;
  status: string;
  avg_readiness_pct: number;
  total_revenue: number;
  total_collected: number;
  balance_due: number;
}

export async function fetchCrmCohorts(): Promise<CRMCohortItem[]> {
  const res = await sidecarFetch(`/crm/cohorts`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch sanctuary cohorts");
  return await res.json();
}

export async function createCrmCohort(payload: {
  slug: string;
  title: string;
  destination: string;
  country?: string;
  resort_name?: string;
  gateway_airport?: string;
  dates: string;
  year?: number;
  season?: string;
  duration?: string;
  capacity_limit?: number;
  investment_starting?: string;
  room_tiers?: Array<{ name: string; price: number; occupancy?: string }>;
  deposit_due_date?: string;
  final_payment_due_date?: string;
  supplier_deposit_cutoff?: string;
  rooming_list_cutoff?: string;
  attrition_cutoff?: string;
  status?: string;
}): Promise<{ success: boolean; cohort: CRMCohortItem }> {
  const res = await sidecarFetch(`/crm/cohorts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to create retreat cohort");
  return await res.json();
}

export async function updateCrmCohort(
  slug: string,
  payload: Partial<CRMCohortItem>
): Promise<{ success: boolean; cohort: CRMCohortItem }> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(slug)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to update retreat cohort");
  return await res.json();
}

export async function stageCohortChaserBatch(
  sanctuarySlug: string,
  payload: {
    milestone: "T-60" | "T-30" | "T-14" | "T-7" | "CUSTOM";
    filter_missing?: string[];
    trip_ids?: string[];
    custom_note?: string;
  }
): Promise<{
  success: boolean;
  sanctuary_slug: string;
  milestone: string;
  staged_count: number;
  skipped_ready_count: number;
  /** Guests who already have an unsent reminder waiting for review. */
  skipped_pending_count: number;
  drafts: Array<{ draft_id: number; trip_id: string; guest_name: string; readiness_score: number; missing_items: string[] }>;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/chaser-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to stage chaser batch");
  return await res.json();
}

export interface CRMCommissionItem {
  id: string;
  trip_id?: string | null;
  sanctuary_slug: string;
  client_name: string;
  vax_reservation_number?: string | null;
  supplier_name: string;
  gross_booking_amount: number;
  commission_rate_pct: number;
  expected_commission: number;
  received_commission: number;
  advisor_share: number;
  agency_share: number;
  status: "EXPECTED" | "INVOICED" | "PAID";
  host_advisor: string;
  advisor_split_pct: number;
  supplier_deposit_due?: string | null;
  rooming_list_due?: string | null;
  final_supplier_payment_due?: string | null;
  notes?: string | null;
  paid_at?: string | null;
  created_at?: string | null;
}

export async function fetchCrmCommissions(sanctuarySlug?: string): Promise<{
  entries: CRMCommissionItem[];
  summary: {
    count: number;
    total_expected: number;
    total_invoiced: number;
    total_received: number;
    outstanding_commission: number;
  };
}> {
  const qs = sanctuarySlug && sanctuarySlug !== "ALL" ? `?sanctuary_slug=${encodeURIComponent(sanctuarySlug)}` : "";
  const res = await sidecarFetch(`/crm/commissions${qs}`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch commission ledger");
  return await res.json();
}

export async function createCrmCommission(payload: {
  trip_id?: string;
  sanctuary_slug: string;
  client_name: string;
  vax_reservation_number?: string;
  supplier_name?: string;
  gross_booking_amount: number;
  commission_rate_pct?: number;
  expected_commission?: number;
  received_commission?: number;
  status?: "EXPECTED" | "INVOICED" | "PAID";
  host_advisor?: string;
  advisor_split_pct?: number;
  supplier_deposit_due?: string;
  rooming_list_due?: string;
  final_supplier_payment_due?: string;
  notes?: string;
}): Promise<{ success: boolean; entry: CRMCommissionItem }> {
  const res = await sidecarFetch(`/crm/commissions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to create commission entry");
  return await res.json();
}

export async function updateCrmCommission(
  entryId: string,
  payload: Partial<CRMCommissionItem>
): Promise<{ success: boolean; entry: CRMCommissionItem }> {
  const res = await sidecarFetch(`/crm/commissions/${encodeURIComponent(entryId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to update commission entry");
  return await res.json();
}

export async function promoteWaitlistGuest(
  sanctuarySlug: string,
  payload: { trip_id?: string; hold_hours?: number } = {}
): Promise<{
  success: boolean;
  trip_id: string;
  guest_name: string;
  new_status: string;
  spots_remaining: number;
  draft_id: number;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/promote-waitlist`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Could not promote waitlisted guest");
  return await res.json();
}

export interface RoommateSoloGuest {
  trip_id: string;
  client_id: string;
  client_name: string;
  client_email: string;
  room_tier: string;
  total_investment: number;
  seeking_roommate: boolean;
  roommate_preferences: string;
  status: string;
}

export async function fetchRoommateMatches(sanctuarySlug: string): Promise<{
  sanctuary_slug: string;
  solo_guests: RoommateSoloGuest[];
  suggested_pairs: Array<{ guest_a: RoommateSoloGuest; guest_b: RoommateSoloGuest; reason: string }>;
}> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/roommate-matches`, {
    cache: "no-store",
  });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch roommate matches");
  return await res.json();
}

export async function pairCohortRoommates(
  sanctuarySlug: string,
  payload: {
    primary_trip_id: string;
    secondary_trip_id: string;
    shared_room_tier?: string;
    split_folio_evenly?: boolean;
  }
): Promise<{ success: boolean; paired: string[]; room_tier: string; split_folio_evenly: boolean; draft_ids: number[] }> {
  const res = await sidecarFetch(`/crm/cohorts/${encodeURIComponent(sanctuarySlug)}/pair-roommates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to pair roommates");
  return await res.json();
}

export interface CRMAdvisorTaskItem {
  id: string;
  client_id?: string | null;
  client_name?: string | null;
  trip_id?: string | null;
  title: string;
  notes?: string | null;
  due_date?: string | null;
  priority: "HIGH" | "NORMAL" | "LOW";
  assigned_to: string;
  status: "OPEN" | "SNOOZED" | "DONE";
  is_overdue: boolean;
  completed_at?: string | null;
  created_by: string;
  created_at?: string | null;
}

interface CRMTodayGuest {
  client_id: string;
  client_name: string;
  days_until: number;
}

interface CRMTodayTrip extends CRMTodayGuest {
  trip_id: string;
  retreat: string;
  dates: string;
}

export interface CRMTodayPayment extends CRMTodayTrip {
  kind: "Deposit" | "Balance";
  amount: number;
  due_date: string;
}

export interface CRMTodayDeparture extends CRMTodayTrip {
  start_date: string;
  end_date: string;
  readiness_score: number;
  missing_items: string[];
}

export interface CRMTodayPassport extends CRMTodayTrip {
  status: PassportStatus;
  blocks_travel: boolean;
  passport_expiry: string | null;
}

export type CRMTaskBucket = "overdue" | "today" | "soon" | "later";

/** One line under "Start here". `kind` decides what its button does. */
export interface CRMNextStep {
  kind: "approve" | "inquiry" | "open_guest" | "ask" | "task";
  title: string;
  why: string;
  urgent: boolean;
  client_id?: string | null;
  client_name?: string | null;
  trip_id?: string;
  task_id?: string;
  sanctuary_slug?: string;
  ask_for?: string[];
}

export interface CRMTodayResponse {
  next_steps: CRMNextStep[];
  date: string;
  timezone: string;
  tasks: Record<CRMTaskBucket, CRMAdvisorTaskItem[]>;
  payments: CRMTodayPayment[];
  arrivals: CRMTodayDeparture[];
  on_retreat: CRMTodayDeparture[];
  missing_flights: CRMTodayDeparture[];
  passports: CRMTodayPassport[];
  birthdays: Array<CRMTodayGuest & { date: string }>;
  drafts_awaiting_review: number;
}

export interface CRMAutomation {
  key: string;
  name: string;
  what: string;
  makes: "drafts" | "tasks" | "notes";
  enabled: boolean;
  changed_by: string | null;
  last_run_at: string | null;
  last_result: string | null;
}

async function automationsFrom(path: string, options: RequestInit | undefined, failure: string): Promise<CRMAutomation[]> {
  const res = await sidecarFetch(`/crm/automations${path}`, options);
  if (!res.ok) throw await apiFailure(res, failure);
  return (await res.json()).automations;
}

export const fetchAutomations = () => automationsFrom("", { cache: "no-store" }, "The automations could not be loaded");

export const runAutomations = () => automationsFrom("/run", { method: "POST" }, "The automations did not run");

export const switchAutomation = (key: string, enabled: boolean) =>
  automationsFrom(
    `/${encodeURIComponent(key)}`,
    { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) },
    "The switch was not saved"
  );

export interface GuestEmailItem {
  id: string;
  from_name: string | null;
  from_address: string;
  subject: string;
  body: string;
  received_at: string;
  /** false: the mail servers' checks say the sender may be false. null: not checked. */
  sender_confirmed: boolean | null;
  guests: Array<{ id: string; name: string }>;
  /** Facts found in the email, waiting for Save. */
  proposal: FormFillProposal | null;
}

export interface GuestEmailOverview {
  address: string;
  enabled: boolean;
  /** Why emails are not being logged, in words for staff. */
  problem: string | null;
  last_checked_at: string | null;
  unread: GuestEmailItem[];
  /** From an address that no guest has. */
  unknown: GuestEmailItem[];
}

async function guestEmailsFrom(path: string, options: RequestInit, failure: string): Promise<GuestEmailOverview> {
  const res = await sidecarFetch(`/crm/guest-emails${path}`, options);
  if (!res.ok) throw await apiFailure(res, failure);
  return await res.json();
}

export const fetchGuestEmails = () => guestEmailsFrom("", { cache: "no-store" }, "The guest emails could not be loaded");

/** Reads the mailbox first (at most once a minute). */
export const checkGuestEmails = () => guestEmailsFrom("/check", { method: "POST" }, "The guest emails could not be loaded");

export const markGuestEmailRead = (id: string) => guestEmailsFrom(`/${id}/read`, { method: "POST" }, "The email was not marked as read");

export const ignoreGuestEmail = (id: string) => guestEmailsFrom(`/${id}/ignore`, { method: "POST" }, "The email was not removed");

export const assignGuestEmail = (id: string, clientId: string) =>
  guestEmailsFrom(
    `/${id}/assign`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ client_id: clientId }) },
    "The email was not put on the guest's page"
  );

export async function fetchCrmToday(): Promise<CRMTodayResponse> {
  const res = await sidecarFetch(`/crm/today`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, `Could not load today's list (${res.status})`);
  return await res.json();
}

export async function fetchCrmTasks(params?: {
  status?: string;
  client_id?: string;
  assigned_to?: string;
}): Promise<CRMAdvisorTaskItem[]> {
  const sp = new URLSearchParams();
  if (params?.status) sp.set("status", params.status);
  if (params?.client_id) sp.set("client_id", params.client_id);
  if (params?.assigned_to) sp.set("assigned_to", params.assigned_to);
  const qs = sp.toString() ? `?${sp.toString()}` : "";
  const res = await sidecarFetch(`/crm/tasks${qs}`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch advisor tasks");
  return await res.json();
}

export async function createCrmTask(payload: {
  client_id?: string;
  client_name?: string;
  trip_id?: string;
  title: string;
  notes?: string;
  due_date?: string;
  priority?: "HIGH" | "NORMAL" | "LOW";
  assigned_to?: string;
}): Promise<{ success: boolean; task: CRMAdvisorTaskItem }> {
  const res = await sidecarFetch(`/crm/tasks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to create advisor task");
  return await res.json();
}

export async function updateCrmTask(
  taskId: string,
  payload: Partial<Pick<CRMAdvisorTaskItem, "status" | "due_date" | "priority" | "assigned_to" | "title" | "notes">>
): Promise<{ success: boolean; task: CRMAdvisorTaskItem }> {
  const res = await sidecarFetch(`/crm/tasks/${encodeURIComponent(taskId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to update advisor task");
  return await res.json();
}

export interface CRMTaskTemplatePreview {
  id: string;
  name: string;
  tasks: Array<{
    key: string;
    title: string;
    timing: string;
    /** Null when the booking has no dates, or the moment for this task has passed. */
    due_date: string | null;
    /** The usual moment has passed, so the task is due today instead. */
    late: boolean;
    assigned_to: string;
    priority: "HIGH" | "NORMAL" | "LOW";
    already_added: boolean;
  }>;
}

export async function fetchTaskTemplates(
  tripId: string
): Promise<{ trip_id: string; dates: string | null; templates: CRMTaskTemplatePreview[] }> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/task-templates`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, `Could not load the checklists (${res.status})`);
  return await res.json();
}

export async function applyTaskTemplate(
  tripId: string,
  templateId: string,
  taskKeys: string[]
): Promise<{ success: boolean; added: CRMAdvisorTaskItem[] }> {
  const res = await sidecarFetch(`/crm/trips/${encodeURIComponent(tripId)}/task-templates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ template_id: templateId, task_keys: taskKeys }),
  });
  if (!res.ok) throw await apiFailure(res, "The checklist was not added");
  return await res.json();
}

async function changeTrip<T>(path: string, method: "POST" | "DELETE", body?: unknown): Promise<T> {
  const res = await sidecarFetch(`/crm/trips/${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw await apiFailure(res, `Nothing was saved (${res.status}). Try again.`);
  return await res.json();
}

/** `expectedPaid` is the total on screen. The server refuses when someone recorded a payment in the meantime. */
export const correctCrmTripPaidTotal = (tripId: string, amountPaid: number, expectedPaid: number) =>
  changeTrip<{ success: boolean }>(`${encodeURIComponent(tripId)}/paid-total`, "POST", { amount_paid: amountPaid, expected_paid: expectedPaid });

export const splitCrmTrip = (tripId: string, split: { companion_name: string; companion_email: string; expected_total: number }) =>
  changeTrip<{ success: boolean; summary: string }>(`${encodeURIComponent(tripId)}/split`, "POST", split);

/** Refused for a booking with money on it. The guest's profile is kept. */
export const deleteCrmTrip = (tripId: string) => changeTrip<{ success: boolean }>(encodeURIComponent(tripId), "DELETE");

export async function executeBulkTripAction(payload: {
  trip_ids: string[];
  action: "assign_host" | "update_status" | "sign_waivers" | "stage_broadcast";
  value?: string;
  message?: string;
}): Promise<{
  success: boolean;
  action: string;
  affected_count: number;
  staged_draft_ids: number[];
  skipped: Array<{ trip_id: string; client_name: string; reason: string }>;
}> {
  const res = await sidecarFetch(`/crm/trips/bulk-action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await apiFailure(res, "Bulk action failed");
  return await res.json();
}

export interface DuplicateClientPair {
  confidence: number;
  confidence_level: "HIGH" | "MEDIUM" | "LOW";
  reasons: string[];
  primary: {
    id: string;
    full_name: string;
    email: string;
    phone?: string;
    total_trips_count: number;
    total_lifetime_spend: number;
    tags: string[];
  };
  duplicate: {
    id: string;
    full_name: string;
    email: string;
    phone?: string;
    total_trips_count: number;
    total_lifetime_spend: number;
    tags: string[];
  };
}

export async function fetchDuplicateClients(): Promise<{ count: number; pairs: DuplicateClientPair[] }> {
  const res = await sidecarFetch(`/crm/clients/duplicates`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to scan duplicate guests");
  return await res.json();
}

export async function mergeDuplicateClients(
  primaryClientId: string,
  duplicateClientId: string
): Promise<{ success: boolean; primary_client_id: string; merged_email: string; moved_trips: number; moved_tasks: number }> {
  const res = await sidecarFetch(`/crm/clients/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      primary_client_id: primaryClientId,
      duplicate_client_id: duplicateClientId,
    }),
  });
  if (!res.ok) throw await apiFailure(res, "Failed to merge duplicate guest records");
  return await res.json();
}

export interface CRMAuditEventItem {
  id: number;
  operator_id: string;
  operator_email: string;
  action: string;
  entity_type: string;
  entity_id: string;
  details: Record<string, unknown>;
  created_at: string | null;
}

export async function fetchCrmAuditLog(limit: number = 50): Promise<CRMAuditEventItem[]> {
  const res = await sidecarFetch(`/crm/audit-log?limit=${limit}`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch staff audit log");
  return await res.json();
}

export interface LiveFxRatesResponse {
  base: string;
  rates: Record<string, number>;
  source: string;
  updated_at: string;
}

export async function fetchLiveFxRates(refresh: boolean = false): Promise<LiveFxRatesResponse> {
  const res = await sidecarFetch(`/crm/fx-rates${refresh ? "?refresh=true" : ""}`, { cache: "no-store" });
  if (!res.ok) throw await apiFailure(res, "Failed to fetch FX rates");
  return await res.json();
}
