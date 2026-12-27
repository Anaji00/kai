"use client";

import React, { useState, useEffect } from "react";
import {
  Send,
  Clock,
  CheckCircle2,
  RefreshCw,
  Sparkles,
  MessageSquare,
  ShieldCheck,
} from "lucide-react";
import { notify } from "@/lib/portal-dialog";
import { failureText } from "@/lib/api-error";
import {
  fetchSmsQueue,
  stageBroadcastCampaign,
  dispatchSms,
  SmsDispatch,
} from "@/lib/sidecar-api";
import { formatMoment } from "@/lib/crm-display";
import { STAFF_RETREATS } from "@/lib/staff-retreats";

export default function CampaignsPage() {
  const [dispatches, setDispatches] = useState<SmsDispatch[]>([]);
  const [filterType, setFilterType] = useState<string>("ALL");
  const [filterStatus, setFilterStatus] = useState<string>("ALL");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Broadcast Composer State
  const [campaignName, setCampaignName] = useState("");
  const [targetSegment, setTargetSegment] = useState("CONFIRMED");
  const [sanctuarySlug, setSanctuarySlug] = useState(STAFF_RETREATS[0].slug);
  const [messageBody, setMessageBody] = useState(
    ""
  );

  const [stagingBroadcast, setStagingBroadcast] = useState(false);
  const [dispatchingId, setDispatchingId] = useState<string | null>(null);
  const [dispatchSuccessMsg, setDispatchSuccessMsg] = useState<string | null>(null);

  const loadQueue = async () => {
    setLoading(true);
    try {
      const data = await fetchSmsQueue(filterStatus, filterType);
      setDispatches(data);
      setLoadError(null);
    } catch (e) {
      setLoadError(failureText(e, "The texts did not load."));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    const fetchQueue = async () => {
      try {
        const data = await fetchSmsQueue(filterStatus, filterType);
        if (active) {
          setDispatches(data);
          setLoadError(null);
          setLoading(false);
        }
      } catch (e) {
        if (active) {
          setLoadError(failureText(e, "The texts did not load."));
          setLoading(false);
        }
      }
    };
    fetchQueue();
    return () => {
      active = false;
    };
  }, [filterStatus, filterType]);

  const handleStageBroadcast = async () => {
    setStagingBroadcast(true);
    try {
      const texts = await stageBroadcastCampaign(campaignName || "Group text", targetSegment, messageBody, sanctuarySlug);
      if (texts.length === 0) {
        notify("Nobody in that group has a phone number on file, so no texts were written.", "error");
        return;
      }
      setMessageBody("");
      await loadQueue();
      notify(`${texts.length} ${texts.length === 1 ? "text is" : "texts are"} ready for your review below. Nothing has been sent yet.`);
    } catch (e) {
      console.error(e);
      notify(failureText(e, "The group text was not saved."), "error");
    } finally {
      setStagingBroadcast(false);
    }
  };

  const handleDispatch = async (smsId: string) => {
    setDispatchingId(smsId);
    try {
      const res = await dispatchSms(smsId, "Kareena Islam");
      setDispatchSuccessMsg(res.message);
      setTimeout(() => setDispatchSuccessMsg(null), 4000);
      await loadQueue();
    } catch (e: unknown) {
      console.error(e);
      notify(failureText(e, "The text was not sent."), "error");
    } finally {
      setDispatchingId(null);
    }
  };


  const pendingCount = dispatches.filter((d) => d.status === "PENDING_APPROVAL").length;
  const dispatchedCount = dispatches.filter((d) => d.status === "DISPATCHED").length;

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="font-serif text-3xl font-bold text-[#2D3E35] tracking-tight">
            Guest Text Messages &amp; Announcements
          </h1>
          <p className="text-sm text-[#5C6B5E] mt-1">
            Nothing is sent without you. Every text waits here until you approve it.
          </p>
        </div>

        <button
          onClick={loadQueue}
          disabled={loading}
          className="self-start md:self-auto inline-flex items-center space-x-2 px-3 py-1.5 text-xs font-semibold text-[#2D3E35] bg-[#F2ECE4] hover:bg-[#EBE3D8] border border-[#E5DDD0] rounded-md transition-colors"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          <span>Refresh</span>
        </button>
      </div>

      {/* Success alert message */}
      {dispatchSuccessMsg && (
        <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <CheckCircle2 className="w-5 h-5 text-emerald-600" />
            <span className="text-sm font-semibold">{dispatchSuccessMsg}</span>
          </div>
          <button
            onClick={() => setDispatchSuccessMsg(null)}
            className="text-xs text-emerald-700 hover:text-emerald-950 font-bold"
          >
            &times;
          </button>
        </div>
      )}

      {/* Write a group text */}
      <div className="grid grid-cols-1 gap-6">
        <div className="bg-white rounded-xl border border-[#E5DDD0] p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-[#E5DDD0]/70 pb-3">
            <div className="flex items-center space-x-2">
              <Sparkles className="w-4 h-4 text-[#C07D63]" />
              <h2 className="font-serif text-base font-bold text-[#2D3E35]">
                Write a group text
              </h2>
            </div>
            <span className="text-[11px] font-medium text-emerald-800 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200 flex items-center space-x-1">
              <ShieldCheck className="w-3 h-3 text-emerald-600" />
              <span>Nothing is sent yet</span>
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-semibold text-[#5C6B5E] mb-1">
                Name (for you)
              </label>
              <input
                type="text"
                value={campaignName}
                onChange={(e) => setCampaignName(e.target.value)}
                className="w-full text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-2.5 text-[#2D3E35] focus:outline-none"
                placeholder="e.g. Packing reminder"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-[#5C6B5E] mb-1">
                Who gets it
              </label>
              <select
                value={targetSegment}
                onChange={(e) => setTargetSegment(e.target.value)}
                className="w-full text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-2.5 text-[#2D3E35] focus:outline-none"
              >
                <option value="CONFIRMED">Booked guests (deposit paid or confirmed)</option>
                <option value="WAITLIST">Waitlist</option>
                <option value="PAST">Past guests (trip completed)</option>
                <option value="ALL">Everyone with an open trip</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold text-[#5C6B5E] mb-1">
                Retreat
              </label>
              <select
                value={sanctuarySlug}
                onChange={(e) => setSanctuarySlug(e.target.value)}
                className="w-full text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-2.5 text-[#2D3E35] focus:outline-none"
              >
                {STAFF_RETREATS.map((r) => (
                  <option key={r.slug} value={r.slug}>{r.name}</option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="text-xs font-semibold text-[#5C6B5E]">Message</label>
              <span className="text-[10px] text-[#5C6B5E] font-mono">
                &#123;name&#125; and &#123;retreat&#125; are filled in for each guest
              </span>
            </div>
            <textarea
              rows={3}
              value={messageBody}
              onChange={(e) => setMessageBody(e.target.value)}
              placeholder="Hello {name}, …"
              className="w-full text-xs font-sans bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-3 text-[#2D3E35] focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
            />
          </div>

          <div className="flex items-center justify-between pt-2">
            <div className="text-[11px] text-[#5C6B5E]">
              Writes one text per person for you to review. Nothing is sent yet.
            </div>
            <button
              onClick={handleStageBroadcast}
              disabled={stagingBroadcast || !messageBody.trim()}
              className="inline-flex items-center space-x-2 px-4 py-2 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] rounded-md transition-all shadow-sm"
            >
              <Send className="w-3.5 h-3.5" />
              <span>{stagingBroadcast ? "Writing…" : "Prepare the texts"}</span>
            </button>
          </div>
        </div>

      </div>

      {/* Filter Tabs for Queue */}
      <div className="flex flex-wrap items-center justify-between gap-3 bg-white p-3 rounded-xl border border-[#E5DDD0]">
        <div className="flex items-center space-x-2">
          <span className="text-xs font-semibold text-[#5C6B5E] uppercase tracking-wider">
            Status:
          </span>
          {[
            { id: "ALL", label: `All (${dispatches.length})` },
            { id: "PENDING_APPROVAL", label: `Pending (${pendingCount})` },
            { id: "DISPATCHED", label: `Sent (${dispatchedCount})` },
          ].map((st) => (
            <button
              key={st.id}
              onClick={() => setFilterStatus(st.id)}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                filterStatus === st.id
                  ? "bg-[#2D3E35] text-[#FAF7F2]"
                  : "text-[#5C6B5E] hover:bg-[#F2ECE4]"
              }`}
            >
              {st.label}
            </button>
          ))}
        </div>

        <div className="flex items-center space-x-2">
          <span className="text-xs text-[#5C6B5E]">Type:</span>
          <select
            value={filterType}
            onChange={(e) => setFilterType(e.target.value)}
            className="text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-md px-2.5 py-1 text-[#2D3E35] focus:outline-none"
          >
            <option value="ALL">All types</option>
            <option value="OPERATIONAL_ALERT">Staff notes</option>
            <option value="BROADCAST">Group texts</option>
          </select>
        </div>
      </div>

      {/* Staged Messages Queue List */}
      {loadError ? (
        <div className="text-center py-12 bg-white rounded-xl border border-[#E5DDD0] shadow-sm text-xs text-[#5C6B5E]" role="alert">
          {loadError} Press Refresh to try again.
        </div>
      ) : dispatches.length === 0 ? (
        <div className="text-center py-12 bg-white rounded-xl border border-[#E5DDD0] shadow-sm">
          <MessageSquare className="w-8 h-8 text-[#5C6B5E] mx-auto mb-2 opacity-60" />
          <div className="text-sm font-semibold text-[#2D3E35]">No texts waiting</div>
          <p className="text-xs text-[#5C6B5E] mt-1">
            Write a group text above.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {dispatches.map((sms) => {
            const isPending = sms.status === "PENDING_APPROVAL";
            const isDispatched = sms.status === "DISPATCHED";

            return (
              <div
                key={sms.id}
                className={`p-4 rounded-xl border transition-all bg-white shadow-sm flex flex-col md:flex-row md:items-center justify-between gap-4 ${
                  isPending
                    ? "border-[#E5DDD0] hover:border-[#C07D63]"
                    : "border-emerald-200 bg-emerald-50/20"
                }`}
              >
                <div className="space-y-1.5 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-sm text-[#2D3E35]">
                      {sms.recipient_name || "No name"}
                    </span>
                    <span className="text-xs text-[#5C6B5E] font-mono">{sms.recipient_phone}</span>
                    <span className="text-[10px] uppercase font-bold px-2 py-0.5 rounded bg-[#F2ECE4] text-[#5C6B5E]">
                      {sms.dispatch_type === "BROADCAST" ? "Group text" : "Staff note"}
                    </span>
                    <span
                      className={`text-[10px] font-bold px-2 py-0.5 rounded-full flex items-center space-x-1 ${
                        isPending
                          ? "bg-amber-100 text-amber-900 border border-amber-200"
                          : "bg-emerald-100 text-emerald-900 border border-emerald-200"
                      }`}
                    >
                      {isPending ? (
                        <>
                          <Clock className="w-3 h-3 text-amber-700" />
                          <span>Waiting</span>
                        </>
                      ) : (
                        <>
                          <CheckCircle2 className="w-3 h-3 text-emerald-700" />
                          <span>Sent</span>
                        </>
                      )}
                    </span>
                  </div>

                  <p className="text-xs text-[#2D3E35] font-sans bg-[#FAF7F2]/60 p-2.5 rounded-lg border border-[#E5DDD0]/70 leading-relaxed">
                    &ldquo;{sms.message_body}&rdquo;
                  </p>

                  <div className="text-[10px] text-[#5C6B5E] flex items-center space-x-3">
                    <span>Written: {formatMoment(sms.created_at)}</span>
                    {isDispatched && sms.dispatched_at && (
                      <span className="text-emerald-800 font-semibold">
                        Sent: {formatMoment(sms.dispatched_at)} by{" "}
                        {sms.authorized_by || "staff"}
                      </span>
                    )}
                  </div>
                </div>

                {/* 1-Click Dispatch Action */}
                <div className="flex items-center space-x-2 shrink-0">
                  {isPending ? (
                    <button
                      onClick={() => handleDispatch(sms.id)}
                      disabled={dispatchingId === sms.id}
                      className="inline-flex items-center space-x-1.5 px-4 py-2 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] rounded-md transition-all shadow-sm"
                    >
                      <Send className="w-3.5 h-3.5" />
                      <span>{dispatchingId === sms.id ? "Sending..." : "Approve and send"}</span>
                    </button>
                  ) : (
                    <div className="text-right">
                      <span className="text-xs text-emerald-800 font-semibold bg-emerald-100 px-3 py-1.5 rounded-md flex items-center space-x-1">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Sent</span>
                      </span>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
