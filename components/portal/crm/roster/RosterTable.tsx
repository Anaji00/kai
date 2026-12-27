"use client";

import React from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, FileText, Plane, Printer, RotateCcw, Trash2 } from "lucide-react";
import { DIET_UNKNOWN } from "@/lib/crm-display";
import EditableCell from "./EditableCell";
import { printGuestDossier } from "./exports";
import {
  type AttendeeRow,
  BOOKING_STATUSES,
  type BookingStatus,
  ROOM_TIER_OPTIONS,
  type RetreatOption,
  STATUS_CONFIG,
  type SortField,
  isBookedRow,
  isInactiveRow,
} from "./rows";

export interface Sort {
  field: SortField;
  order: "asc" | "desc";
}

interface RosterTableProps {
  rows: AttendeeRow[];
  retreats: RetreatOption[];
  /** Retreats a booking can be moved to. */
  movableTo: Set<string>;
  sort: Sort;
  onSort: (field: SortField) => void;
  selectedIds: Set<string>;
  onSelect: (id: string) => void;
  onSelectAll: () => void;
  onResetFilters: () => void;
  onRetreatChange: (row: AttendeeRow, slug: string) => void;
  onRoomChange: (row: AttendeeRow, roomTier: string) => void;
  onStatusChange: (row: AttendeeRow, status: BookingStatus) => void;
  onPaidCorrection: (row: AttendeeRow, input: string) => void;
  onDietChange: (row: AttendeeRow, diet: string) => void;
  onPay: (row: AttendeeRow) => void;
  onDelete: (row: AttendeeRow) => void;
  onInspectGuest?: (clientId: string) => void;
}

const COLUMNS: Array<{ field: SortField; label: string; className?: string }> = [
  { field: "name", label: "Guest and email" },
  { field: "sanctuaryName", label: "Retreat" },
  { field: "roomTier", label: "Room" },
  { field: "bookingStatus", label: "Status", className: "w-36" },
  { field: "balanceDue", label: "Paid / Total ($)", className: "text-right min-w-40" },
];

function SortIcon({ order }: { order?: Sort["order"] }) {
  const Icon = order === "asc" ? ArrowUp : order === "desc" ? ArrowDown : ArrowUpDown;
  return <Icon className={`w-3 h-3 ml-1 shrink-0 ${order ? "text-[#2D3E35]" : "text-[#5C6B5E]/50"}`} />;
}

export default function RosterTable({
  rows,
  retreats,
  movableTo,
  sort,
  onSort,
  selectedIds,
  onSelect,
  onSelectAll,
  onResetFilters,
  onRetreatChange,
  onRoomChange,
  onStatusChange,
  onPaidCorrection,
  onDietChange,
  onPay,
  onDelete,
  onInspectGuest,
}: RosterTableProps) {
  // Quotes and waitlisted guests owe nothing yet, so they stay out of the money totals.
  const billed = rows.filter((r) => isBookedRow(r) || (r.amountPaid > 0 && !isInactiveRow(r)));
  const totalBilled = billed.reduce((sum, r) => sum + r.totalPrice, 0);
  const totalCollected = billed.reduce((sum, r) => sum + r.amountPaid, 0);
  const totalOutstanding = billed.reduce((sum, r) => sum + r.balanceDue, 0);

  return (
    <div className="overflow-x-auto rounded-lg border border-[#E5DDD0]">
      <table className="w-full text-left text-xs border-collapse">
        <thead>
          <tr className="bg-[#F7F4EE] text-[#5C6B5E] font-semibold border-b border-[#E5DDD0] text-[11px]">
            <th className="py-2.5 px-3 w-8 text-center">
              <input
                type="checkbox"
                checked={rows.length > 0 && rows.every((r) => selectedIds.has(r.id))}
                onChange={onSelectAll}
                className="rounded border-[#E5DDD0] text-[#2D3E35] focus:ring-[#2D3E35] cursor-pointer"
                title="Select every guest shown"
              />
            </th>
            {COLUMNS.map(({ field, label, className }) => (
              <th
                key={field}
                aria-sort={sort.field === field ? (sort.order === "asc" ? "ascending" : "descending") : undefined}
                className={`py-2.5 px-3 ${className || ""}`}
              >
                <button
                  type="button"
                  onClick={() => onSort(field)}
                  className="inline-flex items-center cursor-pointer hover:text-[#2D3E35] transition-colors"
                >
                  <span>{label}</span>
                  <SortIcon order={sort.field === field ? sort.order : undefined} />
                </button>
              </th>
            ))}
            <th className="py-2.5 px-3">Diet and flight</th>
            <th className="py-2.5 px-3 w-20 text-center">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#E5DDD0]/70">
          {rows.length === 0 ? (
            <tr>
              <td colSpan={8} className="py-12 text-center text-[#5C6B5E] bg-[#FAF8F5]">
                <div className="max-w-xs mx-auto space-y-2">
                  <p className="font-semibold text-[#2D3E35] text-xs">No matching guests found</p>
                  <p className="text-[11px] text-[#5C6B5E]">
                    No guest matches this search and these filters.
                  </p>
                  <button
                    type="button"
                    onClick={onResetFilters}
                    className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-white border border-[#E5DDD0] text-[#2D3E35] hover:bg-[#F2ECE4] transition-colors shadow-xs cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5 text-[#5C6B5E]" />
                    <span>Clear search and filters</span>
                  </button>
                </div>
              </td>
            </tr>
          ) : (
            rows.map((row) => {
              const statusConfig = STATUS_CONFIG[row.bookingStatus];
              const initials = row.name
                .split(" ")
                .map((n) => n[0])
                .join("")
                .slice(0, 2)
                .toUpperCase();

              return (
                <tr
                  key={row.id}
                  className="hover:bg-[#FAF8F5] transition-colors group"
                >
                  <td className="py-2.5 px-3 text-center">
                    <input
                      type="checkbox"
                      checked={selectedIds.has(row.id)}
                      onChange={() => onSelect(row.id)}
                        aria-label={`Select ${row.name}`}
                      className="rounded border-[#E5DDD0] text-[#2D3E35] focus:ring-[#2D3E35] cursor-pointer"
                    />
                  </td>

                  <td className="py-2 px-3">
                    <div className="flex items-center gap-2.5">
                      <button
                        type="button"
                        onClick={() => row.clientId && onInspectGuest?.(row.clientId)}
                        title="Open this guest"
                        className="w-7 h-7 rounded-full bg-[#2D3E35] text-amber-200 text-[10px] font-bold flex items-center justify-center shrink-0 cursor-pointer hover:ring-2 hover:ring-emerald-600 transition-all"
                      >
                        {initials || "G"}
                      </button>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => row.clientId && onInspectGuest?.(row.clientId)}
                            className="font-semibold text-[#2D3E35] hover:text-[#C07D63] hover:underline text-left text-xs truncate cursor-pointer flex-1 min-w-0"
                            title="Open this guest"
                          >
                            {row.name}
                          </button>
                          <span
                            title={
                              (row.missingItems || []).length > 0
                                ? `Missing: ${(row.missingItems || []).join(", ")}`
                                : "Ready to travel"
                            }
                            className={`text-[10px] font-mono font-semibold px-1.5 py-0.2 rounded-full shrink-0 ${
                              (row.readinessScore ?? 0) >= 95
                                ? "bg-emerald-50 text-emerald-700"
                                : (row.readinessScore ?? 0) >= 60
                                ? "bg-amber-50 text-amber-800"
                                : "bg-rose-50 text-rose-700"
                            }`}
                          >
                            {row.readinessScore ?? 0}%
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <span className="text-[11px] text-[#5C6B5E] truncate px-1">
                            {row.email || "No email on file"}
                          </span>
                          {row.companionName && (
                            <span className="text-[10px] text-amber-900 bg-amber-50 px-1.5 rounded border border-amber-200 whitespace-nowrap shrink-0">
                              + {row.companionName}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  </td>

                  <td className="py-2.5 px-3">
                    <select
                      value={row.sanctuarySlug}
                      aria-label={`Retreat for ${row.name}`}
                      onChange={(e) => onRetreatChange(row, e.target.value)}
                      className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                    >
                      {retreats.map((s) => (
                        <option
                          key={s.slug}
                          value={s.slug}
                          disabled={s.slug !== row.sanctuarySlug && !movableTo.has(s.slug)}
                        >
                          {s.name.split(",")[0]}
                        </option>
                      ))}
                    </select>
                  </td>

                  <td className="py-2.5 px-3">
                    <select
                      value={row.roomTier}
                      aria-label={`Room for ${row.name}`}
                      onChange={(e) => onRoomChange(row, e.target.value)}
                      className="w-full text-xs bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1.5 py-1 rounded border border-transparent hover:border-[#E5DDD0] text-[#2D3E35] font-medium cursor-pointer"
                    >
                      {!ROOM_TIER_OPTIONS.includes(row.roomTier) && (
                        <option value={row.roomTier}>{row.roomTier || "Not chosen"}</option>
                      )}
                      {ROOM_TIER_OPTIONS.map((room) => (
                        <option key={room} value={room}>
                          {room}
                        </option>
                      ))}
                    </select>
                  </td>

                  <td className="py-2 px-3">
                    <select
                      value={row.bookingStatus}
                      aria-label={`Status for ${row.name}`}
                      onChange={(e) => onStatusChange(row, e.target.value as BookingStatus)}
                      className={`w-full py-1 px-2 rounded-md font-semibold text-center text-xs text-white cursor-pointer transition-colors border-0 ${statusConfig.bg}`}
                    >
                      {BOOKING_STATUSES.map((status) => (
                        <option key={status} value={status} className={`bg-white font-bold ${STATUS_CONFIG[status].option}`}>
                          {status}
                        </option>
                      ))}
                    </select>
                  </td>

                  <td className="py-2 px-3 text-right">
                    <div className="flex items-center justify-end gap-0.5">
                      <span className="text-[11px] text-[#5C6B5E]">$</span>
                      <EditableCell
                        type="number"
                        label={`Total paid by ${row.name}`}
                        value={String(row.amountPaid)}
                        onCommit={(value) => onPaidCorrection(row, value)}
                        className="w-18 text-right font-semibold text-emerald-800 bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                      />
                    </div>
                    <div className="flex items-center justify-end gap-1.5 text-[10px] whitespace-nowrap">
                      <span className="text-[#5C6B5E]">
                        / ${row.totalPrice.toLocaleString()}
                      </span>
                      {isInactiveRow(row) ? (
                        <span className="text-[#5C6B5E]">{row.bookingStatus}</span>
                      ) : row.balanceDue <= 0 ? (
                        <span className="text-emerald-700 font-semibold">Paid</span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => onPay(row)}
                          className="text-amber-800 hover:text-emerald-800 underline decoration-dotted font-semibold cursor-pointer"
                          title="Record a payment"
                        >
                          ${row.balanceDue.toLocaleString()} due
                        </button>
                      )}
                    </div>
                  </td>

                  <td className="py-2 px-3">
                    <EditableCell
                      label={`Dietary needs of ${row.name}`}
                      value={row.dietaryNotes}
                      placeholder={DIET_UNKNOWN}
                      onCommit={(value) => onDietChange(row, value)}
                      className="w-full text-xs text-[#2D3E35] bg-transparent hover:bg-white focus:bg-white focus:outline-none px-1 py-0.5 rounded border border-transparent hover:border-[#E5DDD0]"
                    />
                    {row.healthNotes && (
                      <div className="text-[10px] text-amber-900 px-1 truncate" title={row.healthNotes}>
                        Health: {row.healthNotes}
                      </div>
                    )}
                    <div className="text-[10px] text-[#5C6B5E] px-1 truncate flex items-center gap-1">
                      <Plane className="w-3 h-3 text-[#5C6B5E] shrink-0" />
                      <span>{row.flightDetails || "No flight on file"}</span>
                    </div>
                  </td>

                  <td className="py-2 px-2 text-center">
                    <div className="flex items-center justify-center gap-1 opacity-75 group-hover:opacity-100 transition-opacity">
                      {row.clientId && onInspectGuest && (
                        <button
                          type="button"
                          onClick={() => onInspectGuest(row.clientId!)}
                          title="Open this guest"
                          className="p-1.5 text-emerald-800 hover:bg-emerald-50 rounded transition-colors cursor-pointer"
                        >
                          <FileText className="w-3.5 h-3.5" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => printGuestDossier(row)}
                        title="Print the guest sheet"
                        className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#EBE3D8] rounded transition-colors cursor-pointer"
                      >
                        <Printer className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDelete(row)}
                        title="Delete booking"
                        className="p-1.5 text-[#5C6B5E] hover:text-rose-600 hover:bg-rose-50 rounded transition-colors cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })
          )}
        </tbody>
        {rows.length > 0 && (
          <tfoot>
            <tr className="bg-[#FAF8F5] text-xs font-bold text-[#2D3E35] border-t border-[#E5DDD0]">
              <td className="py-2.5 px-3" colSpan={5}>
                Total ({rows.length} {rows.length === 1 ? "Guest" : "Guests"})
              </td>
              <td className="py-2.5 px-3 text-right">
                <span className="text-emerald-800">
                  ${totalCollected.toLocaleString()} Paid
                </span>{" "}
                <span className="text-[#5C6B5E] font-normal">
                  / ${totalBilled.toLocaleString()}
                </span>
                {totalOutstanding > 0 && (
                  <div className="text-[10px] text-amber-800">
                    ${totalOutstanding.toLocaleString()} balance due
                  </div>
                )}
              </td>
              <td colSpan={2} />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
