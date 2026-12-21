"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Users,
  Search,
  RefreshCw,
  Plane,
  CreditCard,
  CheckCircle2,
  Sparkles,
  Mail,
  Compass,
  FileCheck2,
  SendHorizontal,
  ChevronDown,
  ChevronUp,
  Layers,
  ArrowRight,
  User,
  HeartPulse,
  ShieldCheck,
  UserPlus,
  Bot,
  Plus,
  Edit3,
  CalendarPlus,
  SlidersHorizontal,
  FileSpreadsheet,
  X,
  ExternalLink,
} from "lucide-react";
import {
  fetchCrmClients,
  fetchCrmTrips,
  fetchCrmClientDetail,
  fetchCrmTripDetail,
  automateCrmTripOutreach,
  atomicReserveSanctuaryCohort,
  executeCopilotCrmAction,
  approveEmailAction,
  fetchCrmCohorts,
  fetchCrmTasks,
  updateCrmTask,
  fetchDuplicateClients,
  mergeDuplicateClients,
  fetchCrmAuditLog,
  CRMClientItem,
  CRMTripItem,
  CRMCohortItem,
  CRMAdvisorTaskItem,
  DuplicateClientPair,
  CRMAuditEventItem,
  CRMClientDetailResponse,
  CRMTripDetailResponse,
} from "@/lib/sidecar-api";
import { authFetch } from "@/lib/auth-fetch";
import AttendeeSpreadsheetTab from "@/components/portal/crm/AttendeeSpreadsheetTab";
import CohortCommandTab from "@/components/portal/crm/CohortCommandTab";
import BillingFolioTab from "@/components/portal/crm/BillingFolioTab";
import dynamic from "next/dynamic";
import { GuestDetailDrawer } from "@/components/portal/crm/GuestDetailDrawer";
import { onFormFill } from "@/lib/portal-form-bus";

const ClientFormModal = dynamic(() => import("@/components/portal/crm/ClientFormModal"), { ssr: false });
const TripBuilderModal = dynamic(() => import("@/components/portal/crm/TripBuilderModal"), { ssr: false });
const VaxReservationImporterModal = dynamic(() => import("@/components/portal/crm/VaxReservationImporterModal"), { ssr: false });

export default function NativeTravelCRMPage() {
  const [activeTab, setActiveTab] = useState<"attendees" | "cohorts" | "billing">("attendees");
  const [guestViewMode, setGuestViewMode] = useState<"table" | "cards">("table");
  const [cohortFilterSlug, setCohortFilterSlug] = useState<string>("ALL");
  const [initialRosterSearch, setInitialRosterSearch] = useState<string>("");

  useEffect(() => {
    if (typeof window !== "undefined") {
      if (window.innerWidth < 768) {
        setGuestViewMode("cards");
      }
      const params = new URLSearchParams(window.location.search);
      const q = params.get("search");
      if (q) setInitialRosterSearch(q);
      const openGuest = params.get("open_guest");
      if (openGuest) {
        handleOpenClientDetail(openGuest);
      }
    }
  }, []);
  const [clients, setClients] = useState<CRMClientItem[]>([]);
  const [trips, setTrips] = useState<CRMTripItem[]>([]);
  const [cohorts, setCohorts] = useState<CRMCohortItem[]>([]);
  const [openTasks, setOpenTasks] = useState<CRMAdvisorTaskItem[]>([]);
  const [duplicatePairs, setDuplicatePairs] = useState<DuplicateClientPair[]>([]);
  const [auditEvents, setAuditEvents] = useState<CRMAuditEventItem[]>([]);
  const [showDuplicatesPanel, setShowDuplicatesPanel] = useState(false);
  const [showAuditPanel, setShowAuditPanel] = useState(false);
  const [showTasksPanel, setShowTasksPanel] = useState(false);
  const [mergingPairKey, setMergingPairKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [syncError, setSyncError] = useState<string | null>(null);

  // Keep a background/cached snapshot to avoid blanking UI during re-fetches
  const [isRefreshing, setIsRefreshing] = useState(false);
  const dataLoadedRef = useRef(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // General CRM Modals
  const [clientModalOpen, setClientModalOpen] = useState(false);
  const [clientToEdit, setClientToEdit] = useState<CRMClientItem | null>(null);

  const [tripModalOpen, setTripModalOpen] = useState(false);
  const [tripToEdit, setTripToEdit] = useState<CRMTripItem | null>(null);
  const [preselectedClientId, setPreselectedClientId] = useState<string | undefined>(undefined);
  const [vaxModalOpen, setVaxModalOpen] = useState(false);

  // Selected detail drawer
  const [selectedClientDetail, setSelectedClientDetail] = useState<CRMClientDetailResponse | null>(null);
  const [loadingClientDetail, setLoadingClientDetail] = useState(false);

  // Operational Lens State
  const [spreadsheetLens, setSpreadsheetLens] = useState<
    "ALL" | "ALERTS" | "BALANCE_DUE" | "MISSING_FLIGHT"
  >("ALL");

  // Automation state
  const [automatingTripId, setAutomatingTripId] = useState<string | null>(null);
  const [automationFeedback, setAutomationFeedback] = useState<string | null>(null);

  const loadData = useCallback(async (silent = false) => {
    if (!silent && !dataLoadedRef.current) {
      setLoading(true);
    } else {
      setIsRefreshing(true);
    }
    try {
      const [clientsData, tripsData, cohortsData, tasksData] = await Promise.all([
        fetchCrmClients(searchQuery.trim() || undefined),
        fetchCrmTrips(),
        fetchCrmCohorts().catch(() => []),
        fetchCrmTasks({ status: "OPEN" }).catch(() => []),
      ]);
      setClients(clientsData);
      setTrips(tripsData);
      setCohorts(cohortsData);
      setOpenTasks(tasksData);
      setSyncError(null);
      dataLoadedRef.current = true;
    } catch (err) {
      console.error("Failed to load native CRM data:", err);
      setSyncError(err instanceof Error ? err.message : "Database connection error");
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  }, [searchQuery]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Compares guests across the whole CRM, so it runs on opening the page and after a merge, not on every refresh.
  const loadDuplicates = useCallback(async () => {
    const res = await fetchDuplicateClients().catch(() => null);
    if (res) setDuplicatePairs(res.pairs || []);
  }, []);

  useEffect(() => {
    fetchDuplicateClients()
      .then((res) => setDuplicatePairs(res.pairs || []))
      .catch(() => null);
  }, []);

  useEffect(() => {
    const handleCrmUpdated = () => {
      loadData(true);
    };
    window.addEventListener("crm-updated", handleCrmUpdated);
    const unsubFormFill = onFormFill((proposal) => {
      loadData(true);
      if (proposal.target_tab === "billing" || proposal.form_type === "billing_folio") {
        setActiveTab("billing");
      } else if (proposal.target_tab === "attendees" || proposal.form_type === "attendee_row") {
        setActiveTab("attendees");
        setGuestViewMode("table");
      } else if (proposal.target_tab === "cohorts" || proposal.form_type === "cohort_update") {
        setActiveTab("cohorts");
      } else if (proposal.target_tab === "clients" || proposal.form_type === "client_form") {
        setActiveTab("attendees");
        setGuestViewMode("cards");
        if (proposal.form_type === "client_form") {
          setClientToEdit(null);
          setClientModalOpen(true);
        }
      } else if (proposal.form_type === "trip_builder") {
        setActiveTab("attendees");
        setTripToEdit(null);
        setTripModalOpen(true);
      } else if (proposal.form_type === "crm_mutation") {
        setAutomationFeedback(proposal.summary || "CRM record updated by KAI Assistant.");
      }
    });
    return () => {
      window.removeEventListener("crm-updated", handleCrmUpdated);
      unsubFormFill();
    };
  }, [loadData]);

  // Listen to Universal Copilot UI Commands (tab switches, modal launches, filter lenses, guest drawers)
  useEffect(() => {
    const handleCrmCommand = (e: Event) => {
      const ce = e as CustomEvent<Record<string, any>>;
      const cmd = ce.detail || {};
      if (cmd.crm_tab === "attendees" || cmd.crm_tab === "cohorts" || cmd.crm_tab === "billing") {
        setActiveTab(cmd.crm_tab);
      }
      if (cmd.view_mode === "table" || cmd.view_mode === "cards") {
        setGuestViewMode(cmd.view_mode);
      }
      if (
        cmd.lens === "ALL" ||
        cmd.lens === "ALERTS" ||
        cmd.lens === "BALANCE_DUE" ||
        cmd.lens === "MISSING_FLIGHT"
      ) {
        setActiveTab("attendees");
        setSpreadsheetLens(cmd.lens);
      } else if (cmd.lens === "PENDING_CLEARANCE") {
        setActiveTab("attendees");
        setSpreadsheetLens("ALERTS");
      }
      if (cmd.open_modal === "vax") {
        setVaxModalOpen(true);
      } else if (cmd.open_modal === "new_guest") {
        setClientToEdit(null);
        setClientModalOpen(true);
      } else if (cmd.open_modal === "new_trip") {
        setTripToEdit(null);
        setTripModalOpen(true);
      } else if (cmd.open_modal === "new_cohort") {
        setActiveTab("cohorts");
      } else if (cmd.open_modal === "duplicates") {
        setShowDuplicatesPanel(true);
      } else if (cmd.open_modal === "audit_log") {
        setShowAuditPanel(true);
        fetchCrmAuditLog(60).then(setAuditEvents).catch(() => null);
      }
      if (cmd.open_guest_id && typeof cmd.open_guest_id === "string") {
        handleOpenClientDetail(cmd.open_guest_id);
      }
      if (cmd.title) {
        setAutomationFeedback(`KAI Assistant: ${cmd.title}`);
      }
    };
    window.addEventListener("kai:crm:command", handleCrmCommand);
    return () => window.removeEventListener("kai:crm:command", handleCrmCommand);
  }, []);

  // Auto-dismiss floating toast notification after 4 seconds
  useEffect(() => {
    if (automationFeedback) {
      const timer = setTimeout(() => {
        setAutomationFeedback(null);
      }, 4000);
      return () => clearTimeout(timer);
    }
  }, [automationFeedback]);

  // Safe Escape-only dismissal (no accidental bare single-letter modal triggers for non-technical staff)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (vaxModalOpen) setVaxModalOpen(false);
        if (clientModalOpen) setClientModalOpen(false);
        if (tripModalOpen) setTripModalOpen(false);
        if (selectedClientDetail) setSelectedClientDetail(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedClientDetail, vaxModalOpen, clientModalOpen, tripModalOpen]);

  const handleOpenClientDetail = async (clientId: string) => {
    setLoadingClientDetail(true);
    try {
      const detail = await fetchCrmClientDetail(clientId);
      setSelectedClientDetail(detail);
    } catch (err) {
      console.error("Failed to fetch client detail:", err);
    } finally {
      setLoadingClientDetail(false);
    }
  };

  // 0-Hop: Jump straight into the Trip Editor instead of a read-only middleman modal
  const handleOpenTripDetail = async (tripId: string) => {
    const match = trips.find((t) => t.id === tripId || t.crm_trip_id === tripId);
    if (match) {
      setTripToEdit(match);
      setTripModalOpen(true);
      return;
    }
    try {
      const detail = await fetchCrmTripDetail(tripId);
      if (detail?.trip) {
        setTripToEdit(detail.trip as any);
        setTripModalOpen(true);
      }
    } catch (err) {
      console.error("Failed to open trip editor:", err);
    }
  };

  const handleInspectCompanion = async (companionName: string, companionId?: string) => {
    if (companionId) {
      await handleOpenClientDetail(companionId);
      return;
    }
    const cleanName = companionName.toLowerCase().trim();
    const matched = clients.find(
      (c) => c.full_name.toLowerCase().includes(cleanName) || cleanName.includes(c.full_name.toLowerCase())
    );
    if (matched) {
      await handleOpenClientDetail(matched.id);
    } else {
      setAutomationFeedback(`Companion record for '${companionName}' not found in active guest database.`);
    }
  };

  const handleAutomate = async (
    tripId: string,
    actionType: "draft_welcome" | "draft_packing_guide" | "draft_flight_coordination" | "draft_post_retreat_arc",
    label: string
  ) => {
    setAutomatingTripId(tripId);
    setAutomationFeedback(null);
    try {
      const res = await automateCrmTripOutreach(tripId, actionType, "Kareena Islam");
      setAutomationFeedback(
        `Automated "${label}" (Draft #${res.draft_id} staged in Action Review Queue for advisor approval).`
      );
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("drafts-updated"));
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Automation failed";
      setAutomationFeedback(`Notice: ${msg}`);
    } finally {
      setAutomatingTripId(null);
    }
  };

  // Metrics calculation
  const totalLifetimeSpend = clients.reduce((sum, c) => sum + (c.total_lifetime_spend || 0), 0);
  const activeFlightsCount = trips.filter(
    (t) => t.smart_flight && t.smart_flight.airline
  ).length;

  return (
    <div className="space-y-4">
      {/* Compact Header Strip */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <h1 className="font-serif text-2xl font-bold text-[#2D3E35] tracking-tight">
            Guests &amp; Bookings
          </h1>
          <span
            title={syncError || "Synced to database"}
            className={`w-2 h-2 rounded-full ${syncError ? "bg-rose-500" : "bg-emerald-500"}`}
          />
          {syncError && (
            <span className="text-[11px] font-medium text-rose-700">Sync error</span>
          )}
        </div>

        {/* Streamlined Primary Actions */}
        <div className="flex items-center gap-1.5 flex-wrap">
          {duplicatePairs.length > 0 && (
            <button
              type="button"
              onClick={() => setShowDuplicatesPanel((prev) => !prev)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold bg-rose-50 hover:bg-rose-100 text-rose-900 border border-rose-300 rounded-lg transition-colors cursor-pointer"
              title="Merge duplicate guest profiles"
            >
              <Users className="w-3.5 h-3.5" />
              <span>{duplicatePairs.length} Duplicate{duplicatePairs.length === 1 ? "" : "s"}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setTripToEdit(null);
              setPreselectedClientId(undefined);
              setTripModalOpen(true);
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold bg-[#2D3E35] text-[#FAF7F2] hover:bg-[#1f2c25] rounded-lg transition-colors cursor-pointer shadow-2xs"
          >
            <Plus className="w-3.5 h-3.5 text-[#D9967E]" />
            <span>New Booking</span>
          </button>

          <button
            type="button"
            onClick={() => setVaxModalOpen(true)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-emerald-800 text-white hover:bg-emerald-900 rounded-lg transition-colors cursor-pointer"
            title="Paste a VAX or supplier confirmation"
          >
            <Compass className="w-3.5 h-3.5 text-emerald-300" />
            <span>Paste VAX</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setClientToEdit(null);
              setClientModalOpen(true);
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-white hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
          >
            <UserPlus className="w-3.5 h-3.5 text-[#5C6B5E]" />
            <span>New Guest</span>
          </button>

          <button
            type="button"
            onClick={async () => {
              const next = !showAuditPanel;
              setShowAuditPanel(next);
              if (next) {
                const logs = await fetchCrmAuditLog(40).catch(() => []);
                setAuditEvents(logs);
              }
            }}
            className={`p-1.5 rounded-lg border transition-colors cursor-pointer ${
              showAuditPanel
                ? "bg-[#2D3E35] text-white border-[#2D3E35]"
                : "text-[#5C6B5E] hover:text-[#2D3E35] bg-white hover:bg-[#F2ECE4] border-[#E5DDD0]"
            }`}
            title="Staff Activity History"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={() => loadData(false)}
            disabled={loading || isRefreshing}
            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] bg-white hover:bg-[#F2ECE4] border border-[#E5DDD0] rounded-lg transition-colors cursor-pointer"
            title="Refresh"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading || isRefreshing ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* 0-Hop Cohort Capacity Filter Pills (instant roster filtering without tab switching) */}
      {cohorts.length > 0 && activeTab === "attendees" && (
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 text-xs">
          <button
            type="button"
            onClick={() => setCohortFilterSlug("ALL")}
            className={`px-3 py-1 rounded-full border font-medium whitespace-nowrap transition-colors cursor-pointer ${
              cohortFilterSlug === "ALL"
                ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]"
                : "bg-white text-[#5C6B5E] border-[#E5DDD0] hover:bg-[#F2ECE4]"
            }`}
          >
            All Retreats ({trips.length})
          </button>
          {cohorts.map((c) => {
            const booked = trips.filter((t) => t.sanctuary_slug === c.slug && (t.status || "").toUpperCase() !== "CANCELLED").length;
            const open = Math.max(0, (c.capacity_limit || 14) - booked);
            const active = cohortFilterSlug === c.slug;
            return (
              <button
                key={c.slug}
                type="button"
                onClick={() => setCohortFilterSlug(active ? "ALL" : c.slug)}
                className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border whitespace-nowrap transition-colors cursor-pointer ${
                  active
                    ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35] font-semibold"
                    : "bg-white text-[#2D3E35] border-[#E5DDD0] hover:bg-[#F2ECE4]"
                }`}
              >
                <span>{c.destination || c.title.split(" ")[0]}</span>
                <span className={`text-[10px] font-mono ${active ? "text-[#FAF7F2]/80" : "text-[#5C6B5E]"}`}>
                  {booked}/{c.capacity_limit || 14}
                </span>
                <span
                  className={`text-[10px] px-1.5 rounded-full font-semibold ${
                    open === 0
                      ? "bg-rose-100 text-rose-800"
                      : active
                      ? "bg-[#FAF7F2]/20 text-[#FAF7F2]"
                      : "bg-emerald-50 text-emerald-800"
                  }`}
                >
                  {open === 0 ? "Full" : `${open} open`}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {/* Duplicate Guest Detection & 1-Click Merge Panel */}
      {showDuplicatesPanel && (
        <div className="rounded-xl border border-rose-300 bg-rose-50/60 p-4 shadow-xs space-y-3 text-xs animate-in fade-in">
          <div className="flex items-center justify-between border-b border-rose-200 pb-2">
            <div className="font-bold text-[#2D3E35]">
              Possible Duplicate Guests ({duplicatePairs.length} candidate pair{duplicatePairs.length === 1 ? "" : "s"})
            </div>
            <button
              type="button"
              onClick={() => setShowDuplicatesPanel(false)}
              className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer"
            >
              Close
            </button>
          </div>
          {duplicatePairs.length === 0 ? (
            <p className="text-[#5C6B5E]">
              Clean database — no fuzzy duplicate guests detected by name, phone, or email handle.
            </p>
          ) : (
            <div className="space-y-2.5">
              {duplicatePairs.map((pair) => {
                const key = `${pair.primary.id}_${pair.duplicate.id}`;
                return (
                  <div
                    key={key}
                    className="p-3 rounded-xl bg-white border border-[#E5DDD0] flex flex-col md:flex-row md:items-center justify-between gap-3"
                  >
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 flex-1">
                      <div className="p-2.5 rounded-lg bg-emerald-50/60 border border-emerald-200">
                        <span className="text-[10px] font-mono font-bold uppercase text-emerald-800">Keep Primary</span>
                        <div className="font-bold text-[#2D3E35]">{pair.primary.full_name}</div>
                        <div className="text-[11px] text-[#5C6B5E]">{pair.primary.email} · {pair.primary.phone || "No phone"}</div>
                        <div className="text-[10px] text-emerald-800 mt-0.5">
                          {pair.primary.total_trips_count} trip(s) · ${pair.primary.total_lifetime_spend.toLocaleString()} LTV
                        </div>
                      </div>
                      <div className="p-2.5 rounded-lg bg-amber-50/60 border border-amber-200">
                        <span className="text-[10px] font-mono font-bold uppercase text-amber-800">Merge &amp; Delete</span>
                        <div className="font-bold text-[#2D3E35]">{pair.duplicate.full_name}</div>
                        <div className="text-[11px] text-[#5C6B5E]">{pair.duplicate.email} · {pair.duplicate.phone || "No phone"}</div>
                        <div className="text-[10px] text-amber-800 mt-0.5">
                          Match ({pair.confidence}%): {pair.reasons.join(", ")}
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={mergingPairKey === key}
                      onClick={async () => {
                        const confirmed = window.confirm(
                          `Merge ${pair.duplicate.full_name} (${pair.duplicate.email}) into ${pair.primary.full_name} (${pair.primary.email})?\n\n` +
                            `Trips, tasks, notes and documents move to ${pair.primary.email}. The ${pair.duplicate.email} profile is deleted, and this cannot be undone.`
                        );
                        if (!confirmed) return;
                        setMergingPairKey(key);
                        try {
                          const res = await mergeDuplicateClients(pair.primary.id, pair.duplicate.id);
                          setAutomationFeedback(
                            `Merged ${res.merged_email} into ${pair.primary.full_name} (${res.moved_trips} trip(s) & ${res.moved_tasks} task(s) preserved).`
                          );
                          await Promise.all([loadData(true), loadDuplicates()]);
                        } catch (err) {
                          setAutomationFeedback(`Notice: ${err instanceof Error ? err.message : "Merge failed"}`);
                        } finally {
                          setMergingPairKey(null);
                        }
                      }}
                      className="px-3.5 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white font-bold cursor-pointer shrink-0"
                    >
                      {mergingPairKey === key ? "Merging..." : "Merge"}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Staff Audit Trail Panel (Who Changed What & When) */}
      {showAuditPanel && (
        <div className="rounded-xl border border-[#E5DDD0] bg-white p-4 shadow-xs space-y-3 text-xs animate-in fade-in">
          <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-2">
            <div className="font-serif font-bold text-sm text-[#2D3E35] flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-emerald-700" />
              <span>Staff Audit Trail (Who Changed What &amp; When)</span>
            </div>
            <button
              type="button"
              onClick={() => setShowAuditPanel(false)}
              className="text-[#5C6B5E] hover:text-[#2D3E35] font-semibold cursor-pointer"
            >
              Close
            </button>
          </div>
          {auditEvents.length === 0 ? (
            <p className="text-[#5C6B5E]">No staff audit events recorded yet.</p>
          ) : (
            <div className="max-h-64 overflow-y-auto divide-y divide-[#E5DDD0]/60">
              {auditEvents.map((ev) => (
                <div key={ev.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="font-mono text-[10px] font-bold px-1.5 py-0.5 rounded bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35] mr-2">
                      {ev.action}
                    </span>
                    <span className="font-semibold text-[#2D3E35]">{ev.operator_email}</span>
                    <span className="text-[#5C6B5E] ml-1.5">
                      on {ev.entity_type} ({ev.entity_id.slice(0, 12)})
                    </span>
                  </div>
                  <span className="text-[10px] font-mono text-[#5C6B5E]">
                    {ev.created_at ? new Date(ev.created_at).toLocaleString() : ""}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Unified Workspace Tabs + Compact Clickable Metrics Strip */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5 bg-white px-3 py-2 rounded-xl border border-[#E5DDD0]">
        <div className="flex items-center gap-2 flex-wrap">
          <div className="flex bg-[#F2ECE4] rounded-lg p-0.5 text-xs border border-[#E5DDD0] gap-0.5">
            <button
              onClick={() => setActiveTab("attendees")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "attendees"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <FileSpreadsheet className="w-3.5 h-3.5 text-[#1A73E8]" />
              <span>Roster</span>
            </button>

            <button
              onClick={() => setActiveTab("cohorts")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "cohorts"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <Layers className="w-3.5 h-3.5 text-[#C07D63]" />
              <span>Cohorts</span>
            </button>

            <button
              onClick={() => setActiveTab("billing")}
              className={`px-3 py-1.5 rounded-md font-semibold transition-colors flex items-center gap-1.5 cursor-pointer ${
                activeTab === "billing"
                  ? "bg-white text-[#2D3E35] shadow-xs"
                  : "text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              <CreditCard className="w-3.5 h-3.5 text-emerald-700" />
              <span>Billing</span>
            </button>
          </div>

          {activeTab === "attendees" && (
            <div className="bg-[#FAF7F2] rounded-lg p-0.5 border border-[#E5DDD0] flex items-center text-[11px]">
              <button
                type="button"
                onClick={() => setGuestViewMode("table")}
                className={`px-2 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
                  guestViewMode === "table"
                    ? "bg-white text-[#2D3E35] shadow-xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
              >
                Table
              </button>
              <button
                type="button"
                onClick={() => setGuestViewMode("cards")}
                className={`px-2 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
                  guestViewMode === "cards"
                    ? "bg-white text-[#2D3E35] shadow-xs"
                    : "text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
              >
                Cards
              </button>
            </div>
          )}
        </div>

        {/* Single-Row Clickable Summary Metrics + Collapsible Tasks Toggle */}
        <div className="flex items-center gap-3 text-xs text-[#5C6B5E] flex-wrap">
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("cards");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
          >
            <strong className="text-[#2D3E35]">{clients.length}</strong> guests
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("ALL");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
          >
            <strong className="text-[#2D3E35]">{trips.length}</strong> bookings
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("BALANCE_DUE");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
            title="Filter balances due"
          >
            <strong className="text-emerald-800">
              ${totalLifetimeSpend.toLocaleString(undefined, { maximumFractionDigits: 0 })}
            </strong>{" "}
            tracked
          </button>
          <span className="text-[#E5DDD0]">·</span>
          <button
            type="button"
            onClick={() => {
              setActiveTab("attendees");
              setGuestViewMode("table");
              setSpreadsheetLens("MISSING_FLIGHT");
            }}
            className="hover:text-[#2D3E35] transition-colors cursor-pointer"
            title="Filter missing flights"
          >
            <strong className="text-[#2D3E35]">{activeFlightsCount}</strong> flights
          </button>
          {openTasks.length > 0 && (
            <>
              <span className="text-[#E5DDD0]">·</span>
              <button
                type="button"
                onClick={() => setShowTasksPanel((prev) => !prev)}
                className={`px-2 py-0.5 rounded-full text-[11px] font-semibold transition-colors cursor-pointer ${
                  openTasks.some((t) => t.is_overdue)
                    ? "bg-rose-50 text-rose-800 border border-rose-200"
                    : "bg-[#FAF7F2] text-[#2D3E35] border border-[#E5DDD0]"
                }`}
              >
                {openTasks.length} Task{openTasks.length === 1 ? "" : "s"}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Collapsible Advisor Follow-Up Tasks Drawer */}
      {showTasksPanel && openTasks.length > 0 && (
        <div className="rounded-xl border border-[#E5DDD0] bg-[#FAF7F2] p-3 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-[#2D3E35]">
              Open Advisor Tasks ({openTasks.length})
            </span>
            <button
              type="button"
              onClick={() => setShowTasksPanel(false)}
              className="text-[#5C6B5E] hover:text-[#2D3E35] font-medium cursor-pointer"
            >
              Hide
            </button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
            {openTasks.slice(0, 6).map((task) => (
              <div
                key={task.id}
                className={`p-2.5 rounded-lg bg-white border flex items-center justify-between gap-2 ${
                  task.is_overdue ? "border-rose-300" : "border-[#E5DDD0]"
                }`}
              >
                <div className="min-w-0">
                  <div className="font-semibold text-[#2D3E35] truncate">{task.title}</div>
                  <div className="text-[10px] text-[#5C6B5E] truncate">
                    {task.client_name ? `${task.client_name} · ` : ""}
                    {task.assigned_to} · Due {task.due_date || "Today"}
                    {task.is_overdue && <span className="ml-1 text-rose-700 font-bold">OVERDUE</span>}
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {task.client_id && (
                    <button
                      type="button"
                      onClick={() => handleOpenClientDetail(task.client_id!)}
                      className="px-2 py-1 rounded bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] text-[10px] font-semibold cursor-pointer"
                    >
                      Open
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={async () => {
                      await updateCrmTask(task.id, { status: "DONE" });
                      setOpenTasks((prev) => prev.filter((x) => x.id !== task.id));
                      setAutomationFeedback(`Completed task: ${task.title}`);
                    }}
                    className="px-2 py-1 rounded bg-emerald-700 hover:bg-emerald-800 text-white text-[10px] font-bold cursor-pointer"
                  >
                    Done
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB: ATTENDEE & VACATION SPREADSHEET OR GUEST CARDS */}
      {(activeTab === "attendees" && guestViewMode === "table") && (
        <AttendeeSpreadsheetTab
          clients={clients}
          trips={trips}
          cohorts={cohorts}
          initialLens={spreadsheetLens}
          externalSanctuaryFilter={cohortFilterSlug}
          initialSearch={initialRosterSearch}
          onRefreshData={loadData}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB 1: GROUP COHORTS & CRISIS AUTOMATIONS */}
      {activeTab === "cohorts" && (
        <CohortCommandTab
          trips={trips}
          cohorts={cohorts}
          onRefresh={loadData}
          onCohortsChanged={() => loadData(true)}
          onNotify={(msg) => setAutomationFeedback(msg)}
          clients={clients}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB 3: SANCTUARY PAY, MULTI-CURRENCY FX & SPLIT FOLIOS */}
      {activeTab === "billing" && (
        <BillingFolioTab
          trips={trips}
          onRefresh={loadData}
          onNotify={(msg) => setAutomationFeedback(msg)}
          clients={clients}
          onInspectGuest={(clientId) => handleOpenClientDetail(clientId)}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* TAB: GUEST DIRECTORY CARDS */}
      {(activeTab === "attendees" && guestViewMode === "cards") && (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2 bg-white px-3 py-2.5 rounded-xl border border-[#E5DDD0]">
            <div className="relative flex-1 max-w-xs">
              <Search className="w-3.5 h-3.5 text-[#5C6B5E] absolute left-3 top-2.5" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search guests… (/)"
                className="w-full pl-9 pr-8 py-1.5 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-2.5 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <span className="text-xs text-[#5C6B5E]">{clients.length} guests</span>
          </div>

          {clients.length === 0 ? (
            <div className="text-center py-12 bg-white rounded-xl border border-[#E5DDD0]">
              <p className="font-serif text-base font-bold text-[#2D3E35]">No Guests Found</p>
              <p className="text-xs text-[#5C6B5E] mt-1">Add a guest or clear your search filter.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {clients.map((client) => (
                <div
                  key={client.id}
                  onClick={() => handleOpenClientDetail(client.id)}
                  className="p-4 rounded-xl bg-white border border-[#E5DDD0] hover:border-[#2D3E35]/40 transition-colors space-y-2.5 cursor-pointer"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-serif font-bold text-sm text-[#2D3E35] truncate">
                        {client.full_name}
                      </div>
                      <div className="text-[11px] text-[#5C6B5E] truncate">
                        {client.email}{client.phone ? ` · ${client.phone}` : ""}
                      </div>
                    </div>
                    <span className="text-xs font-mono font-semibold text-emerald-800 shrink-0">
                      ${client.total_lifetime_spend.toLocaleString()}
                    </span>
                  </div>

                  {(client.dietary_requirements || client.health_notes) && (
                    <div className="text-[11px] text-amber-900 bg-amber-50/70 px-2.5 py-1.5 rounded-lg border border-amber-200/70 line-clamp-1">
                      {client.dietary_requirements || client.health_notes}
                    </div>
                  )}

                  <div className="pt-2 flex items-center justify-between border-t border-[#E5DDD0]/60 text-[11px] text-[#5C6B5E]">
                    <span>
                      {client.total_trips_count} trip{client.total_trips_count === 1 ? "" : "s"} ·{" "}
                      {client.passport_valid_6mo ? "Passport OK" : "Check Passport"}
                    </span>
                    <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        onClick={() => {
                          setClientToEdit(client);
                          setClientModalOpen(true);
                        }}
                        className="text-[#5C6B5E] hover:text-[#2D3E35] font-medium cursor-pointer"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => handleOpenClientDetail(client.id)}
                        disabled={loadingClientDetail}
                        className="font-semibold text-[#2D3E35] hover:text-emerald-800 cursor-pointer"
                      >
                        Open →
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 360-Degree Guest Dossier & Compliance Slide-Over Drawer */}
      {selectedClientDetail && (
        <GuestDetailDrawer
          detail={selectedClientDetail}
          onClose={() => setSelectedClientDetail(null)}
          onEditClient={(clientToEdit) => {
            setClientToEdit(clientToEdit);
            setClientModalOpen(true);
          }}
          onNewProposal={(clientId) => {
            setPreselectedClientId(clientId);
            setTripToEdit(null);
            setTripModalOpen(true);
          }}
          onAutomateTrip={(tripId, actionType, label) => handleAutomate(tripId, actionType as any, label)}
          automatingTripId={automatingTripId}
          onInspectCompanion={handleInspectCompanion}
          onRefreshData={loadData}
          onInspectTrip={(tripId) => handleOpenTripDetail(tripId)}
        />
      )}

      {/* Client Form Modal (Create & Edit) */}
      <ClientFormModal
        isOpen={clientModalOpen}
        onClose={() => setClientModalOpen(false)}
        onSuccess={(msg) => {
          setAutomationFeedback(msg);
          loadData();
        }}
        clientToEdit={clientToEdit}
      />

      {/* Trip Builder & Itinerary Editor Modal */}
      <TripBuilderModal
        isOpen={tripModalOpen}
        onClose={() => setTripModalOpen(false)}
        onSuccess={(msg) => {
          setAutomationFeedback(msg);
          loadData();
        }}
        clients={clients}
        tripToEdit={tripToEdit}
        preselectedClientId={preselectedClientId}
      />

      {/* VAX VacationAccess 1-Click Package Importer */}
      <VaxReservationImporterModal
        isOpen={vaxModalOpen}
        onClose={() => setVaxModalOpen(false)}
        clients={clients}
        onImported={(msg) => {
          setAutomationFeedback(msg);
          loadData(true);
        }}
      />

      {/* Floating Auto-Dismissing Toast Notification */}
      {automationFeedback && (
        <div className="fixed bottom-5 right-5 z-50 bg-[#2D3E35] text-[#FAF7F2] px-4 py-3 rounded-xl shadow-xl border border-[#3E5246] text-xs flex items-center space-x-3 animate-in fade-in slide-in-from-bottom-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span className="font-medium">{automationFeedback}</span>
          <button
            type="button"
            onClick={() => setAutomationFeedback(null)}
            className="text-stone-400 hover:text-white ml-2 cursor-pointer p-0.5 rounded transition-colors"
            aria-label="Dismiss Notification"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
