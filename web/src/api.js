// Kleine Fetch-Hülle: Fehler als {status, detail} sichtbar machen,
// damit z. B. der 409-Blockiert-Hinweis des URL-Imports ankommt.
export async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (_) {
    data = null;
  }
  if (!res.ok) {
    const detail = data?.detail;
    const fehler = new Error(
      typeof detail === "string" ? detail : detail?.hinweis || `HTTP ${res.status}`
    );
    fehler.status = res.status;
    fehler.detail = detail;
    throw fehler;
  }
  return data;
}

export const post = (path, body) =>
  api(path, { method: "POST", body: JSON.stringify(body || {}) });

export const fmtEuro = (v) =>
  v == null || v === "" ? "–" : `${Number(v).toLocaleString("de-DE", { maximumFractionDigits: 0 })} €`;

export const fmtPct = (v) => (v == null ? "–" : `${Number(v).toFixed(1).replace(".", ",")} %`);
