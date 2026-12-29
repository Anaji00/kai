"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Mail } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { notify } from "@/lib/portal-dialog";
import { saveProposal } from "@/lib/save-proposal";
import { type GuestEmailItem, type GuestEmailOverview, checkGuestEmails, fetchGuestEmails, markGuestEmailRead } from "@/lib/sidecar-api";
import GuestEmailText from "../GuestEmailText";
import ProposedChanges from "../ProposedChanges";

const BUTTON = "px-3 py-1.5 rounded-lg bg-[#F2ECE4] hover:bg-[#EBE3D8] text-[11px] font-semibold text-[#2D3E35] cursor-pointer disabled:opacity-50";

/** What guests wrote since staff last looked. Shows nothing when there is nothing new. */
export default function NewGuestEmails({ onInspectGuest }: { onInspectGuest: (clientId: string) => void }) {
  const [mailbox, setMailbox] = useState<GuestEmailOverview | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    const show = (result: GuestEmailOverview) => current && setMailbox(result);
    // Today works without the mailbox. The Emails page says what is wrong with it.
    checkGuestEmails().then(show, () => undefined);
    // After a save or an undo the suggestions are different.
    const refresh = () => void fetchGuestEmails().then(show, () => undefined);
    window.addEventListener("crm-updated", refresh);
    return () => {
      current = false;
      window.removeEventListener("crm-updated", refresh);
    };
  }, []);

  if (!mailbox || mailbox.unread.length + mailbox.unknown.length === 0) return null;

  const act = async (email: GuestEmailItem, work: () => Promise<unknown>, failure: string) => {
    setBusy(email.id);
    try {
      await work();
    } catch (err) {
      notify(failureText(err, failure), "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section aria-label="New emails from guests" className="bg-white rounded-xl border border-[#E5DDD0] p-4 space-y-2">
      <h2 className="flex items-center gap-2 font-serif font-bold text-sm text-[#2D3E35]">
        <Mail className="w-4 h-4 text-[#C07D63]" aria-hidden="true" />
        New emails from guests
      </h2>
      <ul className="divide-y divide-[#E5DDD0]/70">
        {mailbox.unread.map((email) => (
          <li key={email.id} className="py-3 space-y-2.5">
            <p className="text-xs font-semibold text-[#2D3E35]">{email.guests.map((guest) => guest.name).join(" and ")}</p>
            <GuestEmailText email={email} />
            {email.proposal?.steps && (
              <div className="rounded-lg border border-[#C07D63]/40 bg-[#FDFBF7] p-3 space-y-2">
                <p className="text-[11px] font-semibold text-[#5C6B5E]">Kai found this in the email. Check it, then save it:</p>
                <ProposedChanges steps={email.proposal.steps} />
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => act(email, () => saveProposal(email.proposal!), "That was not saved")}
                  className="px-3.5 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                >
                  {busy === email.id ? "Saving…" : "Save"}
                </button>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {email.guests.map((guest) => (
                <button key={guest.id} type="button" onClick={() => onInspectGuest(guest.id)} className={BUTTON}>
                  {email.guests.length > 1 ? `Open ${guest.name}` : "Open guest"}
                </button>
              ))}
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => act(email, () => markGuestEmailRead(email.id).then(setMailbox), "The email was not marked as read")}
                className={BUTTON}
              >
                Mark as read
              </button>
            </div>
          </li>
        ))}
      </ul>
      {mailbox.unknown.length > 0 && (
        <p className="text-xs text-[#5C6B5E]">
          {mailbox.unknown.length === 1 ? "1 email is" : `${mailbox.unknown.length} emails are`} from an address no guest has.{" "}
          <Link href="/portal/emails" className="font-semibold underline text-[#2D3E35]">
            Choose the guest
          </Link>
        </p>
      )}
    </section>
  );
}
