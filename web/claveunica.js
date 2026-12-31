/** Read your backend's session. */
export async function getSession({ signal } = {}) {
  // A <base> element would send a relative address to another site. In a srcdoc frame,
  // location.origin is "null".
  const response = await fetch(new URL("/auth/session", self.origin), {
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
