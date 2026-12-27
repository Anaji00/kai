/** What a FastAPI error body can hold: a sentence, a list of invalid fields, or an object with a message. */
type InvalidField = { loc?: Array<string | number>; msg?: string };

const REQUEST_PARTS = new Set(["body", "query", "path", "header"]);
const MAX_FIELDS_SHOWN = 3;

function fieldLabel(loc: InvalidField["loc"]): string {
  const names = (loc || []).filter((part): part is string => typeof part === "string" && !REQUEST_PARTS.has(part));
  const words = (names.at(-1) || "").replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function describeField(field: InvalidField): string {
  const problem = (field.msg || "is not valid").replace(/^(Value|Assertion) error, /i, "");
  const label = fieldLabel(field.loc);
  return label ? `${label}: ${problem}` : problem;
}

/** Turns an API error body into a sentence staff can act on. Never "[object Object]". */
export function extractApiError(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null | undefined)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (Array.isArray(detail) && detail.length > 0) {
    const problems = [
      ...new Set(detail.map((item) => (typeof item === "string" ? item : describeField((item || {}) as InvalidField)))),
    ];
    const more = problems.length - MAX_FIELDS_SHOWN;
    return problems.slice(0, MAX_FIELDS_SHOWN).join(". ") + (more > 0 ? `. And ${more} more` : "");
  }
  const message = (detail as { message?: unknown } | null | undefined)?.message;
  return typeof message === "string" && message.trim() ? message.trim() : fallback;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** What the server sent along with the message, such as the fields that changed. */
    readonly data?: Record<string, unknown>
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Reads a failed response into an error whose message can be shown as it is. */
export async function apiFailure(res: Response, fallback: string): Promise<ApiError> {
  const body = await res.json().catch(() => null);
  const detail = body?.detail;
  const data = detail && typeof detail === "object" && !Array.isArray(detail) ? detail : undefined;
  return new ApiError(extractApiError(body, fallback), res.status, data);
}

export const failureText = (err: unknown, fallback: string) =>
  err instanceof Error && err.message ? err.message : fallback;
