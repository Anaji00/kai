"use client";

import React, { useState, useEffect } from "react";
import {
  Calendar as CalendarIcon,
  Plus,
  Filter,
  Download,
  Copy,
  Check,
  Plane,
  Clock,
  MapPin,
  Sparkles,
  Users,
  ChevronRight,
  ExternalLink
} from "lucide-react";
import {
  fetchCalendarEvents,
  createCalendarEvent,
  getCalendarIcsFeedUrl,
  CalendarEvent
} from "@/lib/sidecar-api";

export default function OperatorCalendarView() {
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedSanctuary, setSelectedSanctuary] = useState("ALL");
  const [selectedCategory, setSelectedCategory] = useState("ALL");
  const [showAddModal, setShowAddModal] = useState(false);
  const [copiedFeed, setCopiedFeed] = useState(false);

  // New Event Form State
  const [newTitle, setNewTitle] = useState("");
  const [newCategory, setNewCategory] = useState("CONSULTATION");
  const [newSanctuary, setNewSanctuary] = useState("nosara");
  const [newGuestName, setNewGuestName] = useState("");
  const [newStartTime, setNewStartTime] = useState("");
  const [newNotes, setNewNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadEvents = async () => {
    setLoading(true);
    try {
      const data = await fetchCalendarEvents(selectedSanctuary, selectedCategory);
      setEvents(data);
    } catch (err) {
      console.error("Error loading calendar events:", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadEvents();
  }, [selectedSanctuary, selectedCategory]);

  const handleCopyFeedUrl = () => {
    const feedUrl = `${window.location.origin}${getCalendarIcsFeedUrl()}`;
    navigator.clipboard.writeText(feedUrl);
    setCopiedFeed(true);
    setTimeout(() => setCopiedFeed(false), 2500);
  };

  const handleCreateEvent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || !newStartTime) return;
    setSubmitting(true);
    try {
      const startDate = new Date(newStartTime);
      const endDate = new Date(startDate.getTime() + 20 * 60000); // 20 mins default
      await createCalendarEvent({
        title: newTitle,
        category: newCategory,
        sanctuary_slug: newSanctuary,
        guest_name: newGuestName || undefined,
        start_time: startDate.toISOString(),
        end_time: endDate.toISOString(),
        notes: newNotes || undefined,
        location: "Phone / Google Meet"
      });
      setShowAddModal(false);
      setNewTitle("");
      setNewGuestName("");
      setNewStartTime("");
      setNewNotes("");
      await loadEvents();
    } catch (err) {
      console.error(err);
    } finally {
      setSubmitting(false);
    }
  };

  const getCategoryBadge = (category: string) => {
    switch (category) {
      case "COHORT":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-50 border border-emerald-200 text-emerald-800">
            <Users className="w-3 h-3" />
            Retreat Group (12–14 Max)
          </span>
        );
      case "CONSULTATION":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-50 border border-amber-200 text-amber-900">
            <Clock className="w-3 h-3" />
            Guest Alignment Call
          </span>
        );
      case "FLIGHT_ARRIVAL":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-sky-50 border border-sky-200 text-sky-900">
            <Plane className="w-3 h-3" />
            Guest Flight Arrival
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[#F2ECE4] text-[#5C6B5E] border border-[#E5DDD0]">
            {category}
          </span>
        );
    }
  };

  return (
    <div className="space-y-5">
      {/* Header Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-5 rounded-2xl bg-white border border-[#E5DDD0] shadow-xs">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-serif font-bold text-[#2D3E35]">Retreat &amp; Call Calendar</h1>
            <span className="text-[11px] px-2.5 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium">
              Live Schedule
            </span>
          </div>
          <p className="text-xs text-[#5C6B5E] mt-1">
            Upcoming retreat cohorts, guest alignment calls, and booked airport arrivals.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleCopyFeedUrl}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] text-xs font-medium text-[#2D3E35] transition-colors cursor-pointer"
          >
            {copiedFeed ? <Check className="w-3.5 h-3.5 text-emerald-700" /> : <Copy className="w-3.5 h-3.5 text-[#5C6B5E]" />}
            <span>{copiedFeed ? "iCal URL Copied!" : "Copy iCal Link"}</span>
          </button>

          <a
            href={getCalendarIcsFeedUrl()}
            download="kai_retreat_calendar.ics"
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-[#FAF7F2] hover:bg-[#F2ECE4] border border-[#E5DDD0] text-xs font-medium text-[#2D3E35] transition-colors"
          >
            <Download className="w-3.5 h-3.5 text-[#5C6B5E]" />
            <span>Download .ics</span>
          </a>

          <button
            onClick={() => setShowAddModal(true)}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold text-xs transition-colors shadow-xs cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5 text-[#D9967E]" />
            <span>Schedule Call</span>
          </button>
        </div>
      </div>

      {/* Filter Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl bg-white border border-[#E5DDD0]">
        <div className="flex flex-wrap items-center gap-1.5">
          <Filter className="w-3.5 h-3.5 text-[#5C6B5E]" />
          <span className="text-xs font-medium text-[#5C6B5E]">Retreat:</span>
          {["ALL", "puerto-vallarta-2027", "nosara", "amalfi", "bali", "riviera-maya"].map(slug => (
            <button
              key={slug}
              onClick={() => setSelectedSanctuary(slug)}
              className={`px-2.5 py-1 text-xs rounded-lg transition-colors cursor-pointer ${
                selectedSanctuary === slug
                  ? "bg-[#2D3E35] text-[#FAF7F2] font-semibold"
                  : "text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4]"
              }`}
            >
              {slug === "ALL"
                ? "All Retreats"
                : slug === "puerto-vallarta-2027"
                ? "Puerto Vallarta"
                : slug.charAt(0).toUpperCase() + slug.slice(1).replace("-", " ")}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium text-[#5C6B5E]">Type:</span>
          {["ALL", "COHORT", "CONSULTATION", "FLIGHT_ARRIVAL"].map(cat => (
            <button
              key={cat}
              onClick={() => setSelectedCategory(cat)}
              className={`px-2.5 py-1 text-xs rounded-lg transition-colors cursor-pointer ${
                selectedCategory === cat
                  ? "bg-[#C07D63] text-white font-semibold"
                  : "text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4]"
              }`}
            >
              {cat === "ALL" ? "All" : cat === "COHORT" ? "Retreat Dates" : cat === "CONSULTATION" ? "Calls" : "Flight Arrivals"}
            </button>
          ))}
        </div>
      </div>

      {/* Events Timeline */}
      {loading ? (
        <div className="p-12 text-center text-xs text-[#5C6B5E]">
          Loading retreat schedule &amp; consultations…
        </div>
      ) : events.length === 0 ? (
        <div className="p-12 text-center text-xs text-[#5C6B5E] bg-white rounded-2xl border border-[#E5DDD0]">
          No calendar events match the selected filters.
        </div>
      ) : (
        <div className="space-y-2.5">
          {events.map(ev => {
            const startDate = new Date(ev.start_time);
            const dateStr = startDate.toLocaleDateString("en-US", {
              weekday: "short",
              month: "short",
              day: "numeric",
              year: "numeric"
            });
            const timeStr = startDate.toLocaleTimeString("en-US", {
              hour: "2-digit",
              minute: "2-digit"
            });

            return (
              <div
                key={ev.id}
                className="p-4 rounded-xl bg-white border border-[#E5DDD0] hover:border-[#2D3E35]/40 transition-all flex flex-col md:flex-row md:items-center justify-between gap-4"
              >
                <div className="flex items-start gap-4">
                  <div className="w-12 h-12 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] flex flex-col items-center justify-center text-center shrink-0">
                    <span className="text-[10px] uppercase font-semibold text-[#C07D63]">
                      {startDate.toLocaleDateString("en-US", { month: "short" })}
                    </span>
                    <span className="text-base font-bold text-[#2D3E35] leading-none">
                      {startDate.getDate()}
                    </span>
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center gap-2.5 flex-wrap">
                      <h3 className="text-sm font-semibold text-[#2D3E35]">{ev.title}</h3>
                      {getCategoryBadge(ev.category)}
                    </div>

                    <div className="flex items-center gap-4 text-xs text-[#5C6B5E] flex-wrap">
                      <span className="flex items-center gap-1">
                        <Clock className="w-3.5 h-3.5 text-[#C07D63]" />
                        {dateStr} at {timeStr}
                      </span>
                      {ev.location && (
                        <span className="flex items-center gap-1">
                          <MapPin className="w-3.5 h-3.5 text-[#C07D63]" />
                          {ev.location}
                        </span>
                      )}
                      {ev.guest_name && (
                        <span className="text-[#2D3E35] font-medium">
                          Guest: {ev.guest_name}
                        </span>
                      )}
                    </div>

                    {ev.notes && (
                      <p className="text-xs text-[#5C6B5E] pt-0.5 leading-relaxed">
                        {ev.notes}
                      </p>
                    )}
                  </div>
                </div>

                <div className="shrink-0 flex items-center gap-2">
                  <span className="text-[11px] font-medium px-2.5 py-1 rounded-lg bg-[#FAF7F2] text-[#5C6B5E] border border-[#E5DDD0]">
                    {ev.sanctuary_slug ? ev.sanctuary_slug.replace(/-/g, " ") : "General"}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Add Event Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#1F2C25]/45 backdrop-blur-xs animate-in fade-in duration-200">
          <div className="w-full max-w-md bg-[#FAF7F2] border border-[#E5DDD0] rounded-2xl shadow-2xl p-6 text-[#2D3E35] space-y-4">
            <h2 className="text-lg font-serif font-bold text-[#2D3E35]">Schedule Guest Alignment Call</h2>
            <form onSubmit={handleCreateEvent} className="space-y-3 text-xs">
              <div>
                <label className="block text-[#5C6B5E] font-medium mb-1">Guest Name</label>
                <input
                  type="text"
                  value={newGuestName}
                  onChange={e => {
                    setNewGuestName(e.target.value);
                    if (!newTitle) setNewTitle(`Alignment Call: ${e.target.value}`);
                  }}
                  placeholder="Guest full name"
                  className="w-full px-3 py-2 bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
                />
              </div>

              <div>
                <label className="block text-[#5C6B5E] font-medium mb-1">Event Title</label>
                <input
                  type="text"
                  value={newTitle}
                  onChange={e => setNewTitle(e.target.value)}
                  placeholder="e.g. Alignment Call with Guest"
                  className="w-full px-3 py-2 bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
                  required
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[#5C6B5E] font-medium mb-1">Retreat</label>
                  <select
                    value={newSanctuary}
                    onChange={e => setNewSanctuary(e.target.value)}
                    className="w-full px-3 py-2 bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
                  >
                    <option value="puerto-vallarta-2027">Puerto Vallarta, Mexico</option>
                    <option value="nosara">Nosara, Costa Rica</option>
                    <option value="amalfi">Amalfi Coast, Italy</option>
                    <option value="bali">Ubud &amp; Sidemen, Bali</option>
                    <option value="riviera-maya">Riviera Maya, Mexico</option>
                  </select>
                </div>

                <div>
                  <label className="block text-[#5C6B5E] font-medium mb-1">Date &amp; Time</label>
                  <input
                    type="datetime-local"
                    value={newStartTime}
                    onChange={e => setNewStartTime(e.target.value)}
                    className="w-full px-3 py-2 bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
                    required
                  />
                </div>
              </div>

              <div>
                <label className="block text-[#5C6B5E] font-medium mb-1">Notes</label>
                <textarea
                  value={newNotes}
                  onChange={e => setNewNotes(e.target.value)}
                  rows={2}
                  placeholder="Room preference, wellness goals, or flight questions…"
                  className="w-full px-3 py-2 bg-white border border-[#E5DDD0] rounded-lg text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-3 border-t border-[#E5DDD0]">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="px-3.5 py-1.5 rounded-lg bg-[#F2ECE4] text-[#2D3E35] hover:bg-[#EBE3D8] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="px-4 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold cursor-pointer"
                >
                  {submitting ? "Saving…" : "Save Call"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
