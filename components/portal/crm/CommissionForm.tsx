"use client";

import React, { useState } from "react";
import { failureText } from "@/lib/api-error";
import { ADVISOR_SPLIT_PCT, EXPECTED_COMMISSION_PCT } from "@/lib/crm-display";
import { CRMTripItem, createCrmCommission } from "@/lib/sidecar-api";

interface CommissionFormProps {
  /** The booking open in Billing, which fills in the guest and amount. */
  booking?: CRMTripItem;
  onSaved: () => Promise<void>;
  onNotify: (message: string) => void;
}

/** Closes after saving, so the next commission starts from an empty form. */
export default function CommissionForm({ booking, onSaved, onNotify }: CommissionFormProps) {
  const [clientName, setClientName] = useState(booking?.client_name || "");
  const [vaxNumber, setVaxNumber] = useState("");
  const [supplier, setSupplier] = useState("ALGV / VAX VacationAccess");
  const [gross, setGross] = useState<number>(booking?.total_investment || 0);
  const [rate, setRate] = useState<number>(EXPECTED_COMMISSION_PCT);
  const [advisor, setAdvisor] = useState("Kareena Islam");
  const [split, setSplit] = useState<number>(ADVISOR_SPLIT_PCT);
  const [depositDue, setDepositDue] = useState("");
  const [roomingDue, setRoomingDue] = useState("");
  const [finalDue, setFinalDue] = useState("");
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const name = clientName.trim();
    if (!name) return;
    if (!(gross > 0)) {
      onNotify("Notice: Enter the booking amount the commission is based on.");
      return;
    }
    // Only link the open booking when the entry is for that guest.
    const linked = booking?.client_name === name ? booking : undefined;
    setSaving(true);
    try {
      await createCrmCommission({
        trip_id: linked?.id,
        sanctuary_slug: linked?.sanctuary_slug || "not-linked",
        client_name: name,
        vax_reservation_number: vaxNumber.trim() || undefined,
        supplier_name: supplier.trim(),
        gross_booking_amount: gross,
        commission_rate_pct: rate,
        host_advisor: advisor,
        advisor_split_pct: split,
        supplier_deposit_due: depositDue || undefined,
        rooming_list_due: roomingDue || undefined,
        final_supplier_payment_due: finalDue || undefined,
      });
      onNotify(`Commission for ${name} saved.`);
      await onSaved();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The commission was not saved")}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-3"
    >
      <div className="font-bold text-[#2D3E35]">New commission</div>
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
        <input
          type="text"
          required
          value={clientName}
          onChange={(e) => setClientName(e.target.value)}
          placeholder="Guest name"
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
        />
        <input
          type="text"
          value={vaxNumber}
          onChange={(e) => setVaxNumber(e.target.value)}
          placeholder="VAX reservation number"
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
        />
        <input
          type="text"
          value={supplier}
          onChange={(e) => setSupplier(e.target.value)}
          placeholder="Supplier"
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
        />
        <select
          value={advisor}
          onChange={(e) => setAdvisor(e.target.value)}
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
        >
          <option value="Kareena Islam">Advisor: Kareena Islam</option>
          <option value="Armaan Islam">Advisor: Armaan Islam</option>
          <option value="Shared 50/50">Shared 50/50</option>
        </select>
        <input
          type="number"
          value={gross}
          onChange={(e) => setGross(Number(e.target.value))}
          placeholder="Booking amount ($)"
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
        />
        <div className="grid grid-cols-2 gap-1.5">
          <input
            type="number"
            step="0.5"
            value={rate}
            onChange={(e) => setRate(Number(e.target.value))}
            title="Commission %"
            aria-label="Commission %"
            placeholder="Comm %"
            className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
          />
          <input
            type="number"
            step="5"
            value={split}
            onChange={(e) => setSplit(Number(e.target.value))}
            title="Advisor share %"
            aria-label="Advisor share %"
            placeholder="Split %"
            className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
          />
        </div>
        <input
          type="date"
          value={depositDue}
          onChange={(e) => setDepositDue(e.target.value)}
          title="Resort deposit deadline"
          aria-label="Resort deposit deadline"
          className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
        />
        <div className="grid grid-cols-2 gap-1.5">
          <input
            type="date"
            value={roomingDue}
            onChange={(e) => setRoomingDue(e.target.value)}
            title="Rooming list deadline"
            aria-label="Rooming list deadline"
            className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
          />
          <input
            type="date"
            value={finalDue}
            onChange={(e) => setFinalDue(e.target.value)}
            title="Final payment to the resort"
            aria-label="Final payment to the resort"
            className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
          />
        </div>
      </div>
      <div className="flex justify-end gap-2">
        <button
          type="submit"
          disabled={saving}
          className="px-4 py-1.5 rounded-lg bg-emerald-800 hover:bg-emerald-900 text-white font-bold cursor-pointer"
        >
          Save commission
        </button>
      </div>
    </form>
  );
}
