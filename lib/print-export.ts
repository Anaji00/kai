/**
 * KAI Wellness Retreats & Sanctuary CRM — One-Click Print & Export Engine
 * Generates styled, brand-accurate KAI Sanctuary HTML print documents in a dedicated window.
 */

import { DIET_UNKNOWN, formatDay, usd } from "@/lib/crm-display";
import { notify } from "@/lib/portal-dialog";
import type { CRMPaymentRecord } from "@/lib/sidecar-api";

interface ManifestGuest {
  guest_name: string;
  room_tier?: string;
  dietary_notes?: string;
  clinical_flags?: string[];
  flight?: string;
  arrival?: string;
}

interface CohortPrintData {
  title: string;
  dates: string;
  location: string;
  capacity: number;
  guests: ManifestGuest[];
  kitchen_protocols?: string[];
}

interface BillingFolioPrintData {
  trip_id: string;
  guest_name: string;
  destination: string;
  trip_status: string;
  currency: string;
  total_investment: number;
  total_paid: number;
  remaining_balance: number;
  deposit_status: string;
  final_balance_status: string;
  transactions?: Array<{
    date: string;
    description: string;
    method: string;
    amount: number;
    reference: string;
  }>;
}

interface ClinicalDossierPrintData {
  client_name: string;
  sanctuary: string;
  room_tier: string;
  overall_severity: string;
  blocked_modalities: string[];
  clinical_findings: Array<{
    category: string;
    rule: string;
    safe_alternative: string;
  }>;
  dietary_notes?: string;
  deterministic_hash: string;
}

function escHtml(value: unknown): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function openPrintWindow(title: string, bodyHtml: string): void {
  if (typeof window === "undefined") return;

  const printWindow = window.open("", "_blank", "width=900,height=800,menubar=no,toolbar=no,location=no,status=no");
  if (!printWindow) {
    notify("Your browser blocked the print window. Allow pop-ups for this site, then try again.", "error");
    return;
  }

  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>${escHtml(title)} — KAI Sanctuary Dossier</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Cinzel:wght@400;600&family=Inter:wght@300;400;500;600&display=swap');
    
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: 'Inter', -apple-system, sans-serif;
      color: #2D3E35;
      background: #FFFFFF;
      padding: 32px;
      font-size: 13px;
      line-height: 1.5;
    }
    .header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      border-bottom: 2px solid #E5DDD0;
      padding-bottom: 20px;
      margin-bottom: 24px;
    }
    .logo-seal {
      display: inline-flex;
      align-items: center;
      gap: 10px;
    }
    .seal-icon {
      width: 36px;
      height: 36px;
      background: #FAF7F2;
      border: 1px solid #E5DDD0;
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-family: 'Cinzel', serif;
      font-size: 16px;
      color: #7A3E2C;
    }
    .brand-title {
      font-family: 'Cinzel', serif;
      font-size: 18px;
      letter-spacing: 0.15em;
      text-transform: uppercase;
      color: #2D3E35;
    }
    .brand-subtitle {
      font-size: 10px;
      letter-spacing: 0.2em;
      text-transform: uppercase;
      color: #5C6B5E;
    }
    .badge {
      display: inline-block;
      padding: 4px 10px;
      border-radius: 9999px;
      font-size: 10px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.1em;
      background: #FAF7F2;
      border: 1px solid #E5DDD0;
      color: #5C6B5E;
    }
    .badge-alert {
      background: #FFF1F0;
      border-color: #FFA39E;
      color: #CF1322;
    }
    .badge-success {
      background: #F6FFED;
      border-color: #B7EB8F;
      color: #389E0D;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin-top: 16px;
      margin-bottom: 24px;
    }
    th, td {
      border: 1px solid #E5DDD0;
      padding: 10px 12px;
      text-align: left;
    }
    th {
      background: #FAF7F2;
      font-weight: 600;
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: #5C6B5E;
    }
    .summary-card {
      background: #FAF7F2;
      border: 1px solid #E5DDD0;
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 20px;
    }
    .footer {
      margin-top: 40px;
      padding-top: 16px;
      border-top: 1px solid #E5DDD0;
      display: flex;
      justify-content: space-between;
      font-size: 10px;
      color: #5C6B5E;
    }
    @media print {
      body { padding: 0; }
      .no-print { display: none; }
    }
  </style>
</head>
<body>
  <div class="no-print" style="margin-bottom: 16px; display: flex; justify-content: flex-end; gap: 8px;">
    <button onclick="window.print()" style="background: #2D3E35; color: #FAF7F2; border: none; padding: 8px 16px; border-radius: 9999px; font-size: 12px; cursor: pointer;">Print Document</button>
    <button onclick="window.close()" style="background: #FAF7F2; color: #2D3E35; border: 1px solid #E5DDD0; padding: 8px 16px; border-radius: 9999px; font-size: 12px; cursor: pointer;">Close</button>
  </div>
  ${bodyHtml}
  <div class="footer">
    <span>KAI Wellness Retreats • Confidential Sanctuary Operations</span>
    <span>Generated: ${new Date().toISOString()} • Host Agency: Grand Travel & Cruise</span>
  </div>
</body>
</html>`;

  printWindow.document.open();
  printWindow.document.write(html);
  printWindow.document.close();
}

export function printCohortManifest(data: CohortPrintData): void {
  const rows = data.guests
    .map(
      (g, idx) => `
      <tr>
        <td><strong>${idx + 1}</strong></td>
        <td><strong>${escHtml(g.guest_name)}</strong></td>
        <td>${escHtml(g.room_tier || "Not assigned")}</td>
        <td>${g.flight ? `${escHtml(g.flight)} (${escHtml(g.arrival || "arrival time not on file")})` : "Not on file"}</td>
        <td>${escHtml(g.dietary_notes || DIET_UNKNOWN)}</td>
        <td>${escHtml((g.clinical_flags || []).join(", ") || "None recorded")}</td>
      </tr>`
    )
    .join("");

  const protocolsHtml =
    data.kitchen_protocols && data.kitchen_protocols.length > 0
      ? `
    <div class="summary-card" style="margin-top: 12px;">
      <h4 style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: #5C6B5E; margin-bottom: 6px;">
        Operational &amp; Kitchen Protocols
      </h4>
      <ul style="padding-left: 18px; font-size: 12px; color: #2D3E35;">
        ${data.kitchen_protocols.map((p) => `<li style="margin-bottom: 3px;">${escHtml(p)}</li>`).join("")}
      </ul>
    </div>`
      : "";

  const body = `
    <div class="header">
      <div class="logo-seal">
        <img src="/kai-logo.png" style="width: 38px; height: 38px; border-radius: 50%; object-fit: contain;" alt="KAI Logo" />
        <div>
          <h1 class="brand-title">KAI Wellness Retreats</h1>
          <p class="brand-subtitle">Sanctuary Cohort Manifest &amp; Transit Slip</p>
        </div>
      </div>
      <div style="text-align: right;">
        <span class="badge">${escHtml(data.location)}</span>
        <p style="font-size: 11px; margin-top: 4px; color: #5C6B5E;">${escHtml(data.dates)}</p>
      </div>
    </div>

    <div class="summary-card">
      <h3 style="font-size: 14px; margin-bottom: 6px;">${escHtml(data.title)}</h3>
      <p style="font-size: 12px; color: #5C6B5E;">
        Capacity: ${data.guests.length} / ${Number(data.capacity) || data.guests.length} guests
      </p>
    </div>

    <table>
      <thead>
        <tr>
          <th>#</th>
          <th>Guest Name</th>
          <th>Villa Allocation</th>
          <th>Flight / Arrival</th>
          <th>Dietary Requirements</th>
          <th>Clinical Guidance</th>
        </tr>
      </thead>
      <tbody>
        ${rows || "<tr><td colspan='6'>No guests in current filter view.</td></tr>"}
      </tbody>
    </table>
    ${protocolsHtml}
  `;

  openPrintWindow(`Cohort_Manifest_${data.title.replace(/\s+/g, "_")}`, body);
}

export function printBillingFolio(data: BillingFolioPrintData): void {
  // A cancelled, frozen or postponed trip also owes nothing, which is not the same as being paid.
  const isStopped = /^CANCELLED|^MEDICAL_FREEZE$|^FORCE_MAJEURE_POSTPONED$/.test(data.trip_status);
  const isPaid = !isStopped && data.remaining_balance <= 0;
  const badge = isStopped ? data.trip_status.replaceAll("_", " ") : isPaid ? "PAID IN FULL" : "BALANCE OUTSTANDING";
  const safeTransactions = Array.isArray(data.transactions) ? data.transactions : [];
  const txRows =
    safeTransactions.length > 0
      ? safeTransactions
          .map(
            (tx) => `
      <tr>
        <td>${escHtml(tx.date)}</td>
        <td>${escHtml(tx.description)}</td>
        <td>${escHtml(tx.method)}</td>
        <td><code>${escHtml(tx.reference)}</code></td>
        <td style="text-align: right;"><strong>$${Number(tx.amount || 0).toLocaleString()}</strong></td>
      </tr>`
          )
          .join("")
      : `<tr><td colspan="5" style="text-align: center; color: #5C6B5E; font-style: italic;">No settled VAX VacationAccess or Wire payments recorded yet.</td></tr>`;

  const body = `
    <div class="header">
      <div class="logo-seal">
        <img src="/kai-logo.png" style="width: 38px; height: 38px; border-radius: 50%; object-fit: contain;" alt="KAI Logo" />
        <div>
          <h1 class="brand-title">KAI Wellness Retreats</h1>
          <p class="brand-subtitle">Itemized Billing Folio &amp; Wire Settlement Voucher</p>
        </div>
      </div>
      <div style="text-align: right;">
        <span class="badge ${isPaid ? "badge-success" : isStopped ? "badge-alert" : ""}">
          ${escHtml(badge)}
        </span>
        <p style="font-size: 11px; margin-top: 4px; color: #5C6B5E;">Trip ID: <code>${escHtml(data.trip_id)}</code></p>
      </div>
    </div>

    <div class="summary-card" style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px;">
      <div>
        <span style="font-size: 10px; text-transform: uppercase; color: #5C6B5E;">Client Name</span>
        <h4 style="font-size: 14px; margin-top: 2px;">${escHtml(data.guest_name)}</h4>
        <span style="font-size: 11px; color: #5C6B5E;">Destination: ${escHtml(data.destination)}</span>
      </div>
      <div>
        <span style="font-size: 10px; text-transform: uppercase; color: #5C6B5E;">Total Stay Investment</span>
        <h4 style="font-size: 16px; margin-top: 2px; color: #2D3E35;">$${Number(data.total_investment || 0).toLocaleString()} ${escHtml(data.currency)}</h4>
        <span style="font-size: 11px; color: #389E0D;">Paid: $${Number(data.total_paid || 0).toLocaleString()}</span>
      </div>
      <div>
        <span style="font-size: 10px; text-transform: uppercase; color: #5C6B5E;">Remaining Balance</span>
        <h4 style="font-size: 16px; margin-top: 2px; color: ${data.remaining_balance > 0 ? "#CF1322" : "#389E0D"};">
          $${Number(data.remaining_balance || 0).toLocaleString()} ${escHtml(data.currency)}
        </h4>
        <span style="font-size: 11px; color: #5C6B5E;">Deposit: ${escHtml(data.deposit_status)}</span>
      </div>
    </div>

    <h4 style="font-size: 12px; text-transform: uppercase; letter-spacing: 0.1em; color: #5C6B5E; margin-bottom: 8px;">
      Payment Ledger & Transaction Records
    </h4>
    <table>
      <thead>
        <tr>
          <th>Date</th>
          <th>Description</th>
          <th>Payment Method</th>
          <th>Transaction Reference</th>
          <th style="text-align: right;">Amount (${escHtml(data.currency || "USD")})</th>
        </tr>
      </thead>
      <tbody>
        ${txRows}
      </tbody>
    </table>
  `;

  openPrintWindow(`Billing_Folio_${data.guest_name.replace(/\s+/g, "_")}`, body);
}

export function printGuestClinicalDossier(data: ClinicalDossierPrintData): void {
  const findingsRows = data.clinical_findings
    .map(
      (f, idx) => `
      <tr>
        <td><strong>0${idx + 1}</strong></td>
        <td><span class="badge badge-alert">${escHtml(f.category)}</span></td>
        <td>${escHtml(f.rule)}</td>
        <td><strong style="color: #389E0D;">${escHtml(f.safe_alternative)}</strong></td>
      </tr>`
    )
    .join("");

  const body = `
    <div class="header">
      <div class="logo-seal">
        <img src="/kai-logo.png" style="width: 38px; height: 38px; border-radius: 50%; object-fit: contain;" alt="KAI Logo" />
        <div>
          <h1 class="brand-title">KAI Wellness Retreats</h1>
          <p class="brand-subtitle">Clinical Safety Protocol &amp; Grounding Dossier</p>
        </div>
      </div>
      <div style="text-align: right;">
        <span class="badge ${data.overall_severity.includes("HOLD") ? "badge-alert" : "badge-success"}">
          ${escHtml(data.overall_severity)}
        </span>
        <p style="font-size: 10px; margin-top: 4px; color: #5C6B5E;">SHA-256: <code>${escHtml(data.deterministic_hash.substring(0, 16))}...</code></p>
      </div>
    </div>

    <div class="summary-card">
      <h3 style="font-size: 14px; margin-bottom: 4px;">Guest: ${escHtml(data.client_name)}</h3>
      <p style="font-size: 11px; color: #5C6B5E;">
        Sanctuary: ${escHtml(data.sanctuary)} • Room: ${escHtml(data.room_tier)} • Dietary: ${escHtml(data.dietary_notes || DIET_UNKNOWN)}
      </p>
      ${
        data.blocked_modalities.length > 0
          ? `<p style="margin-top: 8px; font-size: 11px; color: #CF1322; font-weight: 600;">
              Contraindicated / Blocked Modalities: ${escHtml(data.blocked_modalities.join(" • "))}
            </p>`
          : `<p style="margin-top: 8px; font-size: 11px; color: #389E0D;">No blocked activities found by the automatic check. This is not a medical clearance.</p>`
      }
    </div>

    <h4 style="font-size: 12px; text-transform: uppercase; letter-spacing: 0.1em; color: #5C6B5E; margin-bottom: 8px;">
      Deterministic Protocol Findings &amp; Safe Adaptations
    </h4>
    <table>
      <thead>
        <tr>
          <th>#</th>
          <th>Category</th>
          <th>Clinical Guidance Rule</th>
          <th>Prescribed Safe Alternative</th>
        </tr>
      </thead>
      <tbody>
        ${findingsRows || "<tr><td colspan='4'>Nothing flagged by the automatic check.</td></tr>"}
      </tbody>
    </table>
  `;

  openPrintWindow(`Clinical_Dossier_${data.client_name.replace(/\s+/g, "_")}`, body);
}

export interface PaymentDisputeData {
  trip_reference: string;
  client_name: string;
  client_email?: string;
  retreat: string;
  dates: string;
  room_tier: string;
  total_investment: number;
  total_paid: number;
  payments: CRMPaymentRecord[];
  itinerary: string[];
  /** The guest's own signature event from the proposal page, when there is one. */
  signature?: { signed_at: string; description: string } | null;
}

/** Facts on file for a card dispute. It goes to a bank, so it states nothing the CRM has no record of. */
export function printPaymentDisputeRecord(data: PaymentDisputeData): void {
  const paymentRows = data.payments
    .map(
      (p) => `
      <tr>
        <td>${escHtml(formatDay(p.timestamp) || "No date")}</td>
        <td>${escHtml(p.payment_method || "Not recorded")}</td>
        <td><code>${escHtml(p.transaction_reference || "Not recorded")}</code></td>
        <td style="text-align: right;">${escHtml(usd(p.amount))}</td>
      </tr>`
    )
    .join("");

  const signatureHtml = data.signature
    ? `<p>${escHtml(data.signature.description)}</p><p>Signed at: ${escHtml(data.signature.signed_at)}</p>`
    : "<p><strong>No electronic signature on file for this booking.</strong> Attach the guest's signed authorization form.</p>";

  const itineraryHtml =
    data.itinerary.length > 0
      ? `<ul style="padding-left: 20px;">${data.itinerary.map((item) => `<li>${escHtml(item)}</li>`).join("")}</ul>`
      : "<p>No itinerary on file.</p>";

  const body = `
    <div class="header">
      <div>
        <h1 class="brand-title">KAI Wellness Retreats</h1>
        <p class="brand-subtitle">Payment and booking record for a card dispute</p>
      </div>
      <div style="text-align: right;">Booking: <code>${escHtml(data.trip_reference)}</code></div>
    </div>
    <div class="summary-card">
      <p><strong>Guest:</strong> ${escHtml(data.client_name)}${data.client_email ? ` (${escHtml(data.client_email)})` : ""}</p>
      <p><strong>Retreat:</strong> ${escHtml(data.retreat)}, ${escHtml(data.dates)}</p>
      <p><strong>Room:</strong> ${escHtml(data.room_tier || "Not assigned")}</p>
      <p><strong>Total price:</strong> ${escHtml(usd(data.total_investment))} USD. <strong>Paid:</strong> ${escHtml(usd(data.total_paid))} USD.</p>
    </div>
    <h4>Payments recorded</h4>
    <table>
      <thead><tr><th>Date</th><th>Method</th><th>Reference</th><th style="text-align: right;">Amount (USD)</th></tr></thead>
      <tbody>${paymentRows || "<tr><td colspan='4'>No payments recorded.</td></tr>"}</tbody>
    </table>
    <h4>Guest agreement</h4>
    <div class="summary-card">${signatureHtml}</div>
    <h4>Itinerary on file</h4>
    <div class="summary-card">${itineraryHtml}</div>
    <h4>Attach before sending</h4>
    <div class="summary-card">
      <p>The cancellation terms the guest accepted, the VAX or wire confirmation, and messages with the guest.</p>
    </div>
  `;

  openPrintWindow(`Dispute_Record_${data.client_name.replace(/\s+/g, "_")}`, body);
}

/**
 * Print / Save-as-PDF Resort Group-Desk Rooming List (ALGV / Marival Armony ready).
 */
export function printResortRoomingList(data: {
  resortName: string;
  sanctuaryName: string;
  dates: string;
  groupCode?: string;
  rows: Array<{
    legalName: string;
    email: string;
    roomTier: string;
    roomNumber?: string;
    companionName?: string;
    checkIn?: string;
    checkOut?: string;
    flightDetails?: string;
    dietaryNotes?: string;
    waiverStatus?: string;
    readinessScore?: number;
  }>;
}): void {
  const rowsHtml = data.rows
    .map(
      (r, idx) => `
      <tr>
        <td>${idx + 1}</td>
        <td><strong>${escHtml(r.legalName)}</strong><br/><span style="color:#5C6B5E;font-size:10px;">${escHtml(r.email)}</span></td>
        <td>${escHtml(r.roomTier)}${r.roomNumber ? ` <span class="badge">${escHtml(r.roomNumber)}</span>` : ""}</td>
        <td>${escHtml(r.companionName || "None on file")}</td>
        <td>${escHtml(r.checkIn || data.dates)}${r.checkOut ? ` – ${escHtml(r.checkOut)}` : ""}</td>
        <td>${escHtml(r.flightDetails || "Not on file")}</td>
        <td>${escHtml(r.dietaryNotes || DIET_UNKNOWN)}</td>
        <td>${escHtml(r.waiverStatus || "Pending")} · ${r.readinessScore ?? 0}%</td>
      </tr>
    `
    )
    .join("");

  const body = `
    <div class="header">
      <div>
        <h1>RESORT GROUP ROOMING LIST</h1>
        <p>${escHtml(data.resortName)} &bull; ${escHtml(data.sanctuaryName)} &bull; ${escHtml(data.dates)}</p>
      </div>
      <div style="text-align:right;font-size:11px;color:#5C6B5E;">
        <strong>Grand Travel &amp; Cruise • KAI Wellness Retreats</strong><br/>
        Group Desk Ref: ${escHtml(data.groupCode || "Not on file")}<br/>
        Total Guests: ${data.rows.length}
      </div>
    </div>
    <table>
      <thead>
        <tr>
          <th>#</th>
          <th>Guest Legal Name</th>
          <th>Suite Category &amp; Room</th>
          <th>Roommate / Occupancy</th>
          <th>Stay Dates</th>
          <th>Arrival Flight</th>
          <th>Dietary / Allergies</th>
          <th>Waiver &amp; Ready</th>
        </tr>
      </thead>
      <tbody>
        ${rowsHtml}
      </tbody>
    </table>
  `;

  openPrintWindow(`Resort_Rooming_List_${data.sanctuaryName.replace(/\s+/g, "_")}`, body);
}


