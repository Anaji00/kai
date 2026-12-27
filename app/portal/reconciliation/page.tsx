"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, FileText, Scale, Sparkles } from "lucide-react";
import { triggerExplainThis } from "@/lib/portal-form-bus";
import { parseGuestList } from "@/lib/csv";
import {
  type CRMCohortItem,
  type StagedVoucherDiff,
  fetchCrmCohorts,
  fetchManifestDiffs,
  parseVoucher,
  resolveManifestDiff,
  runManifestDiff,
} from "@/lib/sidecar-api";
import { formatMoment } from "@/lib/crm-display";

type VoucherDetails = Awaited<ReturnType<typeof parseVoucher>>["parsed_data"];

const CARD = "bg-white rounded-xl border border-[#E5DDD0] p-5 shadow-sm space-y-4";
const FIELD = "w-full text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-3 text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]";
const PRIMARY =
  "inline-flex items-center gap-2 px-4 py-2 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] disabled:opacity-50 rounded-md transition-colors";
const PREVIEW_ROWS = 5;

const SEVERITY_STYLE: Record<string, string> = { CRITICAL: "bg-red-600", HIGH: "bg-amber-600" };

const messageOf = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

function Detail({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 p-2 bg-white rounded border border-[#E5DDD0]">
      <dt className="text-[#5C6B5E]">{label}</dt>
      <dd className="font-semibold text-right">{children}</dd>
    </div>
  );
}

export default function ReconciliationPage() {
  const [retreats, setRetreats] = useState<CRMCohortItem[]>([]);
  const [error, setError] = useState("");

  const [listText, setListText] = useState("");
  const [retreatSlug, setRetreatSlug] = useState("");
  const [comparing, setComparing] = useState(false);
  const [result, setResult] = useState<StagedVoucherDiff | null>(null);
  const [history, setHistory] = useState<StagedVoucherDiff[]>([]);
  const [resolvingId, setResolvingId] = useState<string | null>(null);

  const [voucherText, setVoucherText] = useState("");
  const [voucher, setVoucher] = useState<VoucherDetails | null>(null);
  const [readingVoucher, setReadingVoucher] = useState(false);

  const guests = useMemo(() => parseGuestList(listText), [listText]);
  const retreatName = (slug: string) => retreats.find((r) => r.slug === slug)?.title || slug;

  const loadHistory = useCallback(() => fetchManifestDiffs().then(setHistory), []);

  useEffect(() => {
    void loadHistory();
    fetchCrmCohorts()
      .then(setRetreats)
      .catch(() => setError("The list of retreats could not be loaded. Refresh the page."));
  }, [loadHistory]);

  const handleCompare = async () => {
    setError("");
    setComparing(true);
    try {
      setResult(await runManifestDiff(retreatSlug, guests, "Pasted guest list"));
      await loadHistory();
    } catch (err) {
      setError(messageOf(err, "The lists were not compared. Try again."));
    } finally {
      setComparing(false);
    }
  };

  const handleResolve = async (id: string) => {
    setError("");
    setResolvingId(id);
    try {
      await resolveManifestDiff(id);
      setResult((shown) => (shown?.id === id ? { ...shown, status: "RESOLVED" } : shown));
      await loadHistory();
    } catch {
      setError("This check was not marked as settled. Try again.");
    } finally {
      setResolvingId(null);
    }
  };

  const handleReadVoucher = async () => {
    setError("");
    setReadingVoucher(true);
    try {
      setVoucher((await parseVoucher(voucherText, "", "Pasted voucher")).parsed_data);
    } catch {
      setError("The voucher could not be read. Try again.");
    } finally {
      setReadingVoucher(false);
    }
  };

  const overCapacity = result?.over_capacity === "YES";

  return (
    <div className="space-y-8 text-[#2D3E35]">
      <div>
        <h1 className="font-serif text-3xl font-bold tracking-tight">Guest List &amp; Room Check</h1>
        <p className="text-sm text-[#5C6B5E] mt-1">
          Compare the hotel&apos;s or operator&apos;s guest list with your bookings, and see who is missing or in a different room.
        </p>
      </div>

      {error && (
        <p role="alert" className="text-sm text-rose-800 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2.5">
          {error}
        </p>
      )}

      <section className={CARD}>
        <h2 className="font-serif text-base font-bold flex items-center gap-2 border-b border-[#E5DDD0]/70 pb-3">
          <Scale className="w-4 h-4 text-[#C07D63]" /> Compare a guest list
        </h2>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="space-y-3">
            <label className="block text-xs font-semibold text-[#5C6B5E]">
              Retreat
              <select value={retreatSlug} onChange={(e) => setRetreatSlug(e.target.value)} className={`${FIELD} mt-1 !py-2`}>
                <option value="">Choose a retreat</option>
                {retreats.map((r) => (
                  <option key={r.slug} value={r.slug}>
                    {r.title}, {r.dates} (up to {r.capacity_limit} guests)
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs font-semibold text-[#5C6B5E]">
              Guest list
              <textarea
                rows={7}
                value={listText}
                onChange={(e) => setListText(e.target.value)}
                placeholder={"Name, Room\nCopy the rows from Excel or the CSV file and paste them here."}
                className={`${FIELD} mt-1 font-normal`}
              />
            </label>

            {listText.trim() && (
              <div className="text-xs text-[#5C6B5E]" aria-live="polite">
                {guests.length === 0 ? (
                  "No guest names found in this text."
                ) : (
                  <>
                    <p className="font-semibold">Read as {guests.length === 1 ? "1 guest" : `${guests.length} guests`}:</p>
                    <ul>
                      {guests.slice(0, PREVIEW_ROWS).map((g, i) => (
                        <li key={i}>
                          {g.name}, {g.room || "no room given"}
                        </li>
                      ))}
                      {guests.length > PREVIEW_ROWS && <li>and {guests.length - PREVIEW_ROWS} more</li>}
                    </ul>
                  </>
                )}
              </div>
            )}

            <button type="button" onClick={handleCompare} disabled={comparing || !retreatSlug || guests.length === 0} className={PRIMARY}>
              <Scale className="w-3.5 h-3.5" />
              {comparing ? "Comparing..." : "Compare with bookings"}
            </button>
          </div>

          {!result ? (
            <p className="p-8 text-center bg-[#FAF7F2]/60 rounded-xl border border-[#E5DDD0] text-xs text-[#5C6B5E] self-start">
              Choose a retreat, paste the list, then compare. The differences appear here.
            </p>
          ) : (
            <div
              className={`p-4 rounded-xl border space-y-3 self-start ${
                overCapacity
                  ? "bg-red-50 border-red-200"
                  : result.discrepancies.length > 0
                    ? "bg-amber-50/70 border-amber-200"
                    : "bg-emerald-50/70 border-emerald-200"
              }`}
            >
              <p className="font-serif font-bold text-sm flex items-center gap-2 border-b border-black/10 pb-2">
                {result.discrepancies.length > 0 ? (
                  <AlertTriangle className={`w-5 h-5 ${overCapacity ? "text-red-600" : "text-amber-600"}`} />
                ) : (
                  <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                )}
                {retreatName(result.sanctuary_slug)}: {result.discrepancies.length === 0 ? "the lists match" : `${result.discrepancies.length} to look at`}
              </p>

              <dl className="grid grid-cols-3 gap-2 text-center text-xs">
                {[
                  ["On their list", result.external_count],
                  ["In your bookings", result.crm_cohort_count],
                  ["Places", result.cohort_cap],
                ].map(([label, value]) => (
                  <div key={label} className="p-2 bg-white/80 rounded border border-black/5">
                    <dt className="text-[10px] text-[#5C6B5E]">{label}</dt>
                    <dd className="font-bold text-base">{value}</dd>
                  </div>
                ))}
              </dl>

              <ul className="space-y-1.5">
                {result.discrepancies.map((d, i) => (
                  <li key={i} className="p-2 bg-white rounded border border-black/10 text-xs flex items-start gap-2">
                    <span className={`text-[9px] font-bold px-1.5 rounded mt-0.5 text-white ${SEVERITY_STYLE[d.severity] || "bg-gray-600"}`}>
                      {d.severity}
                    </span>
                    <span className="flex-1 font-medium">{d.message}</span>
                    <button
                      type="button"
                      onClick={() =>
                        triggerExplainThis(
                          `Explain this guest list difference for ${retreatName(result.sanctuary_slug)}: "${d.message}" What usually causes it, and what should I do?`,
                          "studio_ops"
                        )
                      }
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-100 hover:bg-amber-200 text-amber-900 border border-amber-300 text-[10px] font-medium shrink-0"
                    >
                      <Sparkles className="w-2.5 h-2.5" /> Explain
                    </button>
                  </li>
                ))}
              </ul>

              {result.status === "PENDING_APPROVAL" && result.discrepancies.length > 0 && (
                <div className="flex justify-end">
                  <button type="button" onClick={() => handleResolve(result.id)} disabled={resolvingId === result.id} className={PRIMARY}>
                    {resolvingId === result.id ? "Saving..." : "Mark as settled"}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      <section className={CARD}>
        <h2 className="font-serif text-base font-bold flex items-center gap-2 border-b border-[#E5DDD0]/70 pb-3">
          <FileText className="w-4 h-4 text-[#C07D63]" /> Read a villa or supplier voucher
        </h2>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="space-y-3">
            <textarea
              rows={6}
              value={voucherText}
              onChange={(e) => setVoucherText(e.target.value)}
              aria-label="Voucher text"
              placeholder="Paste the text of the voucher or contract here."
              className={FIELD}
            />
            <button type="button" onClick={handleReadVoucher} disabled={readingVoucher || !voucherText.trim()} className={PRIMARY}>
              {readingVoucher ? "Reading..." : "Read voucher"}
            </button>
            <p className="text-xs text-[#5C6B5E]">
              This only shows the details. To save a guest&apos;s booking, use Paste confirmation in the CRM.
            </p>
          </div>

          {voucher ? (
            <dl className="space-y-2 text-xs self-start">
              <Detail label="Confirmation">{voucher.voucher_ref === "VOUCHER-UNKNOWN" ? "Not found" : voucher.voucher_ref}</Detail>
              <Detail label="Check-in">{voucher.check_in || "Not found"}</Detail>
              <Detail label="Check-out">{voucher.check_out || "Not found"}</Detail>
              <Detail label="Total">
                {voucher.total_amount === null ? "Not found" : `${voucher.total_amount.toLocaleString()} ${voucher.currency ?? ""}`}
              </Detail>
              <Detail label="Rooms">{voucher.identified_room_codes.join(", ") || "Not found"}</Detail>
            </dl>
          ) : (
            <p className="p-8 text-center bg-[#FAF7F2]/60 rounded-xl border border-[#E5DDD0] text-xs text-[#5C6B5E] self-start">
              The reference, dates, total and rooms appear here.
            </p>
          )}
        </div>
      </section>

      <section className={CARD}>
        <h2 className="font-serif text-base font-bold">Earlier checks</h2>
        {history.length === 0 ? (
          <p className="text-xs text-[#5C6B5E]">No guest list has been compared yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-[#E5DDD0] text-[#5C6B5E]">
                  <th className="py-2 pr-3">Retreat</th>
                  <th className="py-2 pr-3">Their list</th>
                  <th className="py-2 pr-3">Bookings</th>
                  <th className="py-2 pr-3">Places</th>
                  <th className="py-2 pr-3">Differences</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Checked</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5DDD0]/50">
                {history.map((h) => (
                  <tr key={h.id}>
                    <td className="py-2.5 pr-3 font-medium">{retreatName(h.sanctuary_slug)}</td>
                    <td className="py-2.5 pr-3">{h.external_count}</td>
                    <td className="py-2.5 pr-3">{h.crm_cohort_count}</td>
                    <td className="py-2.5 pr-3">{h.cohort_cap}</td>
                    <td className="py-2.5 pr-3">{h.discrepancies.length}</td>
                    <td className="py-2.5 pr-3">{h.status === "RESOLVED" ? `Settled${h.reviewed_by ? ` by ${h.reviewed_by}` : ""}` : "Open"}</td>
                    <td className="py-2.5">{formatMoment(h.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
