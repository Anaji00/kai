"use client";

import React, { useEffect, useState } from "react";
import { CRMTaskTemplatePreview, CRMTripItem, applyTaskTemplate, fetchTaskTemplates } from "@/lib/sidecar-api";
import { formatDay, holdsPlace, officeToday } from "@/lib/crm-display";

interface TaskTemplatePickerProps {
  trips: CRMTripItem[];
  /** Called with a message once tasks were saved. */
  onAdded: (message: string) => void;
  onError: (message: string) => void;
}

const failureText = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

const isOpenTask = (task: CRMTaskTemplatePreview["tasks"][number]) => Boolean(task.due_date) && !task.already_added;

/** Adds one of the team's checklists to a booking. The due dates come from the booking, and are shown before saving. */
export default function TaskTemplatePicker({ trips, onAdded, onError }: TaskTemplatePickerProps) {
  const today = officeToday();
  const bookings = trips.filter((t) => holdsPlace(t.status) || t.status === "COMPLETED");
  const nextBooking = bookings
    .filter((t) => t.starts_on && t.starts_on >= today)
    .sort((a, b) => a.starts_on!.localeCompare(b.starts_on!))[0];

  const [chosenTripId, setChosenTripId] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [loaded, setLoaded] = useState<{ tripId: string; templates: CRMTaskTemplatePreview[] } | null>(null);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  // A guest with one booking needs no choice. In the list of every booking, nothing is chosen for the user.
  const tripId = chosenTripId || (new Set(bookings.map((t) => t.client_id)).size === 1 ? (nextBooking || bookings[0]).id : "");

  useEffect(() => {
    if (!tripId) return;
    let current = true;
    fetchTaskTemplates(tripId)
      .then((res) => current && setLoaded({ tripId, templates: res.templates }))
      .catch((err) => current && onError(failureText(err, "Could not load the checklists")));
    return () => {
      current = false;
    };
    // onError changes on every render of the parent and does not affect what is loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tripId]);

  if (bookings.length === 0) return <p className="text-xs text-[#5C6B5E]">Add a booking first. Checklist dates are counted from it.</p>;

  const templates = loaded?.tripId === tripId ? loaded.templates : [];
  const template = templates.find((t) => t.id === templateId) || templates[0];
  const chosen = template ? template.tasks.filter((t) => isOpenTask(t) && !skipped.includes(t.key)) : [];
  const undated = Boolean(template) && !bookings.find((t) => t.id === tripId)?.starts_on;

  const save = async () => {
    if (!template || chosen.length === 0 || saving) return;
    setSaving(true);
    try {
      const { added } = await applyTaskTemplate(tripId, template.id, chosen.map((t) => t.key));
      onAdded(added.length === 1 ? "1 task added." : `${added.length} tasks added.`);
    } catch (err) {
      onError(failureText(err, "The checklist was not added"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="p-3 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] space-y-2.5 text-xs text-[#2D3E35]">
      <div className="flex flex-wrap gap-2">
        <select
          aria-label="Booking"
          value={tripId}
          onChange={(e) => {
            setChosenTripId(e.target.value);
            setSkipped([]);
          }}
          className="flex-1 min-w-[180px] px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
        >
          <option value="" disabled>
            Choose a booking
          </option>
          {bookings.map((t) => (
            <option key={t.id} value={t.id}>
              {[t.client_name, t.title, t.dates || "no dates"].filter(Boolean).join(", ")}
            </option>
          ))}
        </select>
        {templates.length > 0 && (
          <select
            aria-label="Checklist"
            value={template?.id}
            onChange={(e) => {
              setTemplateId(e.target.value);
              setSkipped([]);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
          >
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
      </div>

      {undated && <p className="text-rose-800">This booking has no retreat dates yet. Add them first, because the due dates are counted from them.</p>}

      {template && !undated && (
        <>
          <ul className="space-y-1.5">
            {template.tasks.map((task) => (
              <li key={task.key}>
                <label className={`flex items-start gap-2 ${isOpenTask(task) ? "cursor-pointer" : "opacity-60"}`}>
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    disabled={!isOpenTask(task)}
                    checked={isOpenTask(task) && !skipped.includes(task.key)}
                    onChange={() =>
                      setSkipped((prev) => (prev.includes(task.key) ? prev.filter((k) => k !== task.key) : [...prev, task.key]))
                    }
                  />
                  <span>
                    <span className="block font-semibold">{task.title}</span>
                    <span className="block text-[#5C6B5E]">
                      {task.already_added
                        ? "Already on this booking"
                        : task.due_date
                        ? `${task.late ? `Today, usually ${task.timing}` : `${formatDay(task.due_date)}, ${task.timing}`}. ${task.assigned_to}`
                        : "The time for this has passed"}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <button
            type="button"
            onClick={save}
            disabled={saving || chosen.length === 0}
            className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white font-bold cursor-pointer"
          >
            {saving ? "Adding..." : chosen.length === 1 ? "Add 1 task" : `Add ${chosen.length} tasks`}
          </button>
        </>
      )}
    </div>
  );
}
