"use client";

import { useEffect, useState } from "react";
import type { ApiRetreatAvailability } from "@/lib/api";
import type { Retreat } from "@/lib/types";

const REFRESH_AFTER_MS = 60_000;

let latest: { at: number; places: Promise<ApiRetreatAvailability[]> } | null = null;

// One request serves every card on the page.
function loadPlaces(): Promise<ApiRetreatAvailability[]> {
  if (!latest || Date.now() - latest.at > REFRESH_AFTER_MS) {
    const places = fetch("/api/v1/retreats/availability").then((res) => {
      if (!res.ok) throw new Error(`Places left could not be loaded (${res.status})`);
      return res.json();
    });
    places.catch(() => {
      latest = null;
    });
    latest = { at: Date.now(), places };
  }
  return latest.places;
}

/**
 * The size of a retreat and its places left, as the CRM counts them. `left` is null until the count
 * arrives or when it cannot be loaded, so pages never show a number that nobody checked.
 */
export function useLivePlaces(retreat: Pick<Retreat, "id" | "spotsTotal"> | undefined) {
  const [all, setAll] = useState<ApiRetreatAvailability[]>([]);

  useEffect(() => {
    let mounted = true;
    loadPlaces()
      .then((places) => mounted && setAll(places))
      .catch(() => {});
    return () => {
      mounted = false;
    };
  }, []);

  const live = all.find((r) => r.id === retreat?.id);
  const left = live ? live.spotsRemaining : null;
  return { total: live?.spotsTotal ?? retreat?.spotsTotal ?? 0, left, isFull: left === 0 };
}

export function placesLeftLabel(left: number | null): string {
  if (left === null) return "Open for booking";
  if (left === 0) return "Waitlist only";
  return `${left} ${left === 1 ? "spot" : "spots"} left`;
}
