"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { 
  fetchPendingDrafts, 
  fetchDraftStats, 
  approveDraftAction, 
  discardDraftAction, 
  batchApproveDraftsAction,
  dispatchDraftsDigestWhatsApp,
  triggerPreDepartureMilestoneSweep,
  ApiActionDraft, 
  DraftStats 
} from "@/lib/sidecar-api";
import { 
  FileText, 
  CheckCircle2, 
  XCircle, 
  Clock, 
  Plane, 
  MessageSquare, 
  Calendar,
  Mail, 
  ShieldCheck, 
  FileDiff, 
  Star, 
  Handshake, 
  ArrowRight, 
  Check, 
  CheckCheck,
  Loader2, 
  RefreshCw, 
  Smartphone
} from "lucide-react";
import { ApiError, failureText } from "@/lib/api-error";
import { formatMoment } from "@/lib/crm-display";
import { askToConfirm, notify } from "@/lib/portal-dialog";
import { draftTypeLabel } from "./labels";
import ActionReviewModal from "./ActionReviewModal";

export default function DraftsQueuePage() {
  const [drafts, setDrafts] = useState<ApiActionDraft[]>([]);
  const [stats, setStats] = useState<DraftStats>({
    total_pending: 0,
    total_approved: 0,
    total_discarded: 0,
    total_all: 0,
    by_category: {}
  });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [batchApproving, setBatchApproving] = useState(false);
  const [sendingDigest, setSendingDigest] = useState(false);
  const [runningSweep, setRunningSweep] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("all");
  const [selectedDraft, setSelectedDraft] = useState<ApiActionDraft | null>(null);
  const [selectedConflict, setSelectedConflict] = useState<{ error_code?: string; message?: string; findings?: string[] } | null>(null);
  const [dispatchingId, setDispatchingId] = useState<number | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const loadRequest = useRef(0);

  const loadData = useCallback(async () => {
    const request = ++loadRequest.current;
    try {
      const [draftsData, statsData] = await Promise.all([fetchPendingDrafts("open", activeTab), fetchDraftStats()]);
      if (request !== loadRequest.current) return; // another tab was chosen meanwhile
      setDrafts(draftsData);
      setStats(statsData);
      setLoadError(null);
    } catch (err) {
      if (request === loadRequest.current) setLoadError(failureText(err, "The messages could not be loaded."));
    } finally {
      if (request === loadRequest.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [activeTab]);

  useEffect(() => {
    void loadData();
    window.addEventListener("drafts-updated", loadData);
    return () => window.removeEventListener("drafts-updated", loadData);
  }, [loadData]);

  const handleRefresh = () => {
    setRefreshing(true);
    void loadData();
  };

  /** Reloads this list, and the counts elsewhere in the portal. */
  const announceChange = () => window.dispatchEvent(new Event("drafts-updated"));

  const reportApproved = (draft: ApiActionDraft, result?: Record<string, unknown>) => {
    notify(`${draft.guest_name}: ${result?.action_taken || "approved"}`);
    announceChange();
  };

  const handleQuickApprove = async (e: React.MouseEvent, draft: ApiActionDraft) => {
    e.stopPropagation();
    setDispatchingId(draft.id);
    try {
      const res = await approveDraftAction(draft.id);
      reportApproved(draft, res.dispatch_result);
    } catch (err) {
      notify(failureText(err, "The message was not approved."), "error");
      if (err instanceof ApiError && err.status === 409) {
        setSelectedConflict(err.data ?? null);
        setSelectedDraft(draft);
      }
      announceChange();
    } finally {
      setDispatchingId(null);
    }
  };

  const handleQuickDiscard = async (e: React.MouseEvent, draft: ApiActionDraft) => {
    e.stopPropagation();
    const confirmed = await askToConfirm({
      title: `Discard this message for ${draft.guest_name}?`,
      body: "It will not be sent.",
      confirmLabel: "Discard",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await discardDraftAction(draft.id);
      notify(`The message for ${draft.guest_name} was discarded.`);
      announceChange();
    } catch (err) {
      notify(failureText(err, "The message was not discarded."), "error");
    }
  };

  const handleBatchApproveRoutine = async () => {
    const confirmed = await askToConfirm({
      title: "Approve and send all routine messages?",
      body: "These are email replies, booking confirmations and welcome letters. Health reviews, texts and staff notices stay here for your own look.",
      confirmLabel: "Approve and send",
    });
    if (!confirmed) return;
    setBatchApproving(true);
    try {
      const res = await batchApproveDraftsAction(undefined, "routine");
      notify(`Routine messages approved: ${res.approved_count}.`);
      if (res.failed_count) {
        const names = (res.failures ?? []).map((f) => f.guest_name).filter(Boolean).join(", ");
        notify(`Not sent: ${res.failed_count} (${names}). Open each one to see why.`, "error");
      }
      announceChange();
    } catch (err) {
      notify(failureText(err, "The routine messages were not approved."), "error");
    } finally {
      setBatchApproving(false);
    }
  };

  const handleSendWhatsAppDigest = async () => {
    setSendingDigest(true);
    try {
      const res = await dispatchDraftsDigestWhatsApp();
      notify(`Summary of ${res.pending_count} waiting messages sent to ${res.recipient}.`);
    } catch (err) {
      notify(failureText(err, "The WhatsApp summary was not sent."), "error");
    } finally {
      setSendingDigest(false);
    }
  };

  const handleRunMilestoneSweep = async () => {
    setRunningSweep(true);
    try {
      const res = await triggerPreDepartureMilestoneSweep({ dry_run: false });
      notify(`New reminders to review: ${res.staged_count}. Already written before: ${res.skipped_duplicates}.`);
      announceChange();
    } catch (err) {
      notify(failureText(err, "The reminders were not written."), "error");
    } finally {
      setRunningSweep(false);
    }
  };

  // The review window shows what went wrong itself, so a failure goes back to it with the edited text still there.
  const handleModalApprove = async (newContent: string, forceOverride?: boolean) => {
    if (!selectedDraft) return;
    try {
      const res = await approveDraftAction(selectedDraft.id, newContent, undefined, forceOverride);
      setSelectedDraft(null);
      reportApproved(selectedDraft, res.dispatch_result);
    } catch (err) {
      announceChange();
      throw err;
    }
  };

  const handleModalDiscard = async () => {
    if (!selectedDraft) return;
    await discardDraftAction(selectedDraft.id);
    setSelectedDraft(null);
    notify(`The message for ${selectedDraft.guest_name} was discarded.`);
    announceChange();
  };

  const getChannelIcon = (badge?: string) => {
    switch (badge) {
      case "travel": return <Plane className="w-5 h-5 text-sky-600" />;
      case "intake": return <Calendar className="w-5 h-5 text-emerald-600" />;
      case "sms": return <MessageSquare className="w-5 h-5 text-amber-600" />;
      case "email": return <Mail className="w-5 h-5 text-indigo-600" />;
      case "clinical": return <ShieldCheck className="w-5 h-5 text-rose-600" />;
      case "manifest": return <FileDiff className="w-5 h-5 text-purple-600" />;
      case "journal": return <Star className="w-5 h-5 text-amber-500" />;
      case "partner": return <Handshake className="w-5 h-5 text-teal-600" />;
      default: return <FileText className="w-5 h-5 text-[#5C6B5E]" />;
    }
  };

  const filterTabs = [
    { id: "all", label: "All", count: stats.total_pending },
    { id: "travel", label: "Flights and pickups", count: stats.by_category.travel || 0 },
    { id: "intake", label: "Inquiries and holds", count: stats.by_category.intake || 0 },
    { id: "email", label: "Emails", count: stats.by_category.email || 0 },
    { id: "sms", label: "Texts and WhatsApp", count: stats.by_category.sms || 0 },
    { id: "clinical", label: "Health", count: stats.by_category.clinical || 0 },
    { id: "manifest", label: "List checks", count: stats.by_category.manifest || 0 },
  ];


  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      
      {/* Header & Governance Stats Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center space-x-2">
            <h1 className="text-3xl font-serif text-[#2D3E35] tracking-tight">Messages to review</h1>
            <span className="text-xs px-2.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-medium">
              Nothing is sent without your approval
            </span>
          </div>
          <p className="text-sm text-[#5C6B5E] mt-1">
            Guest letters, flight updates and staff notices wait here until you approve them.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button 
            onClick={handleBatchApproveRoutine}
            disabled={batchApproving || stats.total_pending === 0}
            className="flex items-center space-x-1.5 px-3.5 py-2 text-xs font-medium text-white bg-[#2D3E35] hover:bg-[#1E2B24] rounded-xl transition-colors shadow-sm disabled:opacity-50"
            title="Approve email replies, confirmations and welcome letters at once"
          >
            {batchApproving ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <CheckCheck className="w-3.5 h-3.5 text-emerald-400" />
            )}
            <span>Approve routine messages</span>
          </button>

          <button 
            onClick={handleRunMilestoneSweep}
            disabled={runningSweep}
            className="flex items-center space-x-1.5 px-3.5 py-2 text-xs font-medium text-[#2D3E35] bg-amber-50 border border-amber-200 hover:bg-amber-100 rounded-xl transition-colors shadow-sm disabled:opacity-50"
            title="Write reminders for guests whose retreat starts in 60, 30, 14 or 7 days and who still owe something"
          >
            {runningSweep ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-amber-700" />
            ) : (
              <Clock className="w-3.5 h-3.5 text-amber-700" />
            )}
            <span>Write due reminders</span>
          </button>

          <button 
            onClick={handleSendWhatsAppDigest}
            disabled={sendingDigest}
            className="flex items-center space-x-1.5 px-3.5 py-2 text-xs font-medium text-emerald-900 bg-emerald-50 border border-emerald-200 hover:bg-emerald-100 rounded-xl transition-colors shadow-sm disabled:opacity-50"
            title="Send a summary of what is waiting to Kareena and Armaan on WhatsApp"
          >
            {sendingDigest ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-emerald-700" />
            ) : (
              <Smartphone className="w-3.5 h-3.5 text-emerald-600" />
            )}
            <span>WhatsApp summary</span>
          </button>

          <button 
            onClick={handleRefresh}
            disabled={refreshing}
            className="flex items-center space-x-1.5 px-3.5 py-2 text-xs font-medium text-[#2D3E35] bg-white border border-[#E5DDD0] rounded-xl hover:bg-[#FAF7F2] transition-colors shadow-sm disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin text-[#C07D63]' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Stats Summary Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl p-4 border border-[#E5DDD0] shadow-sm">
          <p className="text-xs text-[#5C6B5E] font-medium uppercase tracking-wider">Waiting for review</p>
          <p className="text-2xl font-serif font-bold text-[#2D3E35] mt-1">{stats.total_pending}</p>
          <div className="flex items-center space-x-1 text-[11px] text-amber-700 mt-1">
            <Clock className="w-3 h-3" />
            <span>{stats.total_failed ? `${stats.total_failed} could not be sent` : "Waiting for you"}</span>
          </div>
        </div>

        <div className="bg-white rounded-2xl p-4 border border-[#E5DDD0] shadow-sm">
          <p className="text-xs text-[#5C6B5E] font-medium uppercase tracking-wider">Approved</p>
          <p className="text-2xl font-serif font-bold text-emerald-800 mt-1">{stats.total_approved}</p>
          <div className="flex items-center space-x-1 text-[11px] text-emerald-700 mt-1">
            <Check className="w-3 h-3" />
            <span>All time</span>
          </div>
        </div>

        <div className="bg-white rounded-2xl p-4 border border-[#E5DDD0] shadow-sm">
          <p className="text-xs text-[#5C6B5E] font-medium uppercase tracking-wider">Flights and pickups</p>
          <p className="text-2xl font-serif font-bold text-sky-800 mt-1">{stats.by_category.travel || 0}</p>
          <div className="flex items-center space-x-1 text-[11px] text-sky-700 mt-1">
            <Plane className="w-3 h-3" />
            <span>For the air desk</span>
          </div>
        </div>

        <div className="bg-white rounded-2xl p-4 border border-[#E5DDD0] shadow-sm">
          <p className="text-xs text-[#5C6B5E] font-medium uppercase tracking-wider">Inquiries and holds</p>
          <p className="text-2xl font-serif font-bold text-indigo-800 mt-1">{stats.by_category.intake || 0}</p>
          <div className="flex items-center space-x-1 text-[11px] text-indigo-700 mt-1">
            <ShieldCheck className="w-3 h-3" />
            <span>Go into the CRM when approved</span>
          </div>
        </div>
      </div>

      <div className="bg-[#FAF7F2] border border-[#E5DDD0] rounded-2xl p-4 sm:p-5 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-start gap-3 flex-1">
          <div className="w-7 h-7 rounded-full bg-emerald-100 text-emerald-800 flex items-center justify-center font-bold text-xs shrink-0 mt-0.5">
            1
          </div>
          <div>
            <p className="text-xs font-bold text-[#2D3E35]">Kai writes a draft</p>
            <p className="text-[11px] text-[#5C6B5E]">Letters, reminders and flight notes are written when they are due or when you ask for them.</p>
          </div>
        </div>

        <div className="hidden md:block w-px h-10 bg-[#E5DDD0]" />

        <div className="flex items-start gap-3 flex-1">
          <div className="w-7 h-7 rounded-full bg-amber-100 text-amber-800 flex items-center justify-center font-bold text-xs shrink-0 mt-0.5">
            2
          </div>
          <div>
            <p className="text-xs font-bold text-[#2D3E35]">You read and edit it</p>
            <p className="text-[11px] text-[#5C6B5E]">Open a message to read it or change its wording.</p>
          </div>
        </div>

        <div className="hidden md:block w-px h-10 bg-[#E5DDD0]" />

        <div className="flex items-start gap-3 flex-1">
          <div className="w-7 h-7 rounded-full bg-teal-100 text-teal-800 flex items-center justify-center font-bold text-xs shrink-0 mt-0.5">
            3
          </div>
          <div>
            <p className="text-xs font-bold text-[#2D3E35]">You approve it</p>
            <p className="text-[11px] text-[#5C6B5E]">It is sent when you press Approve, and not before.</p>
          </div>
        </div>
      </div>

      {/* Category Tabs */}
      <div className="flex items-center space-x-1 border-b border-[#E5DDD0] overflow-x-auto pb-1 scrollbar-none">
        {filterTabs.map(tab => (
          <button
            key={tab.id}
            onClick={() => {
              if (tab.id === activeTab) return;
              setLoading(true);
              setActiveTab(tab.id);
            }}
            className={`flex items-center space-x-2 px-4 py-2.5 rounded-t-xl text-xs font-medium whitespace-nowrap transition-colors ${
              activeTab === tab.id
                ? "bg-white text-[#2D3E35] border-t-2 border-t-[#C07D63] border-x border-[#E5DDD0] shadow-sm font-semibold"
                : "text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-white/50"
            }`}
          >
            <span>{tab.label}</span>
            {tab.count > 0 && (
              <span className={`px-1.5 py-0.5 rounded-full text-[10px] font-semibold ${
                activeTab === tab.id ? "bg-[#2D3E35] text-white" : "bg-[#E5DDD0] text-[#5C6B5E]"
              }`}>
                {tab.count}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Drafts List */}
      {loading ? (
        <div className="flex flex-col items-center justify-center py-20 bg-white rounded-2xl border border-[#E5DDD0]">
          <div className="w-8 h-8 rounded-full border-3 border-[#C07D63] border-t-transparent animate-spin" />
          <p className="text-xs text-[#5C6B5E] mt-3">Loading messages…</p>
        </div>
      ) : loadError ? (
        <div role="alert" className="bg-rose-50 rounded-2xl border border-rose-200 p-8 text-center text-sm text-rose-900 space-y-3">
          <p>{loadError}</p>
          <button type="button" onClick={handleRefresh} className="font-semibold underline cursor-pointer">
            Try again
          </button>
        </div>
      ) : drafts.length === 0 ? (
        <div className="bg-white rounded-2xl border border-[#E5DDD0] p-16 text-center shadow-sm">
          <div className="w-14 h-14 bg-emerald-50 rounded-full flex items-center justify-center mx-auto mb-4 border border-emerald-100">
            <CheckCircle2 className="w-7 h-7 text-emerald-600" />
          </div>
          <h3 className="text-xl font-serif text-[#2D3E35] mb-2">All caught up</h3>
          <p className="text-sm text-[#5C6B5E] max-w-md mx-auto">
            Nothing here is waiting for you.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {drafts.map(draft => {
            const isExecuting = dispatchingId === draft.id;
            return (
              <div 
                key={draft.id} 
                className="bg-white rounded-2xl border border-[#E5DDD0] p-5 hover:shadow-md transition-all cursor-pointer flex flex-col md:flex-row md:items-center justify-between gap-4 group hover:border-[#C07D63]/50"
                onClick={() => {
                  setSelectedConflict(null);
                  setSelectedDraft(draft);
                }}
              >
                {/* Left: Icon & Description */}
                <div className="flex items-start space-x-4 flex-1">
                  <div className="p-3 bg-[#FAF7F2] border border-[#E5DDD0] rounded-xl shrink-0">
                    {getChannelIcon(draft.channel_badge)}
                  </div>
                  <div className="space-y-1 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-[#2D3E35]">
                        {draftTypeLabel(draft.type)}
                      </span>
                      <span className="text-[11px] px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-800 border border-emerald-200 font-medium">
                        {draft.channel_target || "Staff"}
                      </span>
                      {draft.status === "dispatch_failed" && (
                        <span className="text-[11px] px-2 py-0.5 rounded-full bg-rose-50 text-rose-800 border border-rose-200 font-semibold">
                          Not sent
                        </span>
                      )}
                      {draft.status === "dispatching" && (
                        <span className="text-[11px] px-2 py-0.5 rounded-full bg-sky-50 text-sky-800 border border-sky-200 font-semibold">
                          Sending
                        </span>
                      )}
                      <span className="text-[11px] text-[#738475]">
                        • {formatMoment(draft.created_at)}
                      </span>
                    </div>

                    <h4 className="text-base font-serif font-bold text-[#2D3E35]">
                      For: <span className="text-[#C07D63]">{draft.guest_name}</span>
                    </h4>

                    <p className="text-xs text-[#5C6B5E] line-clamp-2 leading-relaxed bg-[#FAF7F2]/60 p-2.5 rounded-lg border border-[#E5DDD0]/50 font-sans">
                      {draft.content}
                    </p>
                    {draft.status === "dispatch_failed" && draft.dispatch_error && (
                      <p className="text-xs text-rose-800">Why it was not sent: {draft.dispatch_error}</p>
                    )}
                  </div>
                </div>

                {/* Right: Actions */}
                <div className="flex items-center space-x-2 shrink-0 pt-2 md:pt-0 border-t md:border-t-0 border-[#E5DDD0]/60 justify-end">
                  <button
                    onClick={(e) => handleQuickDiscard(e, draft)}
                    className="p-2 text-[#738475] hover:text-rose-600 hover:bg-rose-50 rounded-xl transition-colors text-xs font-medium"
                    title="Discard this message"
                    aria-label="Discard this message"
                  >
                    <XCircle className="w-5 h-5" />
                  </button>

                  <button 
                    onClick={(e) => handleQuickApprove(e, draft)}
                    disabled={isExecuting}
                    className="flex items-center space-x-1.5 px-4 py-2 bg-[#2D3E35] text-[#FAF7F2] text-xs font-medium rounded-xl hover:bg-[#3d5347] transition-all shadow-sm hover:shadow active:scale-95 disabled:opacity-50"
                  >
                    {isExecuting ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        <span>Sending…</span>
                      </>
                    ) : (
                      <>
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                        <span>{draft.status === "dispatch_failed" ? "Try again" : "Approve and send"}</span>
                      </>
                    )}
                  </button>

                  <span className="text-xs font-medium text-[#C07D63] group-hover:translate-x-0.5 transition-transform flex items-center pl-1">
                    <ArrowRight className="w-4 h-4" />
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal */}
      {selectedDraft && (
        <ActionReviewModal 
          key={selectedDraft.id}
          draft={selectedDraft}
          initialConflict={selectedConflict}
          onClose={() => setSelectedDraft(null)}
          onApprove={handleModalApprove}
          onDiscard={handleModalDiscard}
        />
      )}
    </div>
  );
}
