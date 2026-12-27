function escapeCell(raw: unknown): string {
  const text = String(raw ?? "").replace(/\r?\n/g, " ").trim();
  // A cell that starts like a formula would run when the file is opened in Excel. Negative numbers are safe.
  const safe = /^[=+\-@]/.test(text) && !/^-\d+(\.\d+)?$/.test(text) ? `'${text}` : text;
  return `"${safe.replace(/"/g, '""')}"`;
}

export function downloadCsv(filename: string, headers: string[], rows: unknown[][]) {
  const content = [headers, ...rows].map((row) => row.map(escapeCell).join(",")).join("\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF" + content], { type: "text/csv;charset=utf-8;" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function splitRows(text: string, delimiter: string): string[][] {
  const rows: string[][] = [[""]];
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const row = rows[rows.length - 1];
    const char = text[i];
    if (quoted) {
      if (char !== '"') row[row.length - 1] += char;
      else if (text[i + 1] === '"') row[row.length - 1] += text[++i];
      else quoted = false;
    } else if (char === '"' && !row[row.length - 1].trim()) {
      row[row.length - 1] = "";
      quoted = true;
    } else if (char === delimiter) row.push("");
    else if (char === "\n") rows.push([""]);
    else row[row.length - 1] += char;
  }
  return rows.map((row) => row.map((cell) => cell.trim())).filter((row) => row.some(Boolean));
}

export interface GuestListRow {
  name: string;
  room: string;
}

/**
 * Reads a guest list copied from Excel, a CSV file or an email: one guest per line, the name first and the room second,
 * or any order when the first line names the columns.
 */
export function parseGuestList(text: string): GuestListRow[] {
  const clean = text.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  const rows = splitRows(clean, clean.includes("\t") ? "\t" : clean.includes(";") ? ";" : ",");
  if (rows.length === 0) return [];

  const heading = rows[0].map((cell) => cell.toLowerCase());
  const column = (pattern: RegExp) => heading.findIndex((cell) => pattern.test(cell));
  const first = column(/^(?:first|given)(?: name)?$/);
  const last = column(/^(?:last|family|sur)[ -]?(?:name)?$/);
  const full = column(/^(?:(?:full|guest|passenger|traveler|traveller|client)[ _-]?)?names?$|^(?:guest|passenger|traveler|traveller|client)s?$/);
  const room = column(/^(?:room|suite|villa|accommodation)\b/);
  const hasHeading = full >= 0 || (first >= 0 && last >= 0);

  return (hasHeading ? rows.slice(1) : rows)
    .map((row) => ({
      name: full >= 0 ? row[full] || "" : hasHeading ? [row[first], row[last]].filter(Boolean).join(" ") : row[0],
      room: (hasHeading ? (room >= 0 ? row[room] : "") : row[1]) || "",
    }))
    .filter((row) => row.name);
}
