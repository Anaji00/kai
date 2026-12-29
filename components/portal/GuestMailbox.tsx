"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Inbox } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { formatMoment } from "@/lib/crm-display";
import { notify } from "@/lib/portal-dialog";
import {
  type CRMClientItem,
  type GuestEmailItem,
  type GuestEmailOverview,
  assignGuestEmail,
  checkGuestEmails,
  fetchCrmClients,
  ignoreGuestEmail,
} from "@/lib/sidecar-api";
import GuestEmailText from "./GuestEmailText";

const BUTTON = "px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50";

function UnknownSender({ email, guests, onChanged }: { email: GuestEmailItem; guests: CRMClientItem[]; onChanged: (mailbox: GuestEmailOverview) => void }) {
  const [guestId, setGuestId] = useState("");
  const [busy, setBusy] = useState(false);

  const act = async (work: Promise<GuestEmailOverview>, done: string) => {
    setBusy(true);
    try {
      onChanged(await work);
      notify(done);
    } catch (err) {
      notify(failureText(err, "That was not saved"), "error");
      setBusy(false);
    }
  };

  const name = guests.find((guest) => guest.id === guestId)?.full_name;
  return (
    <li className="py-3 space-y-2">
      <GuestEmailText email={email} />
      <div className="flex flex-wrap gap-2">
        <select
          aria-label={`Guest who wrote “${email.subject}”`}
          value={guestId}
          onChange={(e) => setGuestId(e.target.value)}
          className="max-w-full px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-xs text-[#2D3E35]"
        >
          <option value="">Whose email is it?</option>
          {guests.map((guest) => (
            <option key={guest.id} value={guest.id}>
              {guest.full_name}, {guest.email}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={busy || !guestId}
          onClick={() => act(assignGuestEmail(email.id, guestId), `The email is on ${name}'s page.`)}
          className={`${BUTTON} bg-[#2D3E35] hover:bg-[#1F2C25] text-white`}
        >
          Put it on their page
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => act(ignoreGuestEmail(email.id), "Removed from this list.")}
          className={`${BUTTON} bg-[#F2ECE4] hover:bg-[#EBE3D8] text-[#2D3E35]`}
        >
          Not a guest
        </button>
      </div>
    </li>
  );
}

/** How guests' emails get onto their pages, whether that works, and emails from addresses Kai does not know. */
export default function GuestMailbox() {
  const [mailbox, setMailbox] = useState<GuestEmailOverview | null>(null);
  const [guests, setGuests] = useState<CRMClientItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    checkGuestEmails().then(setMailbox, (err) => setError(failureText(err, "The guest emails could not be loaded")));
    fetchCrmClients().then(
      (list) => setGuests([...list].sort((a, b) => a.full_name.localeCompare(b.full_name))),
      (err) => setError(failureText(err, "The guests could not be loaded"))
    );
  }, []);

  return (
    <section aria-label="Guest emails" className="bg-white rounded-xl border border-[#E5DDD0] p-5 shadow-sm space-y-3 text-xs text-[#2D3E35]">
      <h2 className="flex items-center gap-2 font-serif text-base font-bold">
        <Inbox className="w-4 h-4 text-[#C07D63]" aria-hidden="true" />
        Emails that log themselves
      </h2>
      {error && (
        <p role="alert" className="font-medium text-rose-800">
          {error}.
        </p>
      )}
      {!mailbox && !error && <p className="text-[#5C6B5E]">Reading the mailbox…</p>}
      {mailbox && (
        <>
          {mailbox.problem && (
            <p role="alert" className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
              {mailbox.problem}
            </p>
          )}
          {!mailbox.enabled && (
            <p className="p-3 rounded-lg bg-[#F2ECE4]">
              This is switched off.{" "}
              <Link href="/portal/automations" className="font-semibold underline">
                Switch it on under Automations
              </Link>
            </p>
          )}
          <p className="leading-relaxed text-[#5C6B5E]">
            When a guest answers an email from Kai, the answer is put on the guest&apos;s page and shown under Today. To add any other email, put{" "}
            <strong className="text-[#2D3E35] break-all">{mailbox.address}</strong> in Bcc when you write to a guest, or forward the guest&apos;s email to it.
          </p>
          {mailbox.last_checked_at && <p className="text-[11px] text-[#5C6B5E]">Last checked {formatMoment(mailbox.last_checked_at)}</p>}
          {mailbox.unknown.length > 0 && (
            <div className="pt-2 border-t border-[#E5DDD0]">
              <h3 className="font-semibold">From an address no guest has</h3>
              <ul className="divide-y divide-[#E5DDD0]/70">
                {mailbox.unknown.map((email) => (
                  <UnknownSender key={email.id} email={email} guests={guests} onChanged={setMailbox} />
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
