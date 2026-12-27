import { RETREATS } from "@/lib/retreats";

const placeOf = (r: (typeof RETREATS)[number]) => `${r.destination.split(",")[0]}, ${r.country}`;

/** The website's retreats under the names their bookings are saved with, for the staff menus. */
export const STAFF_RETREATS = RETREATS.map((r) => ({ slug: r.id === "riviera-2026" ? "riviera-maya" : r.id, name: placeOf(r) }));

/** The same places without a year. Suppliers, restaurants and routes belong to a place, not to one retreat. */
export const STAFF_PLACES = STAFF_RETREATS.map((r) => ({ slug: r.slug.replace(/-20\d\d$/, ""), name: r.name }));

/** "cozumel-2027" or "cozumel" as staff read it. A retreat the website does not list shows its own name. */
export function retreatName(slug?: string | null): string {
  if (!slug) return "General";
  const known = STAFF_RETREATS.find((r) => r.slug === slug) ?? STAFF_PLACES.find((r) => r.slug === slug);
  return known ? known.name : slug.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
