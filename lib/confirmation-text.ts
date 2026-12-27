/**
 * Reads booking details out of a pasted VAX page, supplier voucher, airline email or guest message.
 * The assistant reads the same texts in backend/sidecar/services/copilot_records.py: keep the two in step.
 */
export interface ParsedConfirmation {
  guestName: string;
  companionName: string;
  email: string;
  phone: string;
  diet: string;
  /** The 8-digit VAX number. */
  reservationNumber: string;
  /** An airline or hotel booking code. */
  confirmationCode: string;
  propertyName: string;
  dates: string;
  roomTier: string;
  airline: string;
  flightNumber: string;
  originAirport: string;
  arrivalAirport: string;
  arrivalTime: string;
  cabin: string;
  checkInTime: string;
  total: number;
  paid: number;
}

export interface ConfirmedBlock {
  day: number;
  time: string;
  title: string;
  description: string;
  activity_type: string;
}

const AIRLINES: Record<string, string> = {
  AA: "American Airlines",
  AC: "Air Canada",
  AF: "Air France",
  AM: "Aeromexico",
  AS: "Alaska Airlines",
  B6: "JetBlue",
  BA: "British Airways",
  DL: "Delta Air Lines",
  EK: "Emirates",
  F9: "Frontier Airlines",
  IB: "Iberia",
  KL: "KLM",
  LH: "Lufthansa",
  LX: "Swiss",
  NK: "Spirit Airlines",
  QR: "Qatar Airways",
  SQ: "Singapore Airlines",
  UA: "United Airlines",
  VS: "Virgin Atlantic",
  WN: "Southwest Airlines",
  WS: "WestJet",
  Y4: "Volaris",
};
// Two letters and digits also match "to 2027", so only real airline codes count, and "9:45 AM 24 MAR" is a time.
const FLIGHT_NUMBER = new RegExp(`\\b((?:(?<!\\d\\s?)AM)|${Object.keys(AIRLINES).filter((code) => code !== "AM").join("|")})[-\\s#]{0,2}(\\d{2,4})\\b`, "g");
const AIRPORT =
  /\b(IAH|HOU|AUS|ATL|BOS|CLT|DEN|DFW|DTW|EWR|FLL|IAD|JFK|LAS|LAX|LGA|LHR|MCO|MIA|MSP|ORD|PHL|PHX|SAN|SEA|SFO|SLC|TPA|YVR|YYZ|CUN|CZM|DPS|FCO|LIR|MEX|NAP|PVR|SJD|SJO)\b/g;

/** "Oct 10, 2027" and "Oct 15, 2027" become "Oct 10–Oct 15, 2027". */
function stayDates(checkIn: string, checkOut: string): string {
  const [from, to] = [checkIn.trim(), checkOut.trim()];
  if (/^\d{4}-/.test(from)) return `${from} to ${to}`;
  const year = from.match(/,?\s*(\d{4})$/);
  return `${year && to.endsWith(year[1]) ? from.slice(0, year.index) : from}–${to}`;
}

function normalizeExtractedPersonName(raw: string): string {
  const trimmed = raw.trim().replace(/\s+/g, " ");
  // Handle GDS / airline slash format: "VANCE/CAMILA MRS" -> "Camila Vance"
  const slashMatch = trimmed.match(/^([A-Za-z'-]+)\/([A-Za-z'-]+)(?:\s+(?:MR|MRS|MS|DR|MISS))?$/i);
  if (slashMatch) {
    const first = slashMatch[2];
    const last = slashMatch[1];
    return `${first} ${last}`
      .toLowerCase()
      .replace(/(?:^|[\s'-])([a-z])/g, (m) => m.toUpperCase());
  }
  const clean = trimmed.replace(/\b(?:mr|mrs|ms|miss|dr)\.?\s+/gi, "");
  return clean
    .toLowerCase()
    .replace(/(?:^|[\s'-])([a-z])/g, (m) => m.toUpperCase());
}

const NAME_STOPWORDS = new Set([
  "the",
  "folio",
  "split",
  "with",
  "and",
  "for",
  "from",
  "booking",
  "reservation",
  "guest",
  "client",
  "traveler",
  "passenger",
  "roommate",
  "companion",
  "united",
  "delta",
  "american",
  "jetblue",
  "penthouse",
  "cliffside",
  "oceanfront",
  "villa",
  "suite",
  "nosara",
  "vallarta",
  "riviera",
  "amalfi",
  "bali",
]);

function isValidPersonNameCandidate(candidate: string): boolean {
  const tokens = candidate.trim().split(/\s+/);
  if (tokens.length === 0 || tokens.length > 4) return false;
  if (tokens.every((t) => NAME_STOPWORDS.has(t.toLowerCase()))) return false;
  if (NAME_STOPWORDS.has(tokens[0].toLowerCase())) return false;
  if (tokens.some((t) => /^(?:to|at|on|by)$/i.test(t))) return false; // "From: JFK to CUN"
  return tokens.some((t) => /^[A-Za-zÀ-ÖØ-öø-ÿ'-]{2,}$/.test(t));
}

/**
 * A detail the text does not state comes back empty (or 0), so staff fill it in: a plausible stand-in would be
 * saved to a real guest's booking.
 */
export function readConfirmation(rawText: string): ParsedConfirmation {
  const cleaned = (rawText || "").trim();
  const lower = cleaned.toLowerCase();

  // Extract email
  const emailMatch = cleaned.match(/([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})/);
  const extractedEmail = emailMatch ? emailMatch[1].toLowerCase() : "";

  // Extract phone (require separators or '+' so bare 10-digit confirmation numbers don't collide)
  const phoneMatch =
    cleaned.match(/(\+\d{1,3}[\s.-]?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4})/) ||
    cleaned.match(/(?<![\d-])((?:1[-. ])?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4})\b/);
  const extractedPhone = phoneMatch ? phoneMatch[1].trim() : "";

  // Extract guest name (handles GDS slash "VANCE/CAMILA", lowercase, apostrophes, hyphens, accents)
  const gdsSlashMatch = cleaned.match(
    /(?:Passenger|Traveler|Guest|Name)[:\s]+([A-Za-z'-]+\/[A-Za-z'-]+(?:\s+(?:MR|MRS|MS|DR))?)/i
  );
  const namePatterns = [
    // "Resort Name:" names a place or a supplier, not the guest.
    /(?<!\b(?:resort|hotel|property|villa|room|suite|package|retreat|tour|supplier|vendor|agent|agency|advisor|airline|company)[ \t]+)(?:Passengers?|Travell?er|Guest|Client|From|Name)[:\s]+([A-Za-zÀ-ÖØ-öø-ÿ'-]+(?:[ \t]+[A-Za-zÀ-ÖØ-öø-ÿ'-]+){1,2})/i,
    /(?:Hi|Hey|Hello)\s+(?:Kareena|Armaan|KAI|team)[,!\s]+(?:this\s+is|it's|its|I'm|im|i\s+am)\s+([A-Za-zÀ-ÖØ-öø-ÿ'-]+(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ'-]+){0,2})/i,
    /\b(?:this\s+is|i'm|i\s+am)\s+([A-Za-zÀ-ÖØ-öø-ÿ'-]+\s+[A-Za-zÀ-ÖØ-öø-ÿ'-]+)/i,
    /\b(?:for|booking)\s+([A-Z][a-zÀ-ÖØ-öø-ÿ'-]+\s+[A-Z][a-zA-ZÀ-ÖØ-öø-ÿ'-]+)/,
  ];
  let guestName = "";
  if (gdsSlashMatch && gdsSlashMatch[1]) {
    guestName = normalizeExtractedPersonName(gdsSlashMatch[1]);
  } else {
    for (const pat of namePatterns) {
      const m = cleaned.match(pat);
      if (m && m[1]) {
        const cleanedCandidate = m[1]
          .split(/\s+/)
          .filter((tok) => !NAME_STOPWORDS.has(tok.toLowerCase()))
          .slice(0, 3)
          .join(" ");
        if (isValidPersonNameCandidate(cleanedCandidate)) {
          guestName = normalizeExtractedPersonName(cleanedCandidate);
          break;
        }
      }
    }
  }

  // Companion name
  const compMatch = cleaned.match(
    /(?:with\s+my\s+(?:husband|wife|partner|sister|brother|friend|roommate|mom|mother|fiance|fiancée)|companion[:\s]+|roommate[:\s]+|and\s+traveler\s+2[:\s]+)\s*([A-Za-zÀ-ÖØ-öø-ÿ'-]+(?:[ \t]+[A-Za-zÀ-ÖØ-öø-ÿ'-]+)?)/i
  );
  let companionName = "";
  if (compMatch && compMatch[1]) {
    const compTokens = compMatch[1]
      .split(/\s+/)
      .filter((tok) => !NAME_STOPWORDS.has(tok.toLowerCase()))
      .slice(0, 2)
      .join(" ");
    if (isValidPersonNameCandidate(compTokens)) {
      companionName = normalizeExtractedPersonName(compTokens);
    }
  }

  // Only a room written after its label: "double" or "garden" alone does not say which room was booked.
  const labeledRoom = cleaned.match(
    /^\s*(?:room(?:\s+(?:type|category))?|suite(?:\s+type)?|accommodations?)\s*:\s*([^\n|;]{3,80})/im
  );
  const roomTier = labeledRoom ? labeledRoom[1].trim() : "";
  const labeledProperty = cleaned.match(/^\s*(?:resort|hotel|property|villa)(?:\s*\/\s*(?:resort|hotel))?(?:\s+name)?\s*:\s*([^\n|;]{3,80})/im);
  const propertyName = labeledProperty ? labeledProperty[1].trim() : "";

  // Case sensitive: "9:45 am 24 March" is a time, and "den" is a word.
  const flightNumber = Array.from(
    new Set(Array.from(cleaned.matchAll(FLIGHT_NUMBER)).map((m) => `${m[1]}-${m[2]}`))
  ).join(" / ");
  const airline = AIRLINES[flightNumber.slice(0, 2)] || "";
  const airports = Array.from(new Set(Array.from(cleaned.matchAll(AIRPORT)).map((m) => m[1])));
  const arrivalTime = cleaned.match(/\b(?:arrival|arrives?|arriving|eta|landing|lands)\b[^\n]*?\b(\d{1,2}:\d{2}(?:\s*[ap]m)?)/i)?.[1] || "";
  const cabin = cleaned.match(/\b(lie-flat|first class|delta one|polaris|business class|premium (?:economy|select))\b/i)?.[1] || "";
  const confirmationCode =
    cleaned.match(/\b(?:record locator|booking ref(?:erence)?|confirmation(?: (?:code|number|no\.?|#))?|pnr)\s*[:#]\s*#?([A-Z0-9]{5,10})\b/i)?.[1].toUpperCase() || "";

  // Dietary
  const diets: string[] = [];
  if (/gluten[-\s]?free|celiac|\bgf\b/i.test(lower)) diets.push("Gluten-Free");
  if (/dairy[-\s]?free|no dairy|lactose/i.test(lower)) diets.push("Dairy-Free");
  if (/vegan|plant[-\s]?based|plant[-\s]?forward/i.test(lower)) diets.push("Plant-Forward / Vegan");
  if (/pescatarian/i.test(lower)) diets.push("Pescatarian");
  if (/vegetarian/i.test(lower)) diets.push("Vegetarian");
  if (/nut[-\s]?free|tree[-\s]?nut|peanut|no nuts/i.test(lower)) diets.push("Nut Allergy (Strict)");
  if (/shellfish|no shrimp/i.test(lower)) diets.push("No Shellfish");
  if (/halal/i.test(lower)) diets.push("Halal");
  if (/kosher/i.test(lower)) diets.push("Kosher");

  // Money amounts: extract explicitly labeled Total, Deposit, and Balance Due first
  // so VAX confirmations listing all three never confuse Balance Due for Deposit Paid.
  const extractLabeledUsd = (pat: RegExp): number | null => {
    const m = cleaned.match(pat);
    if (!m || !m[1]) return null;
    const v = parseFloat(m[1].replace(/,/g, ""));
    return Number.isFinite(v) && v >= 0 ? v : null;
  };
  const labeledTotal =
    extractLabeledUsd(/(?:package\s+total|total\s+(?:package|investment|price|cost|amount)(?!\s+(?:paid|due|received|owed))|grand\s+total)[\s:$USD]*\$?\s*([0-9,]+(?:\.[0-9]{1,2})?)/i) ??
    extractLabeledUsd(/^\s*total\s*:?\s*(?:usd\s*)?\$?\s*([0-9,]+(?:\.[0-9]{1,2})?)/im) ??
    extractLabeledUsd(/\$\s*([0-9,]+(?:\.[0-9]{1,2})?)\s*(?:usd\s+)?(?:total|package)/i);
  const labeledDeposit =
    extractLabeledUsd(/(?:deposit\s+(?:paid|received)|amount\s+(?:paid|received)|total\s+paid|paid\s+to\s+date)[\s:$USD]*\$?\s*([0-9,]+(?:\.[0-9]{1,2})?)/i) ??
    extractLabeledUsd(/\$\s*([0-9,]+(?:\.[0-9]{1,2})?)\s*(?:usd\s+)?(?:deposit\s+|dep\s+)?(?:paid|received)\b/i);
  const labeledBalance =
    extractLabeledUsd(/(?:balance\s+due|remaining\s+balance|final\s+balance)[\s:$USD]*\$?\s*([0-9,]+(?:\.[0-9]{1,2})?)/i);

  const parsedAmounts: number[] = [];
  for (const m of cleaned.matchAll(/\$\s*([0-9,]+(?:\.[0-9]{1,2})?)\s*(k)?\b/gi)) {
    const base = parseFloat(m[1].replace(/,/g, ""));
    const val = m[2] ? Math.round(base * 1000 * 100) / 100 : base;
    if (val >= 250) parsedAmounts.push(val);
  }
  for (const m of cleaned.matchAll(/\b([0-9]+(?:\.[0-9]{1,2})?)\s*k\s*(?:usd|total|deposit|paid)\b/gi)) {
    const val = Math.round(parseFloat(m[1]) * 1000 * 100) / 100;
    if (val >= 250 && !parsedAmounts.includes(val)) parsedAmounts.push(val);
  }
  for (const m of cleaned.matchAll(/\b(?:usd\s*([0-9,]{3,8}(?:\.[0-9]{1,2})?)|([0-9,]{4,8}(?:\.[0-9]{1,2})?)\s*usd)\b/gi)) {
    const rawNum = m[1] || m[2];
    const val = parseFloat(rawNum.replace(/,/g, ""));
    if (val >= 250 && val !== 2026 && val !== 2027 && !parsedAmounts.includes(val)) {
      parsedAmounts.push(val);
    }
  }

  // Only amounts the text states. A deposit that is due, or an unlabeled second amount, is not money received.
  let totalInvestment = 0;
  if (labeledTotal !== null && labeledTotal >= 250) {
    totalInvestment = labeledTotal;
  } else if (labeledDeposit === null && labeledBalance === null && !/\bdeposit\b|\brate\b|\bnightly\b|\bper (?:night|person)\b/i.test(lower) && parsedAmounts.length === 1) {
    totalInvestment = parsedAmounts[0];
  }
  let depositPaid = 0;
  if (labeledDeposit !== null) {
    depositPaid = labeledDeposit;
  } else if (labeledBalance !== null && labeledBalance <= totalInvestment) {
    depositPaid = Math.round((totalInvestment - labeledBalance) * 100) / 100;
  }
  // "Not paid in full" and "must be paid in full by May" both use the words without the money.
  const saysPaidInFull = [...lower.replace(/\u2019/g, "'").matchAll(/paid in full|100%\s*paid|zero balance/g)].some(
    (m) => !/(?:\b(?:not|never|be|until|till|unless|once|when|if|after|must|yet)|n't)\b[^.\n;]{0,25}$/.test(m.input.slice(0, m.index))
  );
  if (totalInvestment > 0 && saysPaidInFull) {
    depositPaid = totalInvestment;
  }

  const explicitVaxMatch = cleaned.match(
    /\b(?:vax|reservation|confirmation|booking)(?:[ \t]+(?:reservation|confirmation|number|no\.?|id))*[\s\-#:]*(\d{8})\b/i
  );
  const stay = cleaned.match(/check[- ]?in(?: date)?\s*:\s*([^\n(|;]+)[\s\S]*?check[- ]?out(?: date)?\s*:\s*([^\n(|;]+)/i);
  const datesMatch =
    cleaned.match(/(\d{4}-\d{2}-\d{2}\s*(?:to|–|—|-)\s*\d{4}-\d{2}-\d{2})/i) ||
    cleaned.match(/^\s*(?:travel\s+)?dates?\s*:\s*([^\n|;]*\d{4})/im);
  const dates = stay ? stayDates(stay[1], stay[2]) : datesMatch?.[1].trim() || "";

  return {
    guestName,
    companionName,
    email: extractedEmail,
    phone: extractedPhone,
    diet: diets.join(", "),
    reservationNumber: explicitVaxMatch?.[1] || "",
    confirmationCode,
    propertyName,
    dates,
    roomTier,
    airline,
    flightNumber,
    originAirport: airports.length > 1 ? airports[0] : "",
    arrivalAirport: airports.length > 1 ? airports[1] : airports[0] || "",
    arrivalTime,
    cabin,
    checkInTime: cleaned.match(/check[- ]?in[^\n]*?\b(\d{1,2}:\d{2}(?:\s*[ap]m)?)/i)?.[1] || "",
    total: totalInvestment,
    paid: depositPaid,
  };
}

/** What the text confirms, as itinerary entries. Nothing is added that the text does not say. */
export function itineraryFrom(found: ParsedConfirmation): ConfirmedBlock[] {
  const blocks: ConfirmedBlock[] = [];
  if (found.flightNumber) {
    const route = found.originAirport ? ` from ${found.originAirport} to ${found.arrivalAirport}` : "";
    blocks.push({
      day: 1,
      time: found.arrivalTime,
      title: `Flight ${found.flightNumber}`,
      description: [
        `${found.airline || "Flight"} ${found.flightNumber}${route}.`,
        found.cabin && `Cabin: ${found.cabin}.`,
        found.confirmationCode && `Confirmation: ${found.confirmationCode}.`,
      ]
        .filter(Boolean)
        .join(" "),
      activity_type: "aviation_arrival",
    });
  }
  if (found.propertyName) {
    blocks.push({
      day: 1,
      time: found.checkInTime,
      title: `Check-in at ${found.propertyName}`,
      description: [
        found.roomTier && `Room: ${found.roomTier}.`,
        !found.flightNumber && found.confirmationCode && `Confirmation: ${found.confirmationCode}.`,
      ]
        .filter(Boolean)
        .join(" "),
      activity_type: "lodging_sanctuary",
    });
  }
  return blocks;
}
