"use client";

import { placesLeftLabel, useLivePlaces } from "@/lib/live-places";
import type { Retreat } from "@/lib/types";

type Props = { retreat: Pick<Retreat, "id" | "spotsTotal"> };

export function GuestsMax({ retreat }: Props) {
  return <>{useLivePlaces(retreat).total}</>;
}

export function PlacesLeft({ retreat }: Props) {
  const { total, left } = useLivePlaces(retreat);
  return <>{left ? `${left} of ${total} spots left` : placesLeftLabel(left)}</>;
}

export function ReserveLabel({ retreat }: Props) {
  return <>{useLivePlaces(retreat).isFull ? "Join the Waitlist" : "Reserve Your Place"}</>;
}
