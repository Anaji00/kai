"use client";

import React, { useState } from "react";
import { Calendar, CheckCircle2, Clock, UserCheck } from "lucide-react";
import { failureText } from "@/lib/api-error";
import { CRMTripItem, scheduleBodyworkSession } from "@/lib/sidecar-api";
import { formatDay } from "@/lib/crm-display";
import type { CohortCard } from "./CohortWorkspace";

const PRACTITIONERS: Record<string, string> = {
  "Mateo Silva (Massage & Bodywork)": "60-minute massage and bodywork",
  "Sofia Mendez (Acupuncture)": "60-minute acupuncture",
  "Kareena Islam, RN (Wellness Check-In)": "60-minute wellness check-in",
};
const TIMES = ["10:00", "14:00", "15:30", "17:00"];
const OTHER_GUEST = "other";

/** "15:30" as "3:30 PM". */
function clockTime(time: string): string {
  const [hours, minutes] = time.split(":").map(Number);
  return `${hours % 12 || 12}:${String(minutes).padStart(2, "0")} ${hours < 12 ? "AM" : "PM"}`;
}

interface SessionSchedulerProps {
  retreat: CohortCard;
  guests: CRMTripItem[];
  /** A booking id, "other", or "" for the first guest. */
  guestId: string;
  onGuestChange: (guestId: string) => void;
  onBooked: (message: string) => void;
  onNotify: (message: string) => void;
}

export default function SessionScheduler({ retreat, guests, guestId, onGuestChange, onBooked, onNotify }: SessionSchedulerProps) {
  const [otherName, setOtherName] = useState("");
  const [otherEmail, setOtherEmail] = useState("");
  const [practitioner, setPractitioner] = useState(Object.keys(PRACTITIONERS)[0]);
  const [time, setTime] = useState("14:00");
  const [chosenDate, setChosenDate] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<{ success: boolean; message: string } | null>(null);

  const guest = guestId === OTHER_GUEST ? undefined : guests.find((t) => t.id === guestId) || guests[0];
  // Until staff pick a day, the retreat's first day, also when the bookings load after this form opens.
  const date = chosenDate ?? retreat.defaultDate;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const name = guest ? guest.client_name : otherName.trim();
    setSaving(true);
    setResult(null);
    try {
      const res = await scheduleBodyworkSession(retreat.slug, {
        practitioner_name: practitioner,
        practitioner_service: PRACTITIONERS[practitioner],
        client_name: name,
        client_email: guest ? guest.client_email : otherEmail.trim(),
        session_date: date,
        requested_time_slot: time,
        duration_minutes: 60,
      });
      const booked = `${name} is booked with ${practitioner} at ${clockTime(time)} on ${formatDay(date)}.`;
      const taken =
        `${clockTime(time)} on ${formatDay(date)} is already taken, so nothing is booked for ${name}. ` +
        (res.offered_adjacent_slot
          ? `The next free time that day is ${clockTime(res.offered_adjacent_slot)}. An email offering it is waiting for approval.`
          : "There is no later time free that day. An email asking for another day is waiting for approval.");
      setResult({ success: res.allocated, message: res.allocated ? booked : taken });
      onBooked(res.allocated ? `${booked} The confirmation email is waiting for approval.` : `Notice: ${taken}`);
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The session was not booked")}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div id="session-scheduler" className="bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-3">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0] pb-3">
        <div>
          <h3 className="font-serif text-base font-bold text-[#2D3E35] flex items-center space-x-2">
            <Calendar className="w-4 h-4 text-[#C07D63]" />
            <span>1:1 sessions</span>
          </h3>
          <p className="text-xs text-[#5C6B5E] mt-0.5">
            Books a guest with a practitioner. If the time is taken, Kai looks up the next free one that day.
          </p>
        </div>
      </div>

      {result && (
        <div
          className={`p-3 rounded-lg text-xs flex items-center justify-between ${
            result.success
              ? "bg-emerald-50 text-emerald-950 border border-emerald-200"
              : "bg-amber-50 text-amber-950 border border-amber-200"
          }`}
        >
          <div className="flex items-center space-x-2">
            {result.success ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
            ) : (
              <Clock className="w-4 h-4 text-amber-600 shrink-0" />
            )}
            <span>{result.message}</span>
          </div>
          <button
            onClick={() => setResult(null)}
            className="text-[10px] font-bold underline cursor-pointer ml-2"
          >
            Dismiss
          </button>
        </div>
      )}

      <form onSubmit={handleSubmit} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        {/* Guest Selector Dropdown */}
        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Guest
          </label>
          <select
            value={guest?.id || OTHER_GUEST}
            onChange={(e) => onGuestChange(e.target.value)}
            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
          >
            {guests.map((t) => (
              <option key={t.id} value={t.id}>
                {t.client_name}
              </option>
            ))}
            <option value={OTHER_GUEST}>Someone else</option>
          </select>
        </div>

        {/* Guest Email or Manual Name */}
        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            {!guest ? "Name and email" : "Email"}
          </label>
          {!guest ? (
            <div className="grid grid-cols-2 gap-1.5">
              <input
                type="text"
                placeholder="Name"
                value={otherName}
                onChange={(e) => setOtherName(e.target.value)}
                className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                required
              />
              <input
                type="email"
                placeholder="Email"
                value={otherEmail}
                onChange={(e) => setOtherEmail(e.target.value)}
                className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                required
              />
            </div>
          ) : (
            <input
              type="email"
              value={guest.client_email}
              readOnly
              aria-label="Guest email"
              className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#5C6B5E]"
            />
          )}
        </div>

        {/* Practitioner */}
        <div>
          <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
            Practitioner
          </label>
          <select
            value={practitioner}
            onChange={(e) => setPractitioner(e.target.value)}
            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35]"
          >
            {Object.keys(PRACTITIONERS).map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>

        {/* Date & Slot */}
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">Date</label>
            <input
              type="date"
              value={date}
              required
              onChange={(e) => setChosenDate(e.target.value)}
              className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35]"
            />
          </div>
          <div>
            <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">Time</label>
            <select
              value={time}
              onChange={(e) => setTime(e.target.value)}
              className="w-full px-2 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
            >
              {TIMES.map((slot) => (
                <option key={slot} value={slot}>
                  {clockTime(slot)}
                </option>
              ))}
            </select>
          </div>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="w-full py-2 px-3 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50 flex items-center justify-center space-x-1.5"
        >
          <UserCheck className="w-3.5 h-3.5 text-[#C07D63]" />
          <span>{saving ? "Booking..." : "Book session"}</span>
        </button>
      </form>
    </div>
  );
}
