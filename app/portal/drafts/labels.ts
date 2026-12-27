const LABELS: Record<string, string> = {
  post_retreat_integration: "After the retreat",
  guest_email_confirmation: "Welcome or confirmation email",
  packing_dossier: "Packing list",
  flight_delay_chauffeur_update: "Flight and airport pickup",
  priority_circle_welcome: "Priority Circle invitation",
  pre_departure_chaser: "Reminder before the retreat",
  inquiry_follow_up: "Follow-up on an inquiry",
  birthday_letter: "Birthday note",
  waitlist_promotion_invite: "Waitlist: a place is held for 48 hours",
  roommate_pair_confirmation: "Roommate introduction",
  bulk_cohort_update: "Note to the group",
  whatsapp_reply: "WhatsApp message",
  bodywork_session_confirmation: "1:1 session booked",
  bodywork_slot_collision_notice: "1:1 session: another time",
};

/** What kind of message a draft is, in plain words. */
export const draftTypeLabel = (type: string): string => {
  const words = type.replace(/_/g, " ");
  return LABELS[type] || words.charAt(0).toUpperCase() + words.slice(1);
};
