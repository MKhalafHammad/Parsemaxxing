import { ApiError } from "@/lib/api";

/** An error's message, with the request id (copy.md "Error pattern") when the API gave one. */
export function ErrorText({ error }: { error: string | Error }) {
  const requestId = error instanceof ApiError ? error.requestId : "";
  const wait = error instanceof ApiError ? error.retryAfter : null;
  return (
    <>
      {typeof error === "string" ? error : error.message}
      {wait !== null && ` Try again in ${wait} s.`}
      {requestId && <span className="block text-xs text-muted">Request id {requestId}</span>}
    </>
  );
}
