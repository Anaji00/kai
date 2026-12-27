import { downloadCsv } from "@/lib/csv";
import { DIET_UNKNOWN, careNotes, officeToday } from "@/lib/crm-display";
import { printCohortManifest, printGuestClinicalDossier, printResortRoomingList } from "@/lib/print-export";
import type { CRMCohortItem } from "@/lib/sidecar-api";
import { type AttendeeRow, hasDietAlert } from "./rows";

export function exportGuestsCsv(rows: AttendeeRow[], label: string) {
  downloadCsv(
    `KAI_${label}_${officeToday()}.csv`,
    [
      "Guest Name",
      "Email",
      "Retreat",
      "Room",
      "Booking Status",
      "Total Price ($)",
      "Amount Paid ($)",
      "Balance Due ($)",
      "Flight Details",
      "Dietary Needs",
      "Health Notes",
    ],
    rows.map((r) => [
      r.name,
      r.email,
      r.sanctuaryName,
      r.roomTier,
      r.bookingStatus,
      r.totalPrice,
      r.amountPaid,
      r.balanceDue,
      r.flightDetails || "Not on file",
      r.dietaryNotes || DIET_UNKNOWN,
      r.healthNotes,
    ])
  );
}

export function printRoomingList(rows: AttendeeRow[], retreat?: CRMCohortItem) {
  printResortRoomingList({
    resortName: retreat?.resort_name || "All retreats",
    sanctuaryName: retreat?.title || "KAI Wellness Retreats",
    dates: retreat?.dates || "All dates",
    groupCode: "KAI-GTC-BLOCK",
    rows: rows.map((r) => ({
      legalName: r.name,
      email: r.email,
      roomTier: r.roomTier,
      roomNumber: r.roomNumber,
      companionName: r.companionName,
      checkIn: r.checkInDate,
      flightDetails: r.flightDetails || "Not on file",
      dietaryNotes: careNotes(r.dietaryNotes, r.allergyNotes) || DIET_UNKNOWN,
      waiverStatus: r.waiverStatus,
      readinessScore: r.readinessScore,
    })),
  });
}

export function printKitchenSheet(rows: AttendeeRow[], retreat?: CRMCohortItem) {
  printCohortManifest({
    title: "Kitchen: diets and allergies",
    dates: retreat?.dates || "All dates",
    location: retreat?.title || "All retreats",
    capacity: rows.length,
    guests: rows.map((r) => ({
      guest_name: r.name,
      room_tier: r.roomTier,
      dietary_notes: careNotes(r.dietaryNotes, r.allergyNotes) || DIET_UNKNOWN,
      clinical_flags: [
        ...(r.clinicalFlags || []).filter((flag) => !flag.startsWith("MEDICAL_")),
        ...(hasDietAlert(r) ? ["SPECIAL_DIET"] : []),
      ],
      flight: r.flightDetails || "Not on file",
      arrival: r.checkInDate,
    })),
    kitchen_protocols: [
      "Separate prep surfaces for gluten-free and severe nut allergies.",
      "Confirm all guest dietary notes prior to welcome dinner.",
    ],
  });
}

export function printDriverSheet(rows: AttendeeRow[], retreat?: CRMCohortItem) {
  printCohortManifest({
    title: "Airport transfers and arrivals",
    dates: retreat?.dates || "All dates",
    location: retreat?.title || "All retreats",
    capacity: rows.length,
    guests: rows.map((r) => ({
      guest_name: r.name,
      room_tier: r.roomTier,
      dietary_notes: r.dietaryNotes || DIET_UNKNOWN,
      flight: r.flightDetails || "Not on file: ask guest",
      arrival: r.checkInDate,
    })),
    kitchen_protocols: ["Private airport pickup with direct resort transfer."],
  });
}

export function printGuestDossier(row: AttendeeRow) {
  const cleared = row.medicalClearance === "Cleared";
  printGuestClinicalDossier({
    client_name: row.name,
    sanctuary: row.sanctuaryName,
    room_tier: row.roomTier,
    overall_severity: cleared ? "CLEARED" : `HOLD: ${row.medicalClearance}`,
    blocked_modalities: cleared ? [] : ["All bodywork and movement sessions, until cleared"],
    clinical_findings: [
      {
        category: "Medical clearance",
        rule: row.medicalClearance,
        safe_alternative: cleared ? "None needed" : "No bodywork or movement sessions until a nurse clears this guest",
      },
      {
        category: "Dietary",
        rule: row.dietaryNotes || DIET_UNKNOWN,
        safe_alternative: "Confirm with the guest and the chef before arrival",
      },
      ...(row.healthNotes
        ? [{ category: "Health notes", rule: row.healthNotes, safe_alternative: "Share with the host nurse" }]
        : []),
      {
        category: "Arrival flight",
        rule: row.flightDetails || "Not on file",
        safe_alternative: row.checkInDate,
      },
    ],
    dietary_notes: row.dietaryNotes || DIET_UNKNOWN,
    deterministic_hash: `GUEST-${row.id.slice(0, 8)}`,
  });
}
