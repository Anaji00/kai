"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Loader2, Play } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { formatMoment } from "@/lib/crm-display";
import { notify } from "@/lib/portal-dialog";
import { type CRMAutomation, fetchAutomations, runAutomations, switchAutomation } from "@/lib/sidecar-api";

export default function AutomationsPage() {
  const [automations, setAutomations] = useState<CRMAutomation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(
    () =>
      fetchAutomations()
        .then((list) => {
          setAutomations(list);
          setError(null);
        })
        .catch((err) => setError(failureText(err, "The automations could not be loaded"))),
    []
  );

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = async (automation: CRMAutomation) => {
    setBusy(automation.key);
    try {
      setAutomations(await switchAutomation(automation.key, !automation.enabled));
      notify(`${automation.name}: ${automation.enabled ? "off" : "on"}.`);
    } catch (err) {
      notify(failureText(err, "The switch was not saved"), "error");
    } finally {
      setBusy(null);
    }
  };

  const runNow = async () => {
    setBusy("run");
    try {
      setAutomations(await runAutomations());
      window.dispatchEvent(new Event("drafts-updated"));
      notify("Done. The result is shown beside each one.");
    } catch (err) {
      notify(failureText(err, "The automations did not run"), "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="max-w-3xl mx-auto space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-xl">
          <h1 className="font-serif text-2xl font-bold text-[#2D3E35]">Automations</h1>
          <p className="mt-1 text-sm text-[#5C6B5E]">
            Kai does these every morning. They only write emails and tasks, and log what guests send. An email goes out only after someone reads it under{" "}
            <Link href="/portal/drafts" className="underline font-semibold text-[#2D3E35]">
              To approve
            </Link>
            .
          </p>
        </div>
        <button
          type="button"
          onClick={runNow}
          disabled={busy !== null || !automations}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          {busy === "run" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
          {busy === "run" ? "Running…" : "Run now"}
        </button>
      </div>

      {error && (
        <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-900 flex items-center justify-between gap-3">
          <span>{error}.</span>
          <button type="button" onClick={() => void load()} className="font-semibold underline cursor-pointer">
            Try again
          </button>
        </div>
      )}
      {!automations && !error && <p className="text-sm text-[#5C6B5E]">Loading…</p>}

      {automations && (
        <ul className="space-y-2.5">
          {automations.map((automation) => (
            <li key={automation.key} className="p-4 rounded-xl bg-white border border-[#E5DDD0] flex items-start justify-between gap-4">
              <div className="min-w-0">
                <h2 className="text-sm font-semibold text-[#2D3E35]">{automation.name}</h2>
                <p className="mt-0.5 text-xs text-[#5C6B5E]">{automation.what}</p>
                <p className="mt-1.5 text-[11px] text-[#5C6B5E]">
                  {automation.last_run_at ? `Last run ${formatMoment(automation.last_run_at)}: ${automation.last_result}` : "Has not run yet"}
                  {!automation.enabled && automation.changed_by && `. Switched off by ${automation.changed_by}`}
                </p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={automation.enabled}
                aria-label={automation.name}
                disabled={busy !== null}
                onClick={() => toggle(automation)}
                className="shrink-0 flex items-center gap-2 cursor-pointer disabled:opacity-60"
              >
                <span className="text-xs font-semibold text-[#2D3E35]">{automation.enabled ? "On" : "Off"}</span>
                <span className={`w-10 h-6 rounded-full p-0.5 transition-colors ${automation.enabled ? "bg-emerald-700" : "bg-[#C9C0B2]"}`}>
                  <span className={`block w-5 h-5 rounded-full bg-white shadow transition-transform ${automation.enabled ? "translate-x-4" : ""}`} />
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
