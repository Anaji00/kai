import { apiOrigin } from "@/lib/backend-origin";
import { authFetch } from "@/lib/auth-fetch";

export type GuestDocumentType = "passport" | "travel_insurance" | "medical_clearance";

export interface UploadedGuestDocument {
  id: string;
  doc_type: GuestDocumentType;
  original_filename: string;
  stored_filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_at: string;
  verification_status: string;
  verified_by?: string;
  verified_at?: string;
  verification_notes?: string;
}

export interface GuestDocumentUploadResponse {
  success: boolean;
  document: UploadedGuestDocument;
  total_documents: number;
  message: string;
}

export function guestDocumentDownloadUrl(clientId: string, docId: string): string {
  // Relative on the server too, so the link does not change when the page loads in the browser.
  return `/api/v1/sidecar/crm/clients/${encodeURIComponent(clientId)}/documents/${encodeURIComponent(docId)}`;
}

export async function verifyGuestDocument(
  clientId: string,
  docId: string,
  verificationStatus: "VERIFIED" | "ACTION_REQUIRED" | "PENDING_REVIEW" = "VERIFIED",
  notes?: string
): Promise<{ success: boolean; document: UploadedGuestDocument; uploaded_documents: UploadedGuestDocument[] }> {
  const res = await authFetch(
    `${apiOrigin()}/api/v1/sidecar/crm/clients/${encodeURIComponent(clientId)}/documents/${encodeURIComponent(docId)}/verify`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ verification_status: verificationStatus, notes }),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Failed to verify document.");
  }
  return res.json();
}

/**
 * Uploads a guest's passport photo page, travel insurance PDF, or medical clearance
 * from /my-retreat directly to the authenticated guest portal endpoint.
 */
export async function uploadGuestSelfServiceDocument(
  file: File,
  docType: GuestDocumentType,
  magicToken?: string | null
): Promise<GuestDocumentUploadResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("doc_type", docType);
  if (magicToken) {
    formData.append("token", magicToken);
  }

  const res = await authFetch(`${apiOrigin()}/api/v1/sidecar/guest-portal/upload-document`, {
    method: "POST",
    body: formData,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Failed to upload document.");
  }
  return res.json();
}
