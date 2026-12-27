"use client";

import React, { useEffect, useState } from "react";
import { fetchIntegrationProviders, type IntegrationProvider } from "@/lib/sidecar-api";
import { formatMoment } from "@/lib/crm-display";

/** The outside services that can send messages to KAI, and when each last did. */
export default function ServiceConnections() {
  const [services, setServices] = useState<IntegrationProvider[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetchIntegrationProviders()
      .then(setServices)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the connected services."));
  }, []);

  return (
    <section id="connections" className="mt-10 scroll-mt-24">
      <h2 className="font-serif text-xl">Connected services</h2>
      <p className="text-sm text-[#5C6B5E] mt-1 mb-4">Outside services that can send messages to KAI.</p>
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
                  service.enabled ? "bg-emerald-50 text-emerald-800 border-emerald-200" : "bg-[#F2ECE4] text-[#5C6B5E] border-[#E5DDD0]"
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
