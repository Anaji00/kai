import React, { useState } from "react";
import { formatMoment } from "@/lib/crm-display";
import type { GuestEmailItem } from "@/lib/sidecar-api";

const SHORT = 280;

/** Who wrote, when and what. A long email opens on request. */
export default function GuestEmailText({ email }: { email: GuestEmailItem }) {
  const [open, setOpen] = useState(false);
  const long = email.body.length > SHORT;
  return (
    <div className="min-w-0 text-xs text-[#2D3E35] space-y-1">
      <p className="text-[#5C6B5E] break-words">
        {email.from_name ? `${email.from_name}, ` : ""}
        {email.from_address}, {formatMoment(email.received_at)}
      </p>
      <p className="font-semibold break-words">{email.subject}</p>
      <p className="whitespace-pre-wrap break-words leading-relaxed">{long && !open ? `${email.body.slice(0, SHORT).trimEnd()}…` : email.body}</p>
      {long && (
        <button type="button" onClick={() => setOpen(!open)} className="font-semibold underline cursor-pointer">
          {open ? "Show less" : "Read all of it"}
        </button>
      )}
      {email.sender_confirmed === false && (
        <p className="font-semibold text-rose-800">This may not be from the guest: the sender could not be confirmed. Call before you act on it.</p>
      )}
    </div>
  );
}
