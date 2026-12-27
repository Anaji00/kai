import { redirect } from "next/navigation";

/** The connected services moved to Settings. Old bookmarks still lead there. */
export default function WebhooksPage() {
  redirect("/portal/staff#connections");
}
