"use client";

import React, { useState, useEffect } from "react";
import {
  MapPin,
  Building2,
  CheckCircle2,
  Clock,
  RefreshCw,
  Edit3,
  Check,
} from "lucide-react";
import { notify } from "@/lib/portal-dialog";
import { failureText } from "@/lib/api-error";
import {
  fetchStagedLeads,
  addStudio,
  approveStagedLead,
  updateStagedLead,
  StagedLead,
} from "@/lib/sidecar-api";

const EMPTY_STUDIO = { business_name: "", location: "", contact_name: "", email: "", phone: "", website: "", category: "studio" };

const STUDIO_FIELDS: Array<{ key: Exclude<keyof typeof EMPTY_STUDIO, "category">; label: string; type: string }> = [
  { key: "business_name", label: "Name", type: "text" },
  { key: "location", label: "City", type: "text" },
  { key: "contact_name", label: "Contact person", type: "text" },
  { key: "email", label: "Email", type: "email" },
  { key: "phone", label: "Phone", type: "tel" },
  { key: "website", label: "Website", type: "text" },
];

const STUDIO_TYPES = [
  { id: "studio", label: "Yoga or pilates studio" },
  { id: "practitioner", label: "Teacher or practitioner" },
  { id: "clinic", label: "Health clinic" },
  { id: "corporate", label: "Business group" },
];

const INPUT =
  "mt-1 w-full text-xs font-normal bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg p-2.5 text-[#2D3E35] focus:outline-none focus:border-[#2D3E35]";

export default function LeadsQueuePage() {
  const [leads, setLeads] = useState<StagedLead[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [draft, setDraft] = useState(EMPTY_STUDIO);
  const [adding, setAdding] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [editingLeadId, setEditingLeadId] = useState<string | null>(null);
  const [editedThesis, setEditedThesis] = useState<string>("");
  const [loading, setLoading] = useState(true);

  const loadLeads = async () => {
    setLoading(true);
    try {
      const data = await fetchStagedLeads(statusFilter);
      setLeads(data);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    const fetchLeads = async () => {
      try {
        const data = await fetchStagedLeads(statusFilter);
        if (active) {
          setLeads(data);
          setLoading(false);
        }
      } catch (e) {
        console.error(e);
        if (active) setLoading(false);
      }
    };
    fetchLeads();
    return () => {
      active = false;
    };
  }, [statusFilter]);

  const handleAdd = async (event: React.FormEvent) => {
    event.preventDefault();
    setAdding(true);
    try {
      const filled = Object.fromEntries(Object.entries(draft).filter(([, value]) => value.trim()));
      const added = await addStudio({ ...filled, business_name: draft.business_name });
      setDraft(EMPTY_STUDIO);
      if (statusFilter === "APPROVED") setStatusFilter("ALL");
      else setLeads((prev) => [added, ...prev]);
      notify(`${added.business_name} was added.`);
    } catch (e) {
      notify(failureText(e, "The studio was not added. Your text is still in the form."), "error");
    } finally {
      setAdding(false);
    }
  };

  const handleApproveLead = async (leadId: string) => {
    setApprovingId(leadId);
    try {
      const updated = await approveStagedLead(leadId, "Kareena Islam");
      setLeads((prev) => prev.map((l) => (l.id === leadId ? updated : l)));
    } catch (e) {
      console.error(e);
      notify(failureText(e, "The studio was not approved."), "error");
    } finally {
      setApprovingId(null);
    }
  };

  const handleSaveThesis = async (leadId: string) => {
    try {
      const updated = await updateStagedLead(leadId, { outreach_thesis: editedThesis });
      setLeads((prev) => prev.map((l) => (l.id === leadId ? updated : l)));
      setEditingLeadId(null);
    } catch (e) {
      console.error(e);
      notify(failureText(e, "The note was not saved. Your text is still in the box."), "error");
    }
  };

  return (
    <div className="space-y-8">
      {/* Header & Worker Trigger */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="font-serif text-3xl font-bold text-[#2D3E35] tracking-tight">
            Partner studios
          </h1>
          <p className="text-sm text-[#5C6B5E] mt-1">
            Studios and clinics that could send guests to our retreats.
          </p>
        </div>

        <button
          onClick={loadLeads}
          disabled={loading}
          className="self-start md:self-auto inline-flex items-center space-x-2 px-3 py-1.5 text-xs font-semibold text-[#2D3E35] bg-[#F2ECE4] hover:bg-[#EBE3D8] border border-[#E5DDD0] rounded-md transition-colors"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          <span>Refresh Partners</span>
        </button>
      </div>

      <form onSubmit={handleAdd} className="bg-white rounded-xl border border-[#E5DDD0] p-5 shadow-sm space-y-4">
        <h2 className="font-serif text-base font-bold text-[#2D3E35]">Add a studio</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {STUDIO_FIELDS.map(({ key, label, type }) => (
            <label key={key} className="block text-xs font-semibold text-[#5C6B5E]">
              {label}
              <input
                type={type}
                required={key === "business_name"}
                value={draft[key]}
                onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                className={INPUT}
              />
            </label>
          ))}
          <label className="block text-xs font-semibold text-[#5C6B5E]">
            Type
            <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} className={INPUT}>
              {STUDIO_TYPES.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={adding || !draft.business_name.trim()}
              className="w-full px-4 py-2.5 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] disabled:opacity-50 rounded-lg shadow-sm"
            >
              {adding ? "Adding…" : "Add studio"}
            </button>
          </div>
        </div>
      </form>

      {/* Filter Tabs */}
      <div className="flex items-center space-x-2">
        <span className="text-xs font-semibold text-[#5C6B5E] uppercase tracking-wider">
          Filter Status:
        </span>
        {["ALL", "PENDING_APPROVAL", "APPROVED"].map((st) => (
          <button
            key={st}
            onClick={() => setStatusFilter(st)}
            className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
              statusFilter === st
                ? "bg-[#2D3E35] text-[#FAF7F2]"
                : "text-[#5C6B5E] hover:bg-[#F2ECE4]"
            }`}
          >
            {st === "ALL" ? "All studios" : st.replace(/_/g, " ")}
          </button>
        ))}
      </div>

      {/* Leads Grid */}
      {leads.length === 0 ? (
        <div className="text-center py-12 bg-white rounded-xl border border-[#E5DDD0] shadow-sm">
          <Building2 className="w-8 h-8 text-[#5C6B5E] mx-auto mb-2 opacity-60" />
          <div className="text-sm font-semibold text-[#2D3E35]">No studios yet</div>
          <p className="text-xs text-[#5C6B5E] mt-1">
            Add the first one above.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {leads.map((lead) => {
            const isPending = lead.status === "PENDING_APPROVAL";
            const isApproved = lead.status === "APPROVED";
            const isEditing = editingLeadId === lead.id;

            return (
              <div
                key={lead.id}
                className={`bg-white rounded-xl border transition-all p-5 space-y-4 shadow-sm ${
                  isPending
                    ? "border-[#E5DDD0] hover:border-[#C07D63]"
                    : "border-emerald-200 bg-emerald-50/10"
                }`}
              >
                {/* Header */}
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3 className="font-serif text-xl font-bold text-[#2D3E35]">
                      {lead.business_name}
                    </h3>
                    <div className="flex items-center space-x-2 text-xs text-[#5C6B5E] mt-0.5">
                      <span className="flex items-center space-x-1">
                        <MapPin className="w-3 h-3 text-[#C07D63]" />
                        <span>{lead.location || "No city yet"}</span>
                      </span>
                      <span>&middot;</span>
                      <span className="font-medium text-[#2D3E35]">
                        {STUDIO_TYPES.find((t) => t.id === lead.category)?.label ?? (lead.category || "studio").replace(/_/g, " ")}
                      </span>
                    </div>
                  </div>

                  <span
                    className={`text-xs font-semibold px-2.5 py-0.5 rounded-full flex items-center space-x-1 ${
                      isPending
                        ? "bg-amber-100 text-amber-900 border border-amber-200"
                        : "bg-emerald-100 text-emerald-900 border border-emerald-200"
                    }`}
                  >
                    {isPending ? (
                      <>
                        <Clock className="w-3 h-3 text-amber-700" />
                        <span>PENDING APPROVAL</span>
                      </>
                    ) : (
                      <>
                        <CheckCircle2 className="w-3 h-3 text-emerald-700" />
                        <span>APPROVED</span>
                      </>
                    )}
                  </span>
                </div>

                {/* Contact metadata */}
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[#5C6B5E] bg-[#FAF7F2] p-2.5 rounded-lg border border-[#E5DDD0] empty:hidden">
                  {lead.contact_name && (
                    <span>
                      <strong className="text-[#2D3E35]">Contact:</strong> {lead.contact_name}
                    </span>
                  )}
                  {lead.email && (
                    <span>
                      <strong className="text-[#2D3E35]">Email:</strong> {lead.email}
                    </span>
                  )}
                  {lead.phone && (
                    <span>
                      <strong className="text-[#2D3E35]">Phone:</strong> {lead.phone}
                    </span>
                  )}
                  {lead.website && (
                    <span>
                      <strong className="text-[#2D3E35]">Web:</strong>{" "}
                      <a
                        href={lead.website}
                        target="_blank"
                        rel="noreferrer"
                        className="text-[#C07D63] hover:underline"
                      >
                        {lead.website.replace("https://", "")}
                      </a>
                    </span>
                  )}
                </div>

                {/* Collaboration Thesis */}
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-[#5C6B5E] uppercase tracking-wider">
                      Notes
                    </span>
                    {!isEditing && (
                      <button
                        onClick={() => {
                          setEditingLeadId(lead.id);
                          setEditedThesis(lead.outreach_thesis || "");
                        }}
                        className="inline-flex items-center space-x-1 text-xs text-[#5C6B5E] hover:text-[#2D3E35]"
                      >
                        <Edit3 className="w-3 h-3" />
                        <span>Edit notes</span>
                      </button>
                    )}
                  </div>

                  {isEditing ? (
                    <div className="space-y-2">
                      <textarea
                        rows={4}
                        value={editedThesis}
                        onChange={(e) => setEditedThesis(e.target.value)}
                        className="w-full text-xs font-sans bg-[#FAF7F2] border border-[#2D3E35] rounded-lg p-2.5 text-[#2D3E35] focus:outline-none"
                      />
                      <div className="flex justify-end space-x-2">
                        <button
                          onClick={() => setEditingLeadId(null)}
                          className="px-2.5 py-1 text-xs text-[#5C6B5E] hover:text-[#2D3E35]"
                        >
                          Cancel
                        </button>
                        <button
                          onClick={() => handleSaveThesis(lead.id)}
                          className="px-3 py-1 text-xs font-semibold text-white bg-[#2D3E35] rounded"
                        >
                          Save Changes
                        </button>
                      </div>
                    </div>
                  ) : (
                    <p className="text-xs text-[#2D3E35] bg-[#FAF7F2]/60 p-3 rounded-lg border border-[#E5DDD0] leading-relaxed">
                      {lead.outreach_thesis || "No notes yet."}
                    </p>
                  )}
                </div>

                {/* Footer Action */}
                <div className="pt-2 border-t border-[#E5DDD0]/70 flex items-center justify-between">
                  <span className="text-[11px] text-[#5C6B5E]">
                    {isPending ? "Needs your approval" : isApproved && lead.reviewed_by ? `Approved by ${lead.reviewed_by}` : ""}
                  </span>

                  {isPending ? (
                    <button
                      onClick={() => handleApproveLead(lead.id)}
                      disabled={approvingId === lead.id}
                      className="inline-flex items-center space-x-1.5 px-3.5 py-2 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] rounded-md transition-all shadow-sm"
                    >
                      <Check className="w-3.5 h-3.5" />
                      <span>{approvingId === lead.id ? "Approving..." : "Approve"}</span>
                    </button>
                  ) : (
                    <span className="inline-flex items-center space-x-1 text-xs text-emerald-800 font-semibold bg-emerald-100 px-2.5 py-1 rounded-md">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>Approved</span>
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
