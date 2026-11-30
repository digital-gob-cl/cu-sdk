/** Read the host's session; authentication and secrets stay on the server. */
export async function getSession({ signal } = {}) {
  const response = await fetch("/auth/session", {
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers: { Accept: "application/json" },
    signal,
  });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error("Session unavailable");
  return response.json();
}
