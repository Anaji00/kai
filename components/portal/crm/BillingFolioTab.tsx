"use client";

import React, { useState } from "react";
import {
  CreditCard,
  Globe,
  Users,
  CheckCircle2,
  Receipt,
  Scale,
  ShieldCheck,
  Lock,
  Printer,
  Sparkles,
  AlertTriangle,
  ArrowRight,
  User,
  Compass,
} from "lucide-react";
import { printBillingFolio, printChargebackDefenseBundle } from "@/lib/print-export";
import {
  CRMTripItem,
  CRMClientItem,
  CRMCommissionItem,
  recordCrmTripSplitPayment,
  settleMultiGuestSplitFolio,
  cancelCrmTripWithPolicy,
  executeCopilotCrmAction,
  fetchCrmCommissions,
  createCrmCommission,
  updateCrmCommission,
  fetchLiveFxRates,
} from "@/lib/sidecar-api";

export interface BillingFolioTabProps {
  trips: CRMTripItem[];
  onRefresh: () => void;
  onNotify: (msg: string) => void;
  clients?: CRMClientItem[];
  onInspectGuest?: (clientId: string) => void;
  onInspectTrip?: (tripId: string) => void;
}

const DEFAULT_FX_RATES: Record<string, number> = {
  USD: 1.0,
  EUR: 1.085,
  GBP: 1.272,
  CHF: 1.134,
  CAD: 0.735,
  MXN: 0.052,
};

export function BillingFolioTab({
  trips,
  onRefresh,
  onNotify,
  clients = [],
  onInspectGuest,
  onInspectTrip,
}: BillingFolioTabProps) {
  const [selectedTripId, setSelectedTripId] = useState<string>(trips[0]?.id || "");
  const [busy, setBusy] = useState<string | null>(null);

  // Billing Sub-Workspace Modes: "payment" (default) | "split" | "commission_calendar" | "cancellation"
  const [billingMode, setBillingMode] = useState<
    "payment" | "split" | "commission_calendar" | "cancellation"
  >("payment");
  const [paymentSubMethod, setPaymentSubMethod] = useState<"card" | "wire">("wire");

  // 1. Offline VAX / Wire Payment Ledger state
  const [currency, setCurrency] = useState<string>("USD");
  const [fxAmount, setFxAmount] = useState<number>(0);
  const [paymentMethod, setPaymentMethod] = useState<string>("VAX VacationAccess / ALGV Card Payment");
  const [txRef, setTxRef] = useState<string>("");
  const [paymentNotes, setPaymentNotes] = useState<string>("Sanctuary deposit payment");
  const [lastPaymentResult, setLastPaymentResult] = useState<{
    amount_recorded: number;
    currency?: string;
    fx_amount?: number;
    fx_rate?: number;
    total_paid: number;
    remaining_balance: number;
    deposit_status: string;
    final_balance_status: string;
    draft_id: number;
  } | null>(null);

  // 2. Shared Villa Proportional Split Folio state (real guest selection)
  const [splitSanctuary, setSplitSanctuary] = useState<string>("puerto-vallarta-2027");
  const [splitVillaTier, setSplitVillaTier] = useState<string>("Two-Bedroom Oceanfront Penthouse Villa");
  const [splitTotalUsd, setSplitTotalUsd] = useState<number>(14500);
  const [splitGuestAId, setSplitGuestAId] = useState<string>("");
  const [splitGuestBId, setSplitGuestBId] = useState<string>("");
  const [splitPctA, setSplitPctA] = useState<number>(50);
  const [splitResult, setSplitResult] = useState<{
    villa_tier: string;
    total_stay_investment: number;
    running_total_allocated: number;
    splits: Array<{
      guest_name: string;
      email: string;
      percentage_share: number;
      share_amount_usd: number;
      paid_usd: number;
      balance_due_usd: number;
      payment_method: string;
      reference: string;
    }>;
  } | null>(null);

  // 3. Cancellation & Insurance Claim Generator state
  const [cancelDaysPrior, setCancelDaysPrior] = useState<number>(42);
  const [cancelReason, setCancelReason] = useState<string>(
    "Medical or family travel change"
  );
  const [medicalCert, setMedicalCert] = useState<boolean>(true);
  const [cancelResult, setCancelResult] = useState<{
    policy_tier: string;
    total_investment: number;
    cash_refund: number;
    concierge_credit: number;
    forfeiture_penalty: number;
    policy_note: string;
    draft_id: number;
  } | null>(null);

  // 4. Sanctuary Direct Credit Card Authorization & Chargeback Shield
  const [cardBrand, setCardBrand] = useState<string>("American Express");
  const [cardLast4, setCardLast4] = useState<string>("");
  const [cardExpiry, setCardExpiry] = useState<string>("");
  const [cardholderName, setCardholderName] = useState<string>("");
  const [billingAddress, setBillingAddress] = useState<string>("");
  const [authConsentSigned, setAuthConsentSigned] = useState<boolean>(false);
  const [cardAuthResult, setCardAuthResult] = useState<{
    auth_code: string;
    deposit_authorized: number;
    balance_scheduled: number;
    timestamp: string;
    shield_active: boolean;
  } | null>(null);

  // Live/Timestamped FX Rates + Manual Override
  const [fxRates, setFxRates] = useState<Record<string, number>>(DEFAULT_FX_RATES);
  const [fxSource, setFxSource] = useState<string>("REFERENCE_FALLBACK");
  const [fxUpdatedAt, setFxUpdatedAt] = useState<string>("");
  const [manualFxOverride, setManualFxOverride] = useState<string>("");

  // Database-Backed Grand Travel & Cruise Commission Ledger
  const [commissionEntries, setCommissionEntries] = useState<CRMCommissionItem[]>([]);
  const [commissionSummary, setCommissionSummary] = useState({
    count: 0,
    total_expected: 0,
    total_invoiced: 0,
    total_received: 0,
    outstanding_commission: 0,
  });
  const [showAddCommission, setShowAddCommission] = useState(false);
  const [commClientName, setCommClientName] = useState("");
  const [commVaxNo, setCommVaxNo] = useState("");
  const [commSupplier, setCommSupplier] = useState("ALGV / VAX VacationAccess");
  const [commGross, setCommGross] = useState<number>(4850);
  const [commRate, setCommRate] = useState<number>(14.5);
  const [commHost, setCommHost] = useState("Kareena Islam");
  const [commSplit, setCommSplit] = useState<number>(90);
  const [commDepositDue, setCommDepositDue] = useState("");
  const [commRoomingDue, setCommRoomingDue] = useState("");
  const [commFinalDue, setCommFinalDue] = useState("");

  const loadCommissions = React.useCallback(async () => {
    try {
      const res = await fetchCrmCommissions();
      setCommissionEntries(res.entries || []);
      if (res.summary) setCommissionSummary(res.summary);
    } catch {
      // Keep UI functional if commission table is empty
    }
  }, []);

  React.useEffect(() => {
    loadCommissions();
    fetchLiveFxRates(false)
      .then((fx) => {
        if (fx?.rates) setFxRates(fx.rates);
        if (fx?.source) setFxSource(fx.source);
        if (fx?.updated_at) setFxUpdatedAt(fx.updated_at);
      })
      .catch(() => null);
  }, [loadCommissions]);

  const activeTrip = trips.find((t) => t.id === selectedTripId) || trips[0];
  const parsedOverride = parseFloat(manualFxOverride);
  const currentFxRate =
    currency !== "USD" && Number.isFinite(parsedOverride) && parsedOverride > 0
      ? parsedOverride
      : fxRates[currency] || 1.0;
  const safeFxAmount = Number.isFinite(fxAmount) && fxAmount > 0 ? fxAmount : 0;
  const convertedUsdPreview = Math.round(safeFxAmount * currentFxRate * 100) / 100;

  const totalInv = Math.max(0, Number(activeTrip?.total_investment || 0));
  const paidAmt = Math.max(0, Number(activeTrip?.paid_amount ?? 0));
  const remainingBal = Math.max(0, Math.round((totalInv - paidAmt) * 100) / 100);
  const percentPaid = totalInv > 0 ? Math.min(100, Math.round((paidAmt / totalInv) * 100)) : 0;

  const handleSelectTrip = (newTripId: string) => {
    setSelectedTripId(newTripId);
    setLastPaymentResult(null);
    setCardAuthResult(null);
    setCancelResult(null);
    const nextTrip = trips.find((t) => t.id === newTripId);
    if (nextTrip) {
      const rem = Math.max(0, Math.round((Number(nextTrip.total_investment || 0) - Number(nextTrip.paid_amount ?? 0)) * 100) / 100);
      setFxAmount(rem);
      setCardholderName(nextTrip.client_name || "");
      setTxRef("");
    }
  };

  const notifyDraftUpdate = (msg: string) => {
    onNotify(msg);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new Event("drafts-updated"));
    }
  };

  const handleRecordPayment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTrip) {
      onNotify("Notice: Please sync or select an active trip first.");
      return;
    }
    if (convertedUsdPreview <= 0) {
      onNotify("Notice: Please enter a positive payment amount greater than $0.");
      return;
    }
    setBusy("payment");
    try {
      const res = await recordCrmTripSplitPayment(
        activeTrip.id,
        convertedUsdPreview,
        paymentMethod,
        txRef,
        paymentNotes,
        currency,
        currentFxRate,
        fxAmount
      );
      setLastPaymentResult(res);
      setTxRef(`VAX-${Date.now().toString().slice(-6)}`);
      notifyDraftUpdate(
        `Recorded ${currency} ${fxAmount.toLocaleString()} ($${res.amount_recorded.toLocaleString()} USD @ ${currentFxRate}) for ${activeTrip.client_name}. Remaining balance: $${res.remaining_balance.toLocaleString()} USD (Draft #${res.draft_id}).`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed to record payment"}`);
    } finally {
      setBusy(null);
    }
  };

  const handleQuickSettleBalance = async () => {
    if (!activeTrip || remainingBal <= 0) return;
    setBusy("quick_settle");
    try {
      const refCode = `SETTLE-DIR-${Date.now().toString().slice(-6)}`;
      const res = await recordCrmTripSplitPayment(
        activeTrip.id,
        remainingBal,
        "Direct Balance Settlement (Cleared)",
        refCode,
        `Final folio balance of $${remainingBal.toLocaleString()} USD settled and cleared in full.`,
        "USD",
        1.0,
        remainingBal
      );
      setLastPaymentResult(res);
      setTxRef(`VAX-${Date.now().toString().slice(-6)}`);
      notifyDraftUpdate(
        `Final Balance Settled: Recorded $${remainingBal.toLocaleString()} USD for ${activeTrip.client_name} (Folio cleared 100%, Draft #${res.draft_id} staged).`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed to settle balance"}`);
    } finally {
      setBusy(null);
    }
  };

  const handleQuickSplitCompanion5050 = async () => {
    if (!activeTrip) return;
    setBusy("split_5050");
    try {
      const matchedClient = clients.find(
        (c) =>
          c.id === activeTrip.client_id ||
          c.full_name.toLowerCase() === activeTrip.client_name.toLowerCase()
      );
      const companionName =
        matchedClient?.companion_name || `${activeTrip.client_name.split(" ")[0]}'s Roommate`;
      const res = await executeCopilotCrmAction({
        form_type: "split_companion_folio",
        action_type: "split_companion_folio",
        target_id: activeTrip.id,
        sanctuary_slug: activeTrip.sanctuary_slug,
        fields: {
          primary_name: activeTrip.client_name,
          companion_name: companionName,
          total_investment: totalInv,
          room_tier: activeTrip.room_tier,
        },
      });
      notifyDraftUpdate(
        res.summary ||
          `Split ${activeTrip.client_name}'s $${totalInv.toLocaleString()} USD folio 50/50 with ${companionName}.`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed 50/50 split"}`);
    } finally {
      setBusy(null);
    }
  };

  const handleCardAuthorization = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTrip) {
      onNotify("Notice: Please select an active trip first.");
      return;
    }
    setBusy("card_auth");
    try {
      const depositAmt = activeTrip.deposit_amount || Math.round(activeTrip.total_investment * 0.3);
      const balanceAmt = activeTrip.final_balance || Math.round(activeTrip.total_investment * 0.7);
      const guestName = cardholderName.trim() || activeTrip.client_name;
      const refCode = `AUTH-KAI-${cardBrand.substring(0, 4).toUpperCase().replace(/[^A-Z]/g, "")}-${cardLast4}`;

      const res = await recordCrmTripSplitPayment(
        activeTrip.id,
        depositAmt,
        `VAULTED_${cardBrand.toUpperCase().replace(/\s+/g, "_")}`,
        refCode,
        `Direct Credit Card Authorization Form executed by ${guestName}. 30% deposit ($${depositAmt.toLocaleString()} USD) authorized; 70% balance ($${balanceAmt.toLocaleString()} USD) scheduled for charge 60 days prior to departure. Zero chargeback liability agreement signed.`,
        "USD",
        1.0,
        depositAmt
      );

      setCardAuthResult({
        auth_code: refCode,
        deposit_authorized: depositAmt,
        balance_scheduled: balanceAmt,
        timestamp: new Date().toLocaleTimeString(),
        shield_active: true,
      });

      notifyDraftUpdate(
        `Direct Credit Card Authorization Secured [${refCode}]: ${guestName} authorized $${depositAmt.toLocaleString()} USD deposit & scheduled $${balanceAmt.toLocaleString()} USD balance (Draft #${res.draft_id} staged).`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed to record card authorization"}`);
    } finally {
      setBusy(null);
    }
  };

  const handleExportChargebackShield = () => {
    if (!activeTrip) {
      onNotify("Please select an active trip first.");
      return;
    }
    const depositAmt = activeTrip.deposit_amount || Math.round(activeTrip.total_investment * 0.3);
    const balanceAmt = activeTrip.final_balance || Math.round(activeTrip.total_investment * 0.7);
    const guestName = cardholderName.trim() || activeTrip.client_name;
    const authCode = cardAuthResult?.auth_code || `AUTH-KAI-${cardBrand.substring(0, 4).toUpperCase().replace(/[^A-Z]/g, "")}-${cardLast4}`;

    printChargebackDefenseBundle({
      trip_id: activeTrip.crm_trip_id || activeTrip.id,
      client_name: guestName,
      client_email: activeTrip.client_email,
      billing_address: billingAddress,
      sanctuary_name: activeTrip.title || "Sanctuary Cohort",
      dates: activeTrip.dates || "Upcoming Cohort",
      room_tier: activeTrip.room_tier || "Oceanfront King Suite",
      total_investment: activeTrip.total_investment || (depositAmt + balanceAmt),
      deposit_authorized: depositAmt,
      balance_scheduled: balanceAmt,
      card_brand: cardBrand,
      card_last4: cardLast4,
      auth_reference: authCode,
      signed_timestamp: cardAuthResult?.timestamp || new Date().toLocaleString(),
      e_signature: guestName,
    });
    onNotify(`Generated Merchant Chargeback Defense Bundle for ${guestName} [${authCode}]`);
  };

  const handleMultiGuestSplitFolio = async () => {
    const guestA = clients.find((c) => c.id === splitGuestAId);
    const guestB = clients.find((c) => c.id === splitGuestBId);
    if (!guestA || !guestB || guestA.id === guestB.id) {
      onNotify("Notice: Please select two distinct guests to split the suite folio.");
      return;
    }
    const pctA = Math.min(99, Math.max(1, Math.round(splitPctA)));
    const pctB = 100 - pctA;
    setBusy("splitfolio");
    try {
      const res = await settleMultiGuestSplitFolio(splitSanctuary, {
        villa_tier: splitVillaTier,
        total_stay_investment: splitTotalUsd,
        split_records: [
          {
            guest_name: guestA.full_name,
            guest_email: guestA.email,
            percentage_share: pctA,
            payment_method: "Primary Suite Allocation",
            transaction_reference: `SPLIT-A-${Date.now().toString().slice(-4)}`,
            notes: `Shared suite share (${pctA}%)`,
          },
          {
            guest_name: guestB.full_name,
            guest_email: guestB.email,
            percentage_share: pctB,
            payment_method: "Co-Occupant Suite Allocation",
            transaction_reference: `SPLIT-B-${Date.now().toString().slice(-4)}`,
            notes: `Shared suite share (${pctB}%)`,
          },
        ],
        operator_name: "Kareena Islam",
      });
      setSplitResult(res);
      notifyDraftUpdate(
        `Split Shared Suite ($${res.running_total_allocated.toLocaleString()} USD across ${guestA.full_name} & ${guestB.full_name}).`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed split folio settlement"}`);
    } finally {
      setBusy(null);
    }
  };

  const handleCancellationPolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTrip) {
      onNotify("Notice: Please select a trip to run cancellation policy calculation.");
      return;
    }
    setBusy("cancel");
    try {
      const res = await cancelCrmTripWithPolicy(
        activeTrip.id,
        cancelDaysPrior,
        cancelReason,
        medicalCert,
        "Kareena Islam"
      );
      setCancelResult(res);
      notifyDraftUpdate(
        `Processed Cancellation Tier [${res.policy_tier}]: Refund $${res.cash_refund.toLocaleString()}, Credit $${res.concierge_credit.toLocaleString()}, Forfeiture $${res.forfeiture_penalty.toLocaleString()} (Draft #${res.draft_id}).`
      );
      onRefresh();
    } catch (err: unknown) {
      onNotify(`Notice: ${err instanceof Error ? err.message : "Failed cancellation policy"}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* Compact Guest Folio Selector + Summary Strip */}
      <div className="bg-white p-4 rounded-xl border border-[#E5DDD0] space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div className="flex items-center gap-2 flex-wrap">
            <select
              value={activeTrip?.id || ""}
              onChange={(e) => handleSelectTrip(e.target.value)}
              className="px-3 py-1.5 text-xs rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35] font-semibold min-w-[260px]"
            >
              {trips.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.client_name} — {t.title} (${t.total_investment.toLocaleString()})
                </option>
              ))}
            </select>

            {activeTrip && remainingBal > 0 && (
              <button
                type="button"
                disabled={busy === "quick_settle"}
                onClick={handleQuickSettleBalance}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold text-white bg-emerald-700 hover:bg-emerald-800 disabled:opacity-50 rounded-lg transition-colors cursor-pointer"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                <span>Settle ${remainingBal.toLocaleString()}</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {activeTrip && onInspectGuest && (
              <button
                type="button"
                onClick={() => {
                  if (activeTrip.client_id) {
                    onInspectGuest(activeTrip.client_id);
                  } else {
                    const matched = clients.find(
                      (c) =>
                        c.email.toLowerCase() === activeTrip.client_email.toLowerCase() ||
                        c.full_name.toLowerCase() === activeTrip.client_name.toLowerCase()
                    );
                    if (matched) onInspectGuest(matched.id);
                  }
                }}
                className="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] cursor-pointer"
              >
                Profile
              </button>
            )}
            <button
              onClick={() => {
                if (!activeTrip) return;
                printBillingFolio({
                  trip_id: activeTrip.id,
                  guest_name: activeTrip.client_name,
                  destination: activeTrip.title || "Puerto Vallarta Sanctuary",
                  currency: "USD",
                  total_investment: activeTrip.total_investment,
                  total_paid: activeTrip.paid_amount || 0,
                  remaining_balance: Math.max(0, activeTrip.total_investment - (activeTrip.paid_amount || 0)),
                  deposit_status: (activeTrip.paid_amount || 0) >= activeTrip.total_investment * 0.25 ? "PAID" : "PENDING",
                  final_balance_status: (activeTrip.paid_amount || 0) >= activeTrip.total_investment ? "SETTLED" : "OPEN",
                  transactions: [
                    {
                      date: new Date().toISOString().split("T")[0],
                      description: "Direct Settlement Record",
                      method: paymentMethod,
                      amount: activeTrip.paid_amount || 0,
                      reference: txRef || `SOV-${activeTrip.id.substring(0, 6)}`,
                    },
                  ],
                });
              }}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-[#FAF7F2] hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] cursor-pointer"
              title="Print itemized folio receipt"
            >
              <Printer className="w-3.5 h-3.5" />
              <span>Receipt</span>
            </button>
          </div>
        </div>

        {/* Single-Row Folio Numbers + Concise Sub-Tabs */}
        {activeTrip && (
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2.5 border-t border-[#E5DDD0]/70 text-xs">
            <div className="flex flex-wrap items-center gap-4 text-[#5C6B5E]">
              <span>
                Total <strong className="text-[#2D3E35] font-mono">${totalInv.toLocaleString()}</strong>
              </span>
              <span>
                Paid <strong className="text-emerald-800 font-mono">${paidAmt.toLocaleString()}</strong> ({percentPaid}%)
              </span>
              <span>
                Due <strong className="text-[#C07D63] font-mono">${remainingBal.toLocaleString()}</strong>
              </span>
              <span>
                Est. Comm (14%) <strong className="text-emerald-800 font-mono">${Math.round(totalInv * 0.14).toLocaleString()}</strong>
              </span>
            </div>

            <div className="flex items-center gap-1 bg-[#F2ECE4] p-0.5 rounded-lg border border-[#E5DDD0]">
              {(
                [
                  { id: "payment", label: "Payment" },
                  { id: "split", label: "Split Folio" },
                  { id: "commission_calendar", label: "Commissions" },
                  { id: "cancellation", label: "Cancellation" },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setBillingMode(t.id)}
                  className={`px-2.5 py-1 rounded-md text-xs font-semibold transition-colors cursor-pointer ${
                    billingMode === t.id
                      ? "bg-white text-[#2D3E35] shadow-xs"
                      : "text-[#5C6B5E] hover:text-[#2D3E35]"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {billingMode === "payment" && (
        <div className="flex items-center justify-end gap-1.5 text-xs">
          <button
            type="button"
            onClick={() => setPaymentSubMethod("wire")}
            className={`px-2.5 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
              paymentSubMethod === "wire"
                ? "bg-[#2D3E35] text-[#FAF7F2]"
                : "text-[#5C6B5E] hover:text-[#2D3E35]"
            }`}
          >
            VAX / Wire / FX
          </button>
          <button
            type="button"
            onClick={() => setPaymentSubMethod("card")}
            className={`px-2.5 py-1 rounded-md font-semibold transition-colors cursor-pointer ${
              paymentSubMethod === "card"
                ? "bg-[#2D3E35] text-[#FAF7F2]"
                : "text-[#5C6B5E] hover:text-[#2D3E35]"
            }`}
          >
            Card Auth Log
          </button>
        </div>
      )}

      {/* 3. MODE: OFFLINE VAX / WIRE PAYMENT TRACKER */}
      {billingMode === "payment" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 animate-in fade-in">
          {/* Main Offline Payment Ledger Form */}
          <div className="lg:col-span-2 bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-4">
            {paymentSubMethod === "card" ? (
              /* OFFLINE VAX CARD AUTHORIZATION RECORD (NO ONLINE CARD CHARGING) */
              <div>
                <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-3 mb-3">
                  <div className="flex items-center space-x-2">
                    <Lock className="w-4 h-4 text-emerald-700" />
                    <h3 className="font-serif text-base font-bold text-[#2D3E35]">
                      Log Offline VAX VacationAccess Card Authorization
                    </h3>
                  </div>
                  <button
                    type="button"
                    onClick={handleExportChargebackShield}
                    className="text-[10px] font-mono bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border border-emerald-300 px-2.5 py-1 rounded font-bold flex items-center gap-1.5 transition-colors cursor-pointer"
                  >
                    <ShieldCheck className="w-3.5 h-3.5 text-emerald-700" />
                    <span>Chargeback Defense Pack</span>
                  </button>
                </div>

                <p className="text-[11px] text-[#5C6B5E] bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-3 py-2 mb-3.5">
                  <strong>Offline Tracker Only:</strong> Cards are charged directly inside VAX VacationAccess / ALGV by Grand Travel &amp; Cruise. Record the last 4 digits and reference code here for audit &amp; folio tracking — never enter full card numbers or CVV.
                </p>

                <form onSubmit={handleCardAuthorization} className="space-y-3.5 text-xs">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Cardholder Name
                      </label>
                      <input
                        type="text"
                        placeholder={activeTrip?.client_name || "Guest Name"}
                        value={cardholderName}
                        onChange={(e) => setCardholderName(e.target.value)}
                        className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
                      />
                    </div>

                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Card Network (Processed in VAX)
                      </label>
                      <select
                        value={cardBrand}
                        onChange={(e) => setCardBrand(e.target.value)}
                        className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold text-[#2D3E35]"
                      >
                        <option value="American Express Centurion">American Express (Centurion / Plat)</option>
                        <option value="Chase Sapphire Reserve">Chase Sapphire Reserve / Preferred</option>
                        <option value="Visa Infinite">Visa Infinite / Signature</option>
                        <option value="Mastercard World Elite">Mastercard World Elite</option>
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Card Last 4 Digits (Reference Only)
                      </label>
                      <input
                        type="text"
                        maxLength={4}
                        value={cardLast4}
                        onChange={(e) => setCardLast4(e.target.value.replace(/\D/g, ""))}
                        className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-mono font-bold text-[#2D3E35]"
                        required
                      />
                    </div>

                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Billing ZIP / Reference Note
                      </label>
                      <input
                        type="text"
                        value={billingAddress}
                        onChange={(e) => setBillingAddress(e.target.value)}
                        placeholder="e.g. 77478 / VAX Res #84920174"
                        className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] text-[#2D3E35]"
                      />
                    </div>
                  </div>

                  {/* Authorization terms schedule */}
                  <div className="p-3 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] space-y-1.5 text-[11px]">
                    <div className="flex justify-between font-semibold text-[#2D3E35]">
                      <span>30% Deposit Processed in VAX:</span>
                      <span className="font-bold text-emerald-800">
                        ${(activeTrip?.deposit_amount || Math.round(totalInv * 0.3)).toLocaleString()} USD
                      </span>
                    </div>
                    <div className="flex justify-between font-semibold text-[#5C6B5E]">
                      <span>70% Final Balance Due (60d Prior):</span>
                      <span>${(activeTrip?.final_balance || Math.round(totalInv * 0.7)).toLocaleString()} USD</span>
                    </div>
                  </div>

                  <label className="flex items-start space-x-2 pt-1 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={authConsentSigned}
                      onChange={(e) => setAuthConsentSigned(e.target.checked)}
                      className="rounded border-[#E5DDD0] mt-0.5 text-[#2D3E35]"
                      required
                    />
                    <span className="text-[10px] text-[#5C6B5E] leading-tight">
                      Confirmed that Grand Travel &amp; Cruise processed this card payment inside VAX VacationAccess / ALGV and signed guest authorization is on file.
                    </span>
                  </label>

                  <button
                    type="submit"
                    disabled={busy !== null || !activeTrip || !authConsentSigned}
                    className="w-full py-2.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] font-semibold transition-colors cursor-pointer disabled:opacity-50"
                  >
                    {busy === "card_auth"
                      ? "Logging VAX Card Settlement..."
                      : `Log Cleared VAX Card Deposit ($${(activeTrip?.deposit_amount || Math.round(totalInv * 0.3)).toLocaleString()} USD)`}
                  </button>
                </form>
              </div>
            ) : (
              /* OFFLINE VAX / WIRE / ACH PAYMENT LEDGER */
              <div>
                <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-3 mb-4">
                  <div className="flex items-center space-x-2">
                    <Globe className="w-4 h-4 text-emerald-700" />
                    <h3 className="font-serif text-base font-bold text-[#2D3E35]">
                      Offline VAX / Wire / ACH Payment Tracker
                    </h3>
                  </div>
                  <span className="text-[10px] font-mono bg-emerald-50 text-emerald-900 border border-emerald-200 px-2 py-0.5 rounded">
                    Advisor Ledger (USD)
                  </span>
                </div>

                <form onSubmit={handleRecordPayment} className="space-y-3.5 text-xs">
                  {/* 1-Click Quick Preset Chips */}
                  {activeTrip && (
                    <div className="flex flex-wrap items-center gap-1.5 p-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0]">
                      <span className="text-[10px] text-[#5C6B5E] font-medium mr-1">1-Click Amount:</span>
                      <button
                        type="button"
                        onClick={() => {
                          setCurrency("USD");
                          setFxAmount(Math.round(totalInv * 0.3));
                        }}
                        className="px-2 py-1 rounded text-[10px] font-semibold bg-white hover:bg-emerald-50 text-emerald-900 border border-emerald-300 transition-colors cursor-pointer"
                      >
                        30% Deposit (${Math.round(totalInv * 0.3).toLocaleString()})
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setCurrency("USD");
                          setFxAmount(remainingBal);
                        }}
                        className="px-2 py-1 rounded text-[10px] font-semibold bg-white hover:bg-blue-50 text-blue-900 border border-blue-300 transition-colors cursor-pointer"
                      >
                        Balance Due (${remainingBal.toLocaleString()})
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setCurrency("USD");
                          setFxAmount(totalInv);
                        }}
                        className="px-2 py-1 rounded text-[10px] font-semibold bg-white hover:bg-[#F2ECE4] text-[#2D3E35] border border-[#E5DDD0] transition-colors cursor-pointer"
                      >
                        Full Total (${totalInv.toLocaleString()})
                      </button>
                    </div>
                  )}

                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Payment Currency
                      </label>
                      <select
                        value={currency}
                        onChange={(e) => {
                          setCurrency(e.target.value);
                          setManualFxOverride("");
                        }}
                        className="w-full px-2.5 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-semibold"
                      >
                        <option value="USD">USD ($) · {(fxRates.USD || 1).toFixed(3)}</option>
                        <option value="EUR">EUR (€) · {(fxRates.EUR || 1.085).toFixed(3)}</option>
                        <option value="GBP">GBP (£) · {(fxRates.GBP || 1.272).toFixed(3)}</option>
                        <option value="CHF">CHF (Fr) · {(fxRates.CHF || 1.134).toFixed(3)}</option>
                        <option value="CAD">CAD ($) · {(fxRates.CAD || 0.735).toFixed(3)}</option>
                        <option value="MXN">MXN ($) · {(fxRates.MXN || 0.052).toFixed(4)}</option>
                      </select>
                      <div className="mt-1 flex items-center justify-between gap-1 text-[10px] text-[#5C6B5E]">
                        <span>
                          {fxSource === "LIVE_OPEN_ER_API" ? "Live FX" : "Ref FX"}
                          {fxUpdatedAt ? ` · ${new Date(fxUpdatedAt).toLocaleDateString()}` : ""}
                        </span>
                        {currency !== "USD" && (
                          <input
                            type="number"
                            step="0.0001"
                            value={manualFxOverride}
                            onChange={(e) => setManualFxOverride(e.target.value)}
                            placeholder="Override rate"
                            className="w-24 px-1.5 py-0.5 rounded border border-[#E5DDD0] bg-white text-[10px] font-mono"
                          />
                        )}
                      </div>
                    </div>

                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Received Amount
                      </label>
                      <input
                        type="number"
                        step="0.01"
                        value={fxAmount}
                        onChange={(e) => setFxAmount(Number(e.target.value))}
                        className="w-full px-2.5 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-bold"
                        required
                      />
                    </div>

                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        USD Settled Value
                      </label>
                      <div className="w-full px-2.5 py-2 rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-950 font-mono font-bold">
                        ${convertedUsdPreview.toLocaleString(undefined, { minimumFractionDigits: 2 })}
                      </div>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        Payment Method
                      </label>
                      <select
                        value={paymentMethod}
                        onChange={(e) => setPaymentMethod(e.target.value)}
                        className="w-full px-2.5 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
                      >
                        <option value="VAX VacationAccess / ALGV Card Payment">VAX VacationAccess / ALGV Card Payment</option>
                        <option value="Domestic Wire / ACH Transfer">Domestic Wire / ACH Transfer</option>
                        <option value="SWIFT International Wire">SWIFT International Wire</option>
                        <option value="Corporate Executive Holding Wire">Corporate Holding Wire</option>
                        <option value="HSA / Letter of Medical Necessity">HSA / Medical Card (Offline)</option>
                      </select>
                    </div>

                    <div>
                      <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                        VAX Res # / Wire Reference
                      </label>
                      <input
                        type="text"
                        value={txRef}
                        onChange={(e) => setTxRef(e.target.value)}
                        className="w-full px-2.5 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-mono"
                        required
                      />
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={busy !== null || !activeTrip}
                    className="w-full py-2.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-[#FAF7F2] font-semibold transition-colors cursor-pointer disabled:opacity-50"
                  >
                    {busy === "payment"
                      ? "Recording Settlement..."
                      : `Post $${convertedUsdPreview.toLocaleString()} USD to Trip Ledger`}
                  </button>
                </form>
              </div>
            )}
          </div>

          {/* Live Settlement Receipt (only renders when a payment or auth was just posted) */}
          {(lastPaymentResult || cardAuthResult) && (
            <div className="space-y-4">
              {lastPaymentResult && (
                <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-xs space-y-2 animate-in fade-in">
                  <div className="flex items-center justify-between">
                    <div className="font-bold text-emerald-950">
                      Posted ${lastPaymentResult.amount_recorded.toLocaleString()} USD
                    </div>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-100 text-emerald-900 border border-emerald-300 font-semibold">
                      Settled
                    </span>
                  </div>
                  <div className="text-[11px] text-emerald-900 space-y-1">
                    <div>
                      Remaining: <strong>${lastPaymentResult.remaining_balance.toLocaleString()} USD</strong>
                    </div>
                    <div>Deposit: <span className="font-semibold">{lastPaymentResult.deposit_status}</span> · Final: <span className="font-semibold">{lastPaymentResult.final_balance_status}</span></div>
                  </div>
                </div>
              )}

              {cardAuthResult && (
                <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-xs space-y-2 animate-in fade-in">
                  <div className="flex items-center space-x-1.5 font-bold text-emerald-950">
                    <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                    <span>Card Authorization Logged</span>
                  </div>
                  <div className="font-mono text-[11px] text-emerald-900 bg-emerald-100/50 p-2 rounded">
                    Ref: {cardAuthResult.auth_code}
                  </div>
                  <div className="text-[11px] text-emerald-900">
                    Authorized: <strong>${cardAuthResult.deposit_authorized.toLocaleString()}</strong> · Scheduled: <strong>${cardAuthResult.balance_scheduled.toLocaleString()}</strong>
                  </div>
                  <button
                    type="button"
                    onClick={handleExportChargebackShield}
                    className="w-full py-2 px-3 rounded-lg bg-emerald-800 hover:bg-emerald-900 text-white font-semibold flex items-center justify-center gap-1.5 text-xs cursor-pointer"
                  >
                    <ShieldCheck className="w-3.5 h-3.5 text-emerald-300" />
                    <span>Export Defense Bundle</span>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 4. MODE: SHARED VILLA SPLIT FOLIO */}
      {billingMode === "split" && (
        <div className="bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-xs space-y-4 animate-in fade-in">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#E5DDD0] pb-3">
            <div>
              <h3 className="font-serif text-base font-bold text-[#2D3E35] flex items-center space-x-2">
                <Users className="w-4 h-4 text-[#2D3E35]" />
                <span>Split a Shared Suite Between Two Guests</span>
              </h3>
              <p className="text-xs text-[#5C6B5E] mt-0.5">
                Pick two booked guests, choose their percentage split, and calculate exact shares with zero cent drift.
              </p>
            </div>
            <button
              onClick={handleMultiGuestSplitFolio}
              disabled={busy !== null || !splitGuestAId || !splitGuestBId || splitGuestAId === splitGuestBId}
              className="px-4 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-[#FAF7F2] text-xs font-semibold transition-colors cursor-pointer shrink-0"
            >
              {busy === "splitfolio" ? "Calculating Shares..." : "Split Suite Folio"}
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">Guest 1 ({splitPctA}%)</label>
              <select
                value={splitGuestAId}
                onChange={(e) => setSplitGuestAId(e.target.value)}
                className="w-full px-2.5 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35]"
              >
                <option value="">Select first guest…</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>{c.full_name}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">Guest 2 ({100 - splitPctA}%)</label>
              <select
                value={splitGuestBId}
                onChange={(e) => setSplitGuestBId(e.target.value)}
                className="w-full px-2.5 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35]"
              >
                <option value="">Select second guest…</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>{c.full_name}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">Suite Total (USD)</label>
              <input
                type="number"
                min={100}
                value={splitTotalUsd}
                onChange={(e) => setSplitTotalUsd(Number(e.target.value))}
                className="w-full px-2.5 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35] font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[#5C6B5E] mb-1">Guest 1 Share (%)</label>
              <input
                type="number"
                min={1}
                max={99}
                value={splitPctA}
                onChange={(e) => setSplitPctA(Math.min(99, Math.max(1, Number(e.target.value) || 50)))}
                className="w-full px-2.5 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#2D3E35] font-mono"
              />
            </div>
          </div>

          {splitResult ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
              {splitResult.splits.map((s, idx) => (
                <div key={idx} className="p-3.5 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-xs space-y-1.5">
                  <div className="flex items-center justify-between font-bold text-[#2D3E35]">
                    <span>{s.guest_name}</span>
                    <span className="font-mono text-emerald-800 bg-emerald-50 px-1.5 py-0.5 rounded border border-emerald-200">
                      {s.percentage_share}% Share
                    </span>
                  </div>
                  <div className="text-base font-serif font-bold text-[#2D3E35]">
                    ${s.share_amount_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })} USD
                  </div>
                  <div className="text-[11px] text-[#5C6B5E]">
                    Paid ${s.paid_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })} &middot;{" "}
                    <span className="font-semibold">
                      Balance due ${s.balance_due_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="p-6 text-center bg-[#FAF7F2] rounded-xl border border-dashed border-[#E5DDD0] space-y-1">
              <Users className="w-5 h-5 text-[#5C6B5E]/50 mx-auto" />
              <div className="font-serif font-bold text-sm text-[#2D3E35]">
                Ready to Split a Shared Suite
              </div>
              <p className="text-xs text-[#5C6B5E] max-w-md mx-auto">
                Choose two guests above and click &quot;Split Suite Folio&quot; to allocate their balances cleanly.
              </p>
            </div>
          )}
        </div>
      )}

      {/* 4B. MODE: COMMISSIONS & 60-DAY BALANCES */}
      {billingMode === "commission_calendar" && (
        <div className="bg-white p-4 rounded-xl border border-[#E5DDD0] space-y-4 animate-in fade-in text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#E5DDD0]">
            <h3 className="font-serif text-base font-bold text-[#2D3E35]">
              Commissions &amp; 60-Day Balances
            </h3>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  if (activeTrip && !commClientName) {
                    setCommClientName(activeTrip.client_name);
                    setCommGross(activeTrip.total_investment || 4850);
                  }
                  setShowAddCommission((prev) => !prev);
                }}
                className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] text-white font-semibold cursor-pointer"
              >
                {showAddCommission ? "Close" : "+ Log Commission"}
              </button>
              <button
                type="button"
                disabled={busy === "batch_settle"}
                onClick={async () => {
                  setBusy("batch_settle");
                  try {
                    const res = await executeCopilotCrmAction({
                      form_type: "batch_crm_update",
                      action_type: "batch_crm_update",
                      fields: { batch_operation: "settle all balances" },
                    });
                    notifyDraftUpdate(
                      res.summary || "Auto-settled all open final balances across the cohort."
                    );
                    onRefresh();
                  } finally {
                    setBusy(null);
                  }
                }}
                className="px-3 py-1.5 rounded-lg bg-emerald-800 hover:bg-emerald-900 text-white font-semibold cursor-pointer disabled:opacity-50"
              >
                {busy === "batch_settle" ? "Settling…" : "Settle All Due"}
              </button>
            </div>
          </div>

          {/* Compact Single-Row Commission Summary */}
          {(() => {
            const activeTripsOnly = trips.filter(
              (t) => !["CANCELLED", "MEDICAL_FREEZE"].includes((t.status || "").toUpperCase())
            );
            const grossTotal = activeTripsOnly.reduce((s, t) => s + Number(t.total_investment || 0), 0);
            const totalPaid = activeTripsOnly.reduce((s, t) => s + Number(t.paid_amount ?? 0), 0);
            const totalDue = Math.max(0, Math.round((grossTotal - totalPaid) * 100) / 100);
            const totalComm14 = Math.round(grossTotal * 0.14 * 100) / 100;
            const advisorNet90 = Math.round(totalComm14 * 0.9 * 100) / 100;
            return (
              <div className="flex flex-wrap items-center gap-4 px-3 py-2 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] text-[#5C6B5E]">
                <span>Gross <strong className="text-[#2D3E35] font-mono">${grossTotal.toLocaleString()}</strong></span>
                <span>Due <strong className="text-[#C07D63] font-mono">${totalDue.toLocaleString()}</strong></span>
                <span>14% Comm <strong className="text-emerald-800 font-mono">${totalComm14.toLocaleString()}</strong></span>
                <span>Advisor (90%) <strong className="text-[#2D3E35] font-mono">${advisorNet90.toLocaleString()}</strong></span>
              </div>
            );
          })()}

          {/* Persisted Grand Travel & Cruise VAX Commission & Supplier Cutoff Ledger */}
          {showAddCommission && (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!commClientName.trim()) return;
                setBusy("add_commission");
                try {
                  await createCrmCommission({
                    trip_id: activeTrip?.id,
                    sanctuary_slug: activeTrip?.sanctuary_slug || "puerto-vallarta-2027",
                    client_name: commClientName.trim(),
                    vax_reservation_number: commVaxNo.trim() || undefined,
                    supplier_name: commSupplier.trim(),
                    gross_booking_amount: Number(commGross) || 0,
                    commission_rate_pct: Number(commRate) || 12,
                    host_advisor: commHost,
                    advisor_split_pct: Number(commSplit) || 90,
                    supplier_deposit_due: commDepositDue || undefined,
                    rooming_list_due: commRoomingDue || undefined,
                    final_supplier_payment_due: commFinalDue || undefined,
                  });
                  onNotify(`Logged commission entry for ${commClientName.trim()} (${commVaxNo || "VAX"}).`);
                  setCommClientName("");
                  setCommVaxNo("");
                  setShowAddCommission(false);
                  await loadCommissions();
                } catch (err) {
                  onNotify(`Notice: ${err instanceof Error ? err.message : "Could not save commission entry"}`);
                } finally {
                  setBusy(null);
                }
              }}
              className="p-4 rounded-xl bg-[#FAF7F2] border border-[#E5DDD0] space-y-3"
            >
              <div className="font-bold text-[#2D3E35]">Log VAX / Supplier Commission &amp; Cutoff Dates</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <input
                  type="text"
                  required
                  value={commClientName}
                  onChange={(e) => setCommClientName(e.target.value)}
                  placeholder="Guest Name *"
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                />
                <input
                  type="text"
                  value={commVaxNo}
                  onChange={(e) => setCommVaxNo(e.target.value)}
                  placeholder="VAX Res # (e.g. VAX-84920174)"
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
                />
                <input
                  type="text"
                  value={commSupplier}
                  onChange={(e) => setCommSupplier(e.target.value)}
                  placeholder="Supplier (ALGV / Marival)"
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                />
                <select
                  value={commHost}
                  onChange={(e) => setCommHost(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                >
                  <option value="Kareena Islam">Advisor: Kareena Islam</option>
                  <option value="Armaan Islam">Advisor: Armaan Islam</option>
                  <option value="Shared 50/50">Shared 50/50</option>
                </select>
                <input
                  type="number"
                  value={commGross}
                  onChange={(e) => setCommGross(Number(e.target.value))}
                  placeholder="Gross Booking ($)"
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
                />
                <div className="grid grid-cols-2 gap-1.5">
                  <input
                    type="number"
                    step="0.5"
                    value={commRate}
                    onChange={(e) => setCommRate(Number(e.target.value))}
                    title="Commission %"
                    placeholder="Comm %"
                    className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
                  />
                  <input
                    type="number"
                    step="5"
                    value={commSplit}
                    onChange={(e) => setCommSplit(Number(e.target.value))}
                    title="Advisor Split %"
                    placeholder="Split %"
                    className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white font-mono"
                  />
                </div>
                <input
                  type="date"
                  value={commDepositDue}
                  onChange={(e) => setCommDepositDue(e.target.value)}
                  title="Supplier Deposit Cutoff"
                  className="px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                />
                <div className="grid grid-cols-2 gap-1.5">
                  <input
                    type="date"
                    value={commRoomingDue}
                    onChange={(e) => setCommRoomingDue(e.target.value)}
                    title="Rooming List Due"
                    className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                  />
                  <input
                    type="date"
                    value={commFinalDue}
                    onChange={(e) => setCommFinalDue(e.target.value)}
                    title="Final Supplier Payment Due"
                    className="px-2 py-1.5 rounded-lg border border-[#E5DDD0] bg-white"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="submit"
                  disabled={busy === "add_commission"}
                  className="px-4 py-1.5 rounded-lg bg-emerald-800 hover:bg-emerald-900 text-white font-bold cursor-pointer"
                >
                  Save to Commission Ledger
                </button>
              </div>
            </form>
          )}

          {commissionEntries.length > 0 && (
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-serif font-bold text-[#2D3E35]">
                  Tracked Supplier &amp; VAX Commission Ledger ({commissionSummary.count})
                </div>
                <div className="flex flex-wrap gap-3 font-mono text-[11px]">
                  <span>Expected: <strong>${commissionSummary.total_expected.toLocaleString()}</strong></span>
                  <span className="text-amber-800">Invoiced: <strong>${commissionSummary.total_invoiced.toLocaleString()}</strong></span>
                  <span className="text-emerald-800">Received: <strong>${commissionSummary.total_received.toLocaleString()}</strong></span>
                </div>
              </div>
              <div className="overflow-x-auto bg-white rounded-lg border border-[#E5DDD0]">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-[#FAF7F2] text-[#5C6B5E] border-b border-[#E5DDD0] text-[10px]">
                      <th className="py-2 px-3">Guest &amp; VAX #</th>
                      <th className="py-2 px-3">Advisor</th>
                      <th className="py-2 px-3">Supplier Cutoffs</th>
                      <th className="py-2 px-3 text-right">Expected</th>
                      <th className="py-2 px-3 text-right">Received</th>
                      <th className="py-2 px-3 text-center">Status Transition</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E5DDD0]/60">
                    {commissionEntries.map((ce) => (
                      <tr key={ce.id}>
                        <td className="py-2 px-3">
                          <div className="font-bold text-[#2D3E35]">{ce.client_name}</div>
                          <div className="text-[10px] font-mono text-[#5C6B5E]">
                            {ce.vax_reservation_number || "No VAX #"} · {ce.supplier_name}
                          </div>
                        </td>
                        <td className="py-2 px-3 text-[11px]">
                          {ce.host_advisor} ({ce.advisor_split_pct}%)
                        </td>
                        <td className="py-2 px-3 text-[10px] font-mono text-[#5C6B5E]">
                          {ce.supplier_deposit_due && <div>Dep: {ce.supplier_deposit_due}</div>}
                          {ce.rooming_list_due && <div>Rooming: {ce.rooming_list_due}</div>}
                          {ce.final_supplier_payment_due && <div>Final: {ce.final_supplier_payment_due}</div>}
                          {!ce.supplier_deposit_due && !ce.rooming_list_due && !ce.final_supplier_payment_due && "—"}
                        </td>
                        <td className="py-2 px-3 text-right font-mono font-bold text-[#2D3E35]">
                          ${ce.expected_commission.toLocaleString()} ({ce.commission_rate_pct}%)
                        </td>
                        <td className="py-2 px-3 text-right font-mono font-bold text-emerald-800">
                          ${ce.received_commission.toLocaleString()}
                        </td>
                        <td className="py-2 px-3 text-center">
                          <div className="inline-flex items-center gap-1">
                            {(["EXPECTED", "INVOICED", "PAID"] as const).map((st) => (
                              <button
                                key={st}
                                type="button"
                                onClick={async () => {
                                  await updateCrmCommission(ce.id, { status: st });
                                  onNotify(`Commission for ${ce.client_name} marked ${st}.`);
                                  await loadCommissions();
                                }}
                                className={`px-2 py-0.5 rounded text-[10px] font-bold cursor-pointer border ${
                                  ce.status === st
                                    ? st === "PAID"
                                      ? "bg-emerald-700 text-white border-emerald-700"
                                      : st === "INVOICED"
                                      ? "bg-amber-600 text-white border-amber-600"
                                      : "bg-[#2D3E35] text-white border-[#2D3E35]"
                                    : "bg-white text-[#5C6B5E] border-[#E5DDD0] hover:bg-[#FAF7F2]"
                                }`}
                              >
                                {st}
                              </button>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Itemized Commission & 60-Day Balance Table */}
          <div className="overflow-x-auto rounded-xl border border-[#E5DDD0]">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-[#FAF7F2] text-[#5C6B5E] border-b border-[#E5DDD0] text-[11px]">
                  <th className="py-2.5 px-3">Guest &amp; Package</th>
                  <th className="py-2.5 px-3 text-right">Package Gross</th>
                  <th className="py-2.5 px-3 text-right">60-Day Balance Due</th>
                  <th className="py-2.5 px-3 text-right">14.5% ALGV Comm</th>
                  <th className="py-2.5 px-3 text-right">90% Advisor Net</th>
                  <th className="py-2.5 px-3 text-center">Payout Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5DDD0]/70">
                {trips
                  .filter((t) => !["CANCELLED", "MEDICAL_FREEZE"].includes((t.status || "").toUpperCase()))
                  .map((t) => {
                  const inv = Number(t.total_investment || 0);
                  const paid = Number(t.paid_amount ?? 0);
                  const bal = Math.max(0, Math.round((inv - paid) * 100) / 100);
                  const comm = Math.round(inv * 0.145 * 100) / 100;
                  const net90 = Math.round(comm * 0.9 * 100) / 100;
                  return (
                    <tr key={t.id} className="hover:bg-[#FAF8F5]">
                      <td className="py-2.5 px-3">
                        <div className="font-bold text-[#2D3E35]">{t.client_name}</div>
                        <div className="text-[11px] text-[#5C6B5E] truncate max-w-xs">
                          {t.room_tier} · {t.dates || "Jan 28–31, 2027"}
                        </div>
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono font-semibold">
                        ${inv.toLocaleString()}
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono">
                        {bal > 0 ? (
                          <span className="text-amber-800 font-bold">${bal.toLocaleString()}</span>
                        ) : (
                          <span className="text-emerald-800 font-semibold">$0 (Cleared)</span>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono font-bold text-emerald-800">
                        +${comm.toLocaleString()}
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono font-semibold text-[#2D3E35]">
                        +${net90.toLocaleString()}
                      </td>
                      <td className="py-2.5 px-3 text-center">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                            bal === 0
                              ? "bg-emerald-100 text-emerald-900"
                              : "bg-amber-100 text-amber-900"
                          }`}
                        >
                          {bal === 0 ? "VERIFIED FOR PAYOUT" : "AWAITING 70% BAL"}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 5. MODE: CANCELLATION & INSURANCE CLAIMS (Safely Segregated) */}
      {billingMode === "cancellation" && (
        <div className="bg-white p-5 rounded-xl border border-rose-200 shadow-xs space-y-4 animate-in fade-in">
          <div className="flex items-center justify-between border-b border-rose-100 pb-3">
            <div className="flex items-center space-x-2">
              <AlertTriangle className="w-4 h-4 text-rose-700" />
              <h3 className="font-serif text-base font-bold text-rose-950">
                Cancellation &amp; Refund Calculator
              </h3>
            </div>
            <span className="text-[10px] font-mono bg-rose-50 text-rose-900 border border-rose-200 px-2 py-0.5 rounded font-bold">
              Protected Policy Review
            </span>
          </div>

          <p className="text-xs text-rose-900/80 bg-rose-50 p-3 rounded-lg border border-rose-200">
            <strong>Important Operator Notice:</strong> This action evaluates statutory cancellation penalties based on days prior to departure and generates formal insurance documentation for claims.
          </p>

          <form onSubmit={handleCancellationPolicy} className="space-y-3.5 text-xs">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                  Days Prior to Departure
                </label>
                <input
                  type="number"
                  value={cancelDaysPrior}
                  onChange={(e) => setCancelDaysPrior(Number(e.target.value))}
                  className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2] font-bold"
                />
              </div>

              <div className="flex items-end pb-2">
                <label className="flex items-center space-x-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={medicalCert}
                    onChange={(e) => setMedicalCert(e.target.checked)}
                    className="rounded border-[#E5DDD0] text-rose-700"
                  />
                  <span className="text-xs font-semibold text-[#2D3E35]">
                    Physician Medical Certificate On File
                  </span>
                </label>
              </div>
            </div>

            <div>
              <label className="block text-[10px] font-semibold uppercase text-[#5C6B5E] mb-1">
                Clinical / Personal Cancellation Reason
              </label>
              <input
                type="text"
                value={cancelReason}
                onChange={(e) => setCancelReason(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-[#E5DDD0] bg-[#FAF7F2]"
              />
            </div>

            <button
              type="submit"
              disabled={busy !== null || !activeTrip}
              className="w-full py-2.5 rounded-lg bg-rose-800 hover:bg-rose-900 text-white font-semibold transition-colors cursor-pointer disabled:opacity-50"
            >
              {busy === "cancel"
                ? "Calculating Forfeiture & Policy Tiers..."
                : "Calculate Policy Tiers & Stage Insurance Dossier"}
            </button>
          </form>

          {cancelResult && (
            <div className="p-4 rounded-xl bg-rose-50/50 border border-rose-200 text-xs space-y-2 animate-in fade-in">
              <div className="font-bold text-rose-950 flex items-center justify-between">
                <span>Policy Tier: {cancelResult.policy_tier}</span>
                <span className="text-[10px] font-mono text-rose-800">Draft #{cancelResult.draft_id}</span>
              </div>
              <div className="grid grid-cols-3 gap-2 pt-1 text-[11px]">
                <div className="p-2 bg-white rounded border border-rose-200">
                  <span className="block text-[10px] text-[#5C6B5E]">Cash Refund:</span>
                  <strong className="text-emerald-800">${cancelResult.cash_refund.toLocaleString()} USD</strong>
                </div>
                <div className="p-2 bg-white rounded border border-rose-200">
                  <span className="block text-[10px] text-[#5C6B5E]">Concierge Credit:</span>
                  <strong className="text-blue-800">${cancelResult.concierge_credit.toLocaleString()} USD</strong>
                </div>
                <div className="p-2 bg-white rounded border border-rose-200">
                  <span className="block text-[10px] text-[#5C6B5E]">Forfeited / Retained:</span>
                  <strong className="text-rose-800">${cancelResult.forfeiture_penalty.toLocaleString()} USD</strong>
                </div>
              </div>
              <p className="text-[11px] text-[#5C6B5E] pt-1">{cancelResult.policy_note}</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default BillingFolioTab;
