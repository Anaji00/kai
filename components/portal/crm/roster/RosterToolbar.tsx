"use client";

import React, { useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Copy, Download, FileText, Plane, Plus, RefreshCw, Search, Sparkles, Utensils, X } from "lucide-react";
import {
  type AttendeeRow,
  BOOKING_STATUSES,
  type RetreatOption,
  type RosterFilters,
  type RosterLens,
  countInLens,
  needsChasing,
} from "./rows";

export interface SaveStatus {
  state: "idle" | "saving" | "saved" | "error";
  message: string;
}

export type ExportKind = "csv" | "rooming" | "kitchen" | "driver" | "emails";

interface RosterToolbarProps {
  rows: AttendeeRow[];
  retreats: RetreatOption[];
  filters: RosterFilters;
  onFilter: (change: Partial<RosterFilters>) => void;
  save: SaveStatus;
  chaserOpen: boolean;
  onToggleChaser: () => void;
  onToggleAdd: () => void;
  onExport: (kind: ExportKind) => void;
}

const LENSES: Array<{ lens: RosterLens; label: string; active: string }> = [
  { lens: "ALL", label: "All", active: "bg-[#2D3E35] text-[#FAF7F2]" },
  { lens: "BALANCE_DUE", label: "Balances", active: "bg-[#C07D63] text-white" },
  { lens: "MISSING_FLIGHT", label: "Flights", active: "bg-blue-800 text-white" },
  { lens: "PENDING_CLEARANCE", label: "Clearance", active: "bg-rose-700 text-white" },
  { lens: "ALERTS", label: "Dietary", active: "bg-amber-800 text-white" },
];

const EXPORTS = [
  { kind: "csv", label: "Export CSV", icon: Download, color: "text-[#5C6B5E]" },
  { kind: "rooming", label: "Rooming list", icon: FileText, color: "text-emerald-700" },
  { kind: "kitchen", label: "Kitchen diet sheet", icon: Utensils, color: "text-amber-700" },
  { kind: "driver", label: "Airport driver sheet", icon: Plane, color: "text-blue-700" },
  { kind: "emails", label: "Copy guest emails", icon: Copy, color: "text-[#5C6B5E]" },
] as const;

export default function RosterToolbar({
  rows,
  retreats,
  filters,
  onFilter,
  save,
  chaserOpen,
  onToggleChaser,
  onToggleAdd,
  onExport,
}: RosterToolbarProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // "/" jumps to the search box
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName || "");
      if (e.key !== "/" || typing) return;
      e.preventDefault();
      searchInputRef.current?.focus();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  return (
    <>
      <div className="flex flex-col md:flex-row items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 w-full md:w-auto flex-1">
          <div className="relative flex-1 min-w-[200px] max-w-xs">
            <Search className="w-3.5 h-3.5 text-[#5C6B5E] absolute left-3 top-2.5" />
            <input
              ref={searchInputRef}
              type="text"
              value={filters.search}
              onChange={(e) => onFilter({ search: e.target.value })}
              placeholder="Search guests, flights, rooms, diet… (/)"
              className="w-full pl-9 pr-8 py-1.5 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#2D3E35]"
            />
            {filters.search && (
              <button
                type="button"
                onClick={() => onFilter({ search: "" })}
                className="absolute right-2.5 top-2.5 text-[#5C6B5E] hover:text-[#2D3E35] cursor-pointer"
                title="Clear search"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          <select
            value={filters.retreat}
            aria-label="Retreat"
            onChange={(e) => onFilter({ retreat: e.target.value })}
            className="text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-2.5 py-1.5 text-[#2D3E35] focus:outline-none cursor-pointer"
          >
            <option value="ALL">All retreats</option>
            {retreats.map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name.split("(")[0].trim()}
              </option>
            ))}
          </select>

          <select
            value={filters.status}
            aria-label="Status"
            onChange={(e) => onFilter({ status: e.target.value })}
            className="text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-2.5 py-1.5 text-[#2D3E35] focus:outline-none cursor-pointer"
          >
            <option value="ALL">All statuses</option>
            {BOOKING_STATUSES.map((status) => (
              <option key={status} value={status}>
                {status}
              </option>
            ))}
          </select>

          {save.state === "saving" && (
            <span className="text-[11px] text-amber-700 flex items-center gap-1">
              <RefreshCw className="w-3 h-3 animate-spin" /> Saving…
            </span>
          )}
          {save.state === "saved" && (
            <span role="status" className="text-[11px] text-emerald-700 flex items-center gap-1">
              <CheckCircle2 className="w-3 h-3" /> {save.message || "Saved"}
            </span>
          )}
          {save.state === "error" && (
            <span role="alert" className="text-[11px] text-rose-700 font-semibold flex items-center gap-1">
              <AlertCircle className="w-3 h-3 shrink-0" /> {save.message || "Not saved"}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 relative">
          <button
            type="button"
            onClick={() => onToggleAdd()}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 bg-[#2D3E35] hover:bg-[#1f2c25] text-white text-xs font-semibold rounded-lg transition-colors cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5 text-emerald-300" />
            <span>Add guest</span>
          </button>

          <button
            type="button"
            onClick={() => setMenuOpen((open) => !open)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] text-xs font-semibold rounded-lg transition-colors cursor-pointer"
          >
            <Download className="w-3.5 h-3.5 text-[#5C6B5E]" />
            <span>Export</span>
          </button>

          {menuOpen && (
            <div className="absolute right-0 top-9 w-52 rounded-xl bg-white border border-[#E5DDD0] shadow-lg p-1.5 z-30 text-xs space-y-0.5">
              {EXPORTS.map(({ kind, label, icon: Icon, color }) => (
                <button
                  key={kind}
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onExport(kind);
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[#FAF7F2] text-[#2D3E35] flex items-center gap-2 cursor-pointer"
                >
                  <Icon className={`w-3.5 h-3.5 ${color}`} />
                  <span>{label}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-[#E5DDD0]/70">
        <div className="flex items-center gap-1.5 flex-wrap">
          {LENSES.map(({ lens, label, active }) => (
            <button
              key={lens}
              type="button"
              aria-pressed={filters.lens === lens}
              onClick={() => onFilter({ lens })}
              className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all cursor-pointer ${
                filters.lens === lens ? active : "bg-[#FAF7F2] text-[#5C6B5E] hover:text-[#2D3E35]"
              }`}
            >
              {label} ({countInLens(rows, lens)})
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => onToggleChaser()}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold transition cursor-pointer border ${chaserOpen
              ? "bg-[#2D3E35] text-[#FAF7F2] border-[#2D3E35]"
              : "bg-amber-50 hover:bg-amber-100 text-amber-900 border-amber-200"
              }`}
          >
            <Sparkles className="w-3 h-3 text-amber-600" />
            <span>Remind guests ({rows.filter(needsChasing).length})</span>
          </button>
        </div>
      </div>
    </>
  );
}
