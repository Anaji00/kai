"use client";

import React, { useEffect, useState } from "react";
import {
  type GuestEmailOverview,
  type IntegrationProvider,
  fetchAiStatus,
  fetchGuestEmails,
  fetchIntegrationProviders,
} from "@/lib/sidecar-api";
import { formatMoment } from "@/lib/crm-display";

const ON = "bg-emerald-50 text-emerald-800 border-emerald-200";
const OFF = "bg-[#F2ECE4] text-[#5C6B5E] border-[#E5DDD0]";

/** One of the two keys the server needs, said in words. `on` is undefined until it is known. */
function KeyRow({ name, what, on, state }: { name: string; what: string; on: boolean | null | undefined; state: string }) {
  return (
    <li className="p-4 flex flex-col sm:flex-row sm:items-center gap-3">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{name}</p>
        <p className="text-sm text-[#5C6B5E]">{what}</p>
      </div>
      <span className={`self-start sm:self-center text-xs px-2 py-0.5 rounded border ${on ? ON : OFF}`}>{on === undefined ? "Checking…" : state}</span>
    </li>
  );
}

/** Whether the AI and the guest mailbox work, then the outside services that can send messages to KAI. */
export default function ServiceConnections() {
  const [services, setServices] = useState<IntegrationProvider[] | null>(null);
  const [error, setError] = useState("");
  const [ai, setAi] = useState<boolean | null>();
  const [mailbox, setMailbox] = useState<GuestEmailOverview | null>();

  useEffect(() => {
    fetchAiStatus().then(setAi, () => setAi(null));
    fetchGuestEmails().then(setMailbox, () => setMailbox(null));
    fetchIntegrationProviders()
      .then(setServices)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the connected services."));
  }, []);

  return (
    <section id="connections" className="mt-10 scroll-mt-24">
      <h2 className="font-serif text-xl">Connected services</h2>
      <ul className="mt-4 mb-6 bg-white border border-[#E5DDD0] rounded-lg divide-y divide-[#E5DDD0]">
        <KeyRow
          name="AI writing help"
          what={
            ai === false
              ? "Rewriting letters and free conversation are off. Notes, questions about guests and automations work without it. To switch it on, add GROQ_API_KEY to the server's settings (Vercel, Environment Variables) and deploy again."
              : "Rewrites letters and answers questions in free conversation."
          }
          on={ai}
          state={ai === null ? "Could not be checked" : ai ? "Connected" : "Not connected"}
        />
        <KeyRow
          name="Guest emails"
          what={mailbox?.problem ?? (mailbox ? `Emails to ${mailbox.address} are put on the guest's page.` : "Puts guests' emails on their page.")}
          on={mailbox && mailbox.enabled && !mailbox.problem && !!mailbox.last_checked_at}
          state={
            !mailbox ? "Could not be checked" : !mailbox.enabled ? "Switched off" : mailbox.problem ? "Not working" : mailbox.last_checked_at ? "Connected" : "Not checked yet"
          }
        />
      </ul>
      <p className="text-sm text-[#5C6B5E] mb-4">Outside services that can send messages to KAI:</p>
      {error && <p role="alert" className="text-sm text-rose-800">{error}</p>}
      {!services && !error && <p className="text-sm text-[#5C6B5E]">Loading services…</p>}
      {services && (
        <ul className="bg-white border border-[#E5DDD0] rounded-lg divide-y divide-[#E5DDD0]">
          {services.map((service) => (
            <li key={service.id} className="p-4 flex flex-col sm:flex-row sm:items-center gap-3">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{service.name}</p>
                <p className="text-sm text-[#5C6B5E]">{service.description}</p>
                <p className="text-xs text-[#5C6B5E] mt-0.5 break-all">
                  Address: <code>{service.webhook_url}</code>
                </p>
                <p className="text-xs text-[#5C6B5E] mt-0.5">
                  {!service.records_messages
                    ? "No record of messages is kept"
                    : service.last_event_at
                      ? `Last message ${formatMoment(service.last_event_at)}`
                      : "No message yet"}
                </p>
              </div>
              <span
                className={`self-start sm:self-center text-xs px-2 py-0.5 rounded border ${
                  service.enabled ? ON : OFF
                }`}
              >
                {service.enabled ? "On" : "Off: no secret set"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
