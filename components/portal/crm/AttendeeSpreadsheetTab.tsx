"use client";

import React, { useDeferredValue, useEffect, useMemo, useState } from "react";
import { failureText } from "@/lib/api-error";
import { CRM_COMMAND_EVENT } from "@/lib/portal-form-bus";
import { sameSlug, usd } from "@/lib/crm-display";
import { type Question, askToConfirm, notify } from "@/lib/portal-dialog";
import {
  type CRMClientItem,
  type CRMCohortItem,
  type CRMTripItem,
  correctCrmTripPaidTotal,
  deleteCrmTrip,
  stageCohortChaserBatch,
  updateCrmClient,
  updateCrmTripItinerary,
} from "@/lib/sidecar-api";
import BatchBar from "./roster/BatchBar";
import ChaserPanel, { type Milestone } from "./roster/ChaserPanel";
import QuickAddForm from "./roster/QuickAddForm";
import QuickPayDialog from "./roster/QuickPayDialog";
import RosterTable, { type Sort } from "./roster/RosterTable";
import RosterToolbar, { type ExportKind, type SaveStatus } from "./roster/RosterToolbar";
import { exportGuestsCsv, printDriverSheet, printKitchenSheet, printRoomingList } from "./roster/exports";
import {
  type AttendeeRow,
  type BookingStatus,
  NO_FILTERS,
  type RosterFilters,
  type RosterLens,
  STATUS_CONFIG,
  type SortField,
  filterRows,
  isBookedRow,
  isInactiveRow,
  needsChasing,
  retreatOptions,
  sortRows,
  toAttendeeRows,
} from "./roster/rows";

interface AttendeeSpreadsheetTabProps {
  clients: CRMClientItem[];
  trips: CRMTripItem[];
  cohorts?: CRMCohortItem[];
  onRefreshData?: () => void;
  initialLens?: RosterLens;
  externalSanctuaryFilter?: string;
  initialSearch?: string;
  onInspectGuest?: (clientId: string) => void;
}

const LENSES: RosterLens[] = ["ALL", "ALERTS", "BALANCE_DUE", "MISSING_FLIGHT", "PENDING_CLEARANCE"];
const NO_COHORTS: CRMCohortItem[] = [];

/** What to ask before a status change that is hard to undo or doesn't match the money, or null when it is plain. */
function statusQuestion(row: AttendeeRow, status: BookingStatus): Question | null {
  if (status === "Cancelled") {
    return {
      title: `Cancel ${row.name}'s booking?`,
      body: "Their place goes back on sale. To work out a refund, cancel it in Billing instead.",
      confirmLabel: "Cancel the booking",
      danger: true,
    };
  }
  if (status === "Medical Freeze") {
    return {
      title: `Put ${row.name} on a medical freeze?`,
      body: "They leave the active list until someone clears them.",
      confirmLabel: "Put on medical freeze",
      danger: true,
    };
  }
  if ((status === "Deposit Paid" || status === "Confirmed") && row.amountPaid <= 0) {
    return { title: `Mark ${row.name} as ${status}?`, body: "They have no payment on record.", confirmLabel: `Mark as ${status}` };
  }
  if (row.bookingStatus === "Medical Freeze") {
    return { title: `Move ${row.name} back to ${status}?`, body: "They are on a medical freeze.", confirmLabel: `Move to ${status}` };
  }
  return null;
}

export default function AttendeeSpreadsheetTab({
  clients,
  trips,
  cohorts = NO_COHORTS,
  onRefreshData,
  initialLens,
  externalSanctuaryFilter,
  initialSearch,
  onInspectGuest,
}: AttendeeSpreadsheetTabProps) {
  const retreats = useMemo(() => retreatOptions(cohorts, trips), [cohorts, trips]);
  const [rows, setRows] = useState<AttendeeRow[]>([]);
  const [filters, setFilters] = useState<RosterFilters>(NO_FILTERS);
  const [sort, setSort] = useState<Sort>({ field: "name", order: "asc" });
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [save, setSave] = useState<SaveStatus>({ state: "idle", message: "" });
  const [adding, setAdding] = useState(false);
  const [chaserOpen, setChaserOpen] = useState(false);
  const [payingRow, setPayingRow] = useState<AttendeeRow | null>(null);

  const changeFilters = (change: Partial<RosterFilters>) => setFilters((current) => ({ ...current, ...change }));
  const reportProblem = (message: string) => setSave({ state: "error", message });

  // The server's data replaces what is on screen. Edits in between are shown at once by saveRow.
  useEffect(() => {
    setRows(toAttendeeRows(clients, trips, retreats));
  }, [clients, trips, retreats]);

  useEffect(() => {
    if (initialLens) changeFilters({ lens: initialLens });
  }, [initialLens]);

  useEffect(() => {
    if (externalSanctuaryFilter !== undefined) changeFilters({ retreat: externalSanctuaryFilter });
  }, [externalSanctuaryFilter]);

  useEffect(() => {
    if (initialSearch) changeFilters({ search: initialSearch });
  }, [initialSearch]);

  // The assistant can choose a filter too, also the one that is already set on the page.
  useEffect(() => {
    const handleCommand = (e: Event) => {
      const lens = (e as CustomEvent<{ lens?: RosterLens }>).detail?.lens;
      if (lens && LENSES.includes(lens)) changeFilters({ lens });
    };
    window.addEventListener(CRM_COMMAND_EVENT, handleCommand);
    return () => window.removeEventListener(CRM_COMMAND_EVENT, handleCommand);
  }, []);

  const search = useDeferredValue(filters.search);
  const shownRows = useMemo(
    () => sortRows(filterRows(rows, { ...filters, search }), sort.field, sort.order),
    [rows, filters, search, sort]
  );
  // A guest who is filtered out or deleted is no longer selected, so a batch never reaches someone off screen.
  const selectedRows = shownRows.filter((r) => selectedIds.has(r.id));
  const chaseRows = rows.filter(needsChasing);
  const chaserTargets = (selectedRows.length > 0 ? selectedRows.filter(isBookedRow) : chaseRows).filter(
    (r) => filters.retreat === "ALL" || sameSlug(r.sanctuarySlug, filters.retreat)
  );
  const bookedShown = shownRows.filter(isBookedRow);
  const averageReadiness = bookedShown.length
    ? Math.round(bookedShown.reduce((sum, r) => sum + (r.readinessScore ?? 0), 0) / bookedShown.length)
    : 100;

  /** Runs one change against the CRM and reports what really happened. */
  const runSave = async (action: () => Promise<string>): Promise<boolean> => {
    setSave({ state: "saving", message: "" });
    try {
      setSave({ state: "saved", message: await action() });
      return true;
    } catch (err) {
      reportProblem(failureText(err, "Not saved. Check the connection and try again."));
      return false;
    } finally {
      onRefreshData?.();
    }
  };

  /** Saves the one field that changed. Sending the whole row would write display defaults over real data. */
  const saveRow = async (row: AttendeeRow, changes: Partial<AttendeeRow>, action: () => Promise<unknown>, undo?: () => Promise<unknown>) => {
    const apply = (values: Partial<AttendeeRow>) =>
      setRows((current) => current.map((r) => (r.id === row.id ? { ...r, ...values } : r)));
    apply(changes);
    const saved = await runSave(async () => {
      await action();
      return `Saved ${row.name}`;
    });
    // Only these fields go back, so another edit made meanwhile stays.
    const before = Object.fromEntries(Object.keys(changes).map((key) => [key, row[key as keyof AttendeeRow]]));
    if (!saved) apply(before);
    else if (undo) {
      const takeBack = async () => {
        await undo();
        onRefreshData?.();
        return `${row.name}: the change was undone`;
      };
      notify(`Saved ${row.name}`, "success", { label: "Undo", run: takeBack });
    }
  };

  const handleStatusChange = async (row: AttendeeRow, status: BookingStatus) => {
    const question = statusQuestion(row, status);
    if (question && !(await askToConfirm(question))) return;
    await saveRow(row, { bookingStatus: status }, () =>
      updateCrmTripItinerary(row.id, { status: STATUS_CONFIG[status].dbStatus })
    );
  };

  const handleRetreatChange = async (row: AttendeeRow, slug: string) => {
    const target = cohorts.find((c) => c.slug === slug);
    if (!target) return;
    const places =
      target.spots_remaining > 0
        ? `${target.spots_remaining} ${target.spots_remaining === 1 ? "place is" : "places are"} open.`
        : "That retreat is full.";
    const confirmed = await askToConfirm({
      title: `Move ${row.name} to ${target.title} (${target.dates})?`,
      body: `${places} The price, payments and flight stay as they are.`,
      confirmLabel: "Move the booking",
    });
    if (!confirmed) return;
    await saveRow(row, { sanctuarySlug: slug, sanctuaryName: target.title, checkInDate: target.dates }, () =>
      updateCrmTripItinerary(row.id, { sanctuary_slug: slug, title: target.title, dates: target.dates })
    );
  };

  const handlePaidCorrection = async (row: AttendeeRow, input: string) => {
    const paid = Number(input);
    if (input === "" || !Number.isFinite(paid) || paid < 0) {
      reportProblem("Enter the total paid as a number, zero or more.");
      return;
    }
    const change = Math.round((paid - row.amountPaid) * 100) / 100;
    const confirmed = await askToConfirm({
      title: `Correct ${row.name}'s total paid from ${usd(row.amountPaid)} to ${usd(paid)}?`,
      body:
        `This records a correction of ${change < 0 ? "-" : "+"}${usd(Math.abs(change))}. For a new payment, use the ` +
        "amount due link instead, so its method and reference are kept.",
      confirmLabel: "Correct the total",
    });
    if (!confirmed) return;
    await saveRow(row, { amountPaid: paid, balanceDue: Math.max(0, row.totalPrice - paid) }, () =>
      correctCrmTripPaidTotal(row.id, paid, row.amountPaid)
    );
  };

  const handleDelete = async (row: AttendeeRow) => {
    const confirmed = await askToConfirm({
      title: `Delete ${row.name}'s booking?`,
      body: "Their guest profile is kept.",
      confirmLabel: "Delete the booking",
      danger: true,
    });
    if (!confirmed) return;
    const deleted = await runSave(async () => {
      await deleteCrmTrip(row.id);
      return `Deleted ${row.name}'s booking`;
    });
    if (deleted) setRows((current) => current.filter((r) => r.id !== row.id));
  };

  const stageReminders = async (milestone: Milestone) => {
    const byRetreat = new Map<string, string[]>();
    for (const r of chaserTargets) byRetreat.set(r.sanctuarySlug, [...(byRetreat.get(r.sanctuarySlug) || []), r.id]);
    await runSave(async () => {
      let staged = 0;
      let ready = 0;
      let waiting = 0;
      for (const [slug, trip_ids] of byRetreat) {
        const res = await stageCohortChaserBatch(slug, { milestone, trip_ids });
        staged += res.staged_count;
        ready += res.skipped_ready_count;
        waiting += res.skipped_pending_count;
      }
      window.dispatchEvent(new Event("drafts-updated"));
      return [
        `Reminders ready for review: ${staged}`,
        waiting > 0 && `already waiting: ${waiting}`,
        ready > 0 && `guests who need nothing: ${ready}`,
      ]
        .filter(Boolean)
        .join(", ");
    });
  };

  const copyEmails = async () => {
    const emails = [...new Set(shownRows.filter((r) => !isInactiveRow(r)).map((r) => r.email).filter(Boolean))];
    try {
      await navigator.clipboard.writeText(emails.join(", "));
      setSave({ state: "saved", message: `Copied ${emails.length} email address${emails.length === 1 ? "" : "es"}` });
    } catch {
      reportProblem("The browser did not allow copying. Use Export CSV instead.");
    }
  };

  const handleExport = (kind: ExportKind) => {
    const retreat = cohorts.find((c) => sameSlug(c.slug, filters.retreat));
    const chosen = selectedRows.length > 0 ? selectedRows.filter(isBookedRow) : bookedShown;
    if (kind === "csv") exportGuestsCsv(shownRows, "Guests");
    else if (kind === "rooming") printRoomingList(chosen, retreat);
    else if (kind === "kitchen") printKitchenSheet(bookedShown, retreat);
    else if (kind === "driver") printDriverSheet(bookedShown, retreat);
    else void copyEmails();
  };

  const handleSort = (field: SortField) =>
    setSort((current) => ({ field, order: current.field === field && current.order === "asc" ? "desc" : "asc" }));

  const toggleSelected = (id: string) =>
    setSelectedIds((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  return (
    <div className="space-y-3">
      {adding && (
        <QuickAddForm cohorts={cohorts} runSave={runSave} onProblem={reportProblem} onClose={() => setAdding(false)} />
      )}

      <div className="bg-white rounded-xl border border-[#E5DDD0] p-3 space-y-2.5">
        <RosterToolbar
          rows={rows}
          retreats={retreats}
          filters={filters}
          onFilter={changeFilters}
          save={save}
          chaserOpen={chaserOpen}
          onToggleChaser={() => setChaserOpen((open) => !open)}
          onToggleAdd={() => setAdding((open) => !open)}
          onExport={handleExport}
        />

        {chaserOpen && (
          <ChaserPanel
            rows={chaseRows}
            averageReadiness={averageReadiness}
            recipientCount={chaserTargets.length}
            onStage={stageReminders}
            onClose={() => setChaserOpen(false)}
          />
        )}

        {selectedRows.length > 0 && (
          <BatchBar
            selected={selectedRows}
            runSave={runSave}
            onProblem={reportProblem}
            onClear={() => setSelectedIds(new Set())}
          />
        )}

        <RosterTable
          rows={shownRows}
          retreats={retreats}
          movableTo={new Set(cohorts.map((c) => c.slug))}
          sort={sort}
          onSort={handleSort}
          selectedIds={selectedIds}
          onSelect={toggleSelected}
          onSelectAll={() =>
            setSelectedIds(new Set(selectedRows.length === shownRows.length ? [] : shownRows.map((r) => r.id)))
          }
          onResetFilters={() => setFilters(NO_FILTERS)}
          onRetreatChange={handleRetreatChange}
          onRoomChange={(row, roomTier) =>
            void saveRow(
              row,
              { roomTier },
              () => updateCrmTripItinerary(row.id, { room_tier: roomTier }),
              row.roomTier ? () => updateCrmTripItinerary(row.id, { room_tier: row.roomTier }) : undefined
            )
          }
          onStatusChange={handleStatusChange}
          onPaidCorrection={handlePaidCorrection}
          onDietChange={(row, diet) => {
            const clientId = row.clientId;
            if (!clientId) return reportProblem(`${row.name} has no guest profile yet, so the diet has nowhere to be saved.`);
            void saveRow(
              row,
              { dietaryNotes: diet },
              () => updateCrmClient(clientId, { dietary_requirements: diet }),
              () => updateCrmClient(clientId, { dietary_requirements: row.dietaryNotes })
            );
          }}
          onPay={setPayingRow}
          onDelete={handleDelete}
          onInspectGuest={onInspectGuest}
        />
      </div>

      {payingRow && <QuickPayDialog row={payingRow} runSave={runSave} onClose={() => setPayingRow(null)} />}
    </div>
  );
}
