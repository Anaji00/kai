import { ARCHIVED_RETREATS, OFFERED_RETREATS, RETREATS } from "@/lib/retreats";

const placeOf = (r: (typeof RETREATS)[number]) => `${r.destination.split(",")[0]}, ${r.country}`;

const toOption = (r: (typeof RETREATS)[number]) => ({ slug: r.id === "riviera-2026" ? "riviera-maya" : r.id, name: placeOf(r) });

/** The retreats on offer under the names their bookings are saved with, for the staff menus. */
export const STAFF_RETREATS = OFFERED_RETREATS.map(toOption);

const toPlace = (r: { slug: string; name: string }) => ({ slug: r.slug.replace(/-20\d\d$/, ""), name: r.name });

/** The same places without a year. Suppliers, restaurants and routes belong to a place, not to one retreat. */
export const STAFF_PLACES = STAFF_RETREATS.map(toPlace);

// Older records can belong to a retreat that is past or paused. They keep its name.
const ALL_RETREATS = [...RETREATS, ...ARCHIVED_RETREATS].map(toOption);

/** "cozumel-2027" or "cozumel" as staff read it. A retreat the website does not list shows its own name. */
export function retreatName(slug?: string | null): string {
  if (!slug) return "General";
  const known = ALL_RETREATS.find((r) => r.slug === slug) ?? ALL_RETREATS.map(toPlace).find((r) => r.slug === slug);
  return known ? known.name : slug.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
