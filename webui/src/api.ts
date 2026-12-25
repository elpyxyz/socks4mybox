// Calls to the proxy's API, which is socks4mybox/control.py.

const STATE_TIMEOUT = 10_000; // a lost connection can otherwise take minutes to fail

export const NOT_ANSWERING =
  "The proxy is not answering. Check that its container is running.";

/** The proxy, or Caddy in front of it, refused. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function check(response: Response): Promise<Response> {
  if (response.ok) return response;
  // Caddy answers without JSON when the proxy is down.
  const answer = await response.json().catch(() => ({}));
  throw new ApiError(response.status, answer.error ?? NOT_ANSWERING);
}

export async function get<T>(path: string): Promise<T> {
  const response = await fetch(`/api/${path}`, { signal: AbortSignal.timeout(STATE_TIMEOUT) });
  // This fails if the network breaks in the middle of the answer.
  return (await check(response)).json();
}

/** Without a time limit, as looking up a domain or an address can take long. */
export async function post<T>(path: string, data: object): Promise<T> {
  const response = await fetch(`/api/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return (await check(response)).json();
}

export async function getFile(path: string): Promise<Blob> {
  return (await check(await fetch(`/api/${path}`))).blob();
}

export const isLoggedOut = (error: unknown) =>
  error instanceof ApiError && error.status === 401;

/** What went wrong with a request, for the user. */
export function explain(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.name === "TimeoutError")
    return "No answer came in time. The network may be down, or the machine very busy.";
  return "Could not reach the web UI. Check the network, then try again.";
}
