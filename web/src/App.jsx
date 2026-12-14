import { useCallback, useEffect, useState } from "react";
import { api, fmtEuro, fmtPct, post } from "./api.js";

const TABS = [
  ["objekte", "Objekte"],
  ["agenten", "Suchagenten"],
  ["adapter", "Adapter & Daten"],
  ["alarme", "Alarme"],
  ["einstellungen", "Einstellungen"],
];

function PreisChart({ snapshots }) {
  const punkte = (snapshots || []).filter((s) => s.preis != null);
  if (punkte.length < 1) return <p className="muted">Noch keine Preis-Historie.</p>;
  const min = Math.min(...punkte.map((p) => p.preis)) * 0.98;
  const max = Math.max(...punkte.map((p) => p.preis)) * 1.02;
  const span = Math.max(max - min, 1);
  const W = 560, H = 150, PAD = 8;
  const coords = punkte.map((p, i) => {
    const x = punkte.length === 1 ? W / 2 : PAD + (i * (W - 2 * PAD)) / (punkte.length - 1);
    const y = H - PAD - ((p.preis - min) / span) * (H - 2 * PAD);
    return [x, y, p];
  });
  const line = coords.map(([x, y]) => `${x},${y}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Preisverlauf">
      {coords.length > 1 && <polyline points={line} fill="none" stroke="#4da3ff" strokeWidth="2" />}
      {coords.map(([x, y, p], i) => (
        <g key={i}>
          <circle cx={x} cy={y} r="3.5" fill="#ffb84d" />
          <text x={x} y={Math.max(y - 8, 12)} textAnchor="middle" className="chart-text">
            {fmtEuro(p.preis)}
          </text>
        </g>
      ))}
    </svg>
  );
}

function RenditeBlock({ obj, onPreview, preview }) {
  const r = preview || obj.rendite;
  if (!r) return <p className="muted">Keine Rendite berechenbar (Miete fehlt – wird aus Archiv-Median geschätzt, sobald Daten da sind).</p>;
  return (
    <div className="rendite">
      <div><span>Brutto-Rendite</span><strong>{fmtPct(r.brutto_rendite_pct)}</strong></div>
      <div><span>Cashflow/Monat</span><strong className={r.cashflow_monat_eur > 0 ? "pos" : "neg"}>{fmtEuro(r.cashflow_monat_eur)}</strong></div>
      <div><span>Gesamtinvest</span><strong>{fmtEuro(r.gesamtinvest_eur)}</strong></div>
      <div><span>Kaltmiete</span><strong>{fmtEuro(r.kaltmiete_monat_eur)}{r.miete_geschaetzt ? " (geschätzt)" : ""}</strong></div>
      <div><span>Neben­kosten</span><strong>{fmtEuro(r.nebenkosten?.gesamt_eur)}</strong></div>
      <div><span>Eigenkapital</span><strong>{fmtEuro(r.eigenkapital_eur)}</strong></div>
    </div>
  );
}

export default function App() {
  const [tab, setTab] = useState("objekte");
  const [health, setHealth] = useState(null);
  const [stats, setStats] = useState(null);
  const [filter, setFilter] = useState({
    q: "", plz: "", typ: "", offer_type: "", min_preis: "", max_preis: "",
    min_zimmer: "", min_rendite: "", cashflow_pos: 0, nur_preissenkung: 0,
    unter_median_pct: "", sort: "neu",
  });
  const [objekte, setObjekte] = useState([]);
  const [gesamt, setGesamt] = useState(0);
  const [detail, setDetail] = useState(null);
  const [meldung, setMeldung] = useState("");
  const [fehler, setFehler] = useState("");

  const ladeBasis = useCallback(async () => {
    try {
      setHealth(await api("/api/health"));
      setStats(await api("/api/stats"));
    } catch (e) { setFehler(e.message); }
  }, []);

  const suche = useCallback(async () => {
    setFehler("");
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(filter)) {
      if (v !== "" && v !== 0 && v != null) p.set(k, v);
    }
    p.set("limit", "50");
    try {
      const d = await api(`/api/objects?${p.toString()}`);
      setObjekte(d.objekte);
      setGesamt(d.gesamt);
    } catch (e) { setFehler(e.message); }
  }, [filter]);

  useEffect(() => { ladeBasis(); }, [ladeBasis]);
  useEffect(() => { suche(); }, [suche]);

  async function oeffneDetail(canonicalId) {
    setFehler("");
    try { setDetail(await api(`/api/objects/${canonicalId}`)); }
    catch (e) { setFehler(e.message); }
  }

  const f = (key) => ({
    value: filter[key],
    onChange: (e) => setFilter({ ...filter, [key]: e.target.value }),
  });

  return (
    <div className="app">
      <header>
        <h1>🏠 ImmoRadar</h1>
        <span className="muted">Immobilien-Metasuche · Homelab · Modus: {health?.mode || "…"}</span>
        <nav>
          {TABS.map(([id, label]) => (
            <button key={id} className={tab === id ? "aktiv" : ""} onClick={() => setTab(id)}>{label}</button>
          ))}
        </nav>
      </header>

      {stats && (
        <div className="stats">
          <span>{stats.inserate_aktiv} aktive Inserate</span>
          <span>{stats.portale.length} Portale</span>
          <span>{stats.suchagenten} Suchagenten</span>
          <span>{stats.alerts_24h} Alarme/24 h</span>
          <span>{stats.preissenkungen} Preissenkungen gesamt</span>
        </div>
      )}
      {meldung && <div className="ok">{meldung}</div>}
      {fehler && <div className="fehler" role="alert">{fehler}</div>}

      {tab === "objekte" && (
        <main>
          <section className="panel filter">
            <input placeholder="Suche (Titel, Ort, Straße)" {...f("q")} />
            <input placeholder="PLZ (z. B. 979…)" {...f("plz")} inputMode="numeric" />
            <select {...f("offer_type")}>
              <option value="">Kauf + Miete</option><option value="kauf">Kauf</option><option value="miete">Miete</option>
            </select>
            <select {...f("typ")}>
              <option value="">Alle Typen</option>
              <option value="ETW">Wohnung</option><option value="EFH">Haus</option>
              <option value="MFH">Mehrfamilienhaus</option><option value="Grundstueck">Grundstück</option>
            </select>
            <input placeholder="Min. Preis €" {...f("min_preis")} inputMode="decimal" />
            <input placeholder="Max. Preis €" {...f("max_preis")} inputMode="decimal" />
            <input placeholder="Min. Zimmer" {...f("min_zimmer")} inputMode="decimal" />
            <input placeholder="Min. Rendite %" {...f("min_rendite")} inputMode="decimal" />
            <input placeholder="% unter Median" {...f("unter_median_pct")} inputMode="decimal" />
            <select {...f("sort")}>
              <option value="neu">Neueste</option>
              <option value="preis_auf">Preis aufsteigend</option>
              <option value="rendite">Rendite</option>
              <option value="cashflow">Cashflow</option>
            </select>
            <label><input type="checkbox" checked={!!filter.cashflow_pos}
              onChange={(e) => setFilter({ ...filter, cashflow_pos: e.target.checked ? 1 : 0 })} /> Cashflow &gt; 0</label>
            <label><input type="checkbox" checked={!!filter.nur_preissenkung}
              onChange={(e) => setFilter({ ...filter, nur_preissenkung: e.target.checked ? 1 : 0 })} /> Nur Preissenkungen</label>
            <button onClick={suche}>Suchen</button>
            <span className="muted">{gesamt} Treffer</span>
          </section>

          <section className="grid">
            {objekte.map((o) => (
              <article key={o.canonical_id} className="karte" onClick={() => oeffneDetail(o.canonical_id)}>
                {o.fotos?.[0] && <img src={o.fotos[0]} alt="" loading="lazy" />}
                <h3>{o.titel || "Objekt ohne Titel"}</h3>
                <p className="muted">{o.plz} {o.ort} · {o.typ} · {o.zimmer ? `${o.zimmer} Zi. · ` : ""}{o.wohnflaeche_m2 ? `${o.wohnflaeche_m2} m²` : ""}</p>
                <p className="preis">{fmtEuro(o.preis)}{o.offer_type === "miete" ? "/Monat" : ""}</p>
                <p>
                  {o.rendite && <span className="chip">{fmtPct(o.rendite.brutto_rendite_pct)} Rendite</span>}
                  {o.bewertung?.pct_unter_median != null && o.bewertung.pct_unter_median >= 0 && (
                    <span className="chip gut">{o.bewertung.pct_unter_median}% unter Median</span>
                  )}
                  {o.hat_preissenkung && <span className="chip warn">Preis gesenkt</span>}
                  {o.gespeichert && <span className="chip">★ gemerkt</span>}
                </p>
                <p className="muted klein">Quellen: {o.quellen_portale.join(", ")} ({o.anzahl_inserate})</p>
              </article>
            ))}
            {objekte.length === 0 && <p className="muted">Keine Objekte – lege einen URL-Import an oder starte einen Poll unter „Adapter &amp; Daten“.</p>}
          </section>

          {detail && (
            <section className="panel detail">
              <button className="schliessen" onClick={() => setDetail(null)}>×</button>
              <h2>{detail.titel}</h2>
              <p className="muted">{detail.plz} {detail.ort} · {detail.strasse || ""} · {detail.typ}</p>
              <div className="zwei">
                <div>
                  <h4>Preisverlauf</h4>
                  <PreisChart snapshots={detail.snapshots} />
                  <p className="muted">Inserate: {detail.inserate?.length} · Vermarktung: {detail.vermarktung_tage ?? "–"} Tage</p>
                  {detail.inserate?.map((i) => (
                    <p key={i.id} className="klein">
                      <a href={i.url || "#"} target="_blank" rel="noreferrer">{i.portal}</a> · {fmtEuro(i.preis)} · {i.status}
                    </p>
                  ))}
                </div>
                <div>
                  <h4>Rendite &amp; Markt</h4>
                  <RenditeBlock obj={detail} preview={null} />
                  <p className="muted klein">
                    Archiv-Median: {fmtEuro(detail.bewertung?.median_eur_m2)}/m²
                    (n={detail.bewertung?.n || 0}, {detail.bewertung?.stufe || "–"})
                    {detail.bewertung?.hinweis ? ` · ${detail.bewertung.hinweis}` : ""}
                  </p>
                  <button onClick={async () => {
                    await post("/api/saved", { canonical_id: detail.canonical_id, note: "" });
                    setMeldung("Auf Merkliste gespeichert."); suche();
                  }}>★ Merken</button>
                </div>
              </div>
              {detail.vergleich?.length > 0 && (
                <>
                  <h4>Vergleichsobjekte</h4>
                  {detail.vergleich.map((v) => (
                    <p key={v.id} className="klein">
                      {v.plz} {v.ort} · {v.typ} · {v.wohnflaeche_m2} m² · <strong>{fmtEuro(v.preis)}</strong>
                      {v.bewertung?.eigen_eur_m2 ? ` (${fmtEuro(v.bewertung.eigen_eur_m2)}/m²)` : ""}
                    </p>
                  ))}
                </>
              )}
            </section>
          )}
        </main>
      )}

      {tab === "agenten" && <AgentenView meldung={setMeldung} fehler={setFehler} ladeBasis={ladeBasis} />}
      {tab === "adapter" && <AdapterView meldung={setMeldung} fehler={setFehler} suche={suche} />}
      {tab === "alarme" && <AlarmeView />}
      {tab === "einstellungen" && <Einstellungen meldung={setMeldung} fehler={setFehler} />}
    </div>
  );
}

function AgentenView({ meldung, fehler, ladeBasis }) {
  const [agenten, setAgenten] = useState([]);
  const [form, setForm] = useState({ name: "", plz: "", typ: "", ort: "", min_preis: "", max_preis: "", min_rendite_pct: "", cashflow_pos: false, offer_type: "kauf" });
  const lade = useCallback(async () => setAgenten(await api("/api/agents")), []);
  useEffect(() => { lade().catch((e) => fehler(e.message)); }, [lade]);

  async function anlegen(ev) {
    ev.preventDefault(); fehler("");
    const filter = {};
    for (const [k, v] of Object.entries(form)) {
      if (k === "name") continue;
      if (v === "" || v === false) continue;
      filter[k] = typeof v === "string" && /^\d+(\.\d+)?$/.test(v) ? Number(v) : v;
    }
    try {
      await post("/api/agents", { name: form.name || "Suchauftrag", filter, sofort_pruefen: false });
      meldung("Suchagent angelegt. Neue passende Objekte kommen per Alarm.");
      setForm({ name: "", plz: "", typ: "", ort: "", min_preis: "", max_preis: "", min_rendite_pct: "", cashflow_pos: false, offer_type: "kauf" });
      lade(); ladeBasis();
    } catch (e) { fehler(e.message); }
  }

  return (
    <main>
      <form className="panel filter" onSubmit={anlegen}>
        <input placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        <input placeholder="PLZ" value={form.plz} onChange={(e) => setForm({ ...form, plz: e.target.value })} />
        <input placeholder="Ort" value={form.ort} onChange={(e) => setForm({ ...form, ort: e.target.value })} />
        <select value={form.offer_type} onChange={(e) => setForm({ ...form, offer_type: e.target.value })}>
          <option value="kauf">Kauf</option><option value="miete">Miete</option>
        </select>
        <select value={form.typ} onChange={(e) => setForm({ ...form, typ: e.target.value })}>
          <option value="">Alle Typen</option><option value="ETW">Wohnung</option>
          <option value="EFH">Haus</option><option value="MFH">Mehrfamilienhaus</option>
        </select>
        <input placeholder="Min. Preis" value={form.min_preis} onChange={(e) => setForm({ ...form, min_preis: e.target.value })} />
        <input placeholder="Max. Preis" value={form.max_preis} onChange={(e) => setForm({ ...form, max_preis: e.target.value })} />
        <input placeholder="Min. Rendite %" value={form.min_rendite_pct} onChange={(e) => setForm({ ...form, min_rendite_pct: e.target.value })} />
        <label><input type="checkbox" checked={form.cashflow_pos} onChange={(e) => setForm({ ...form, cashflow_pos: e.target.checked })} /> Cashflow &gt; 0</label>
        <button>Agent anlegen</button>
      </form>
      <section className="panel">
        {agenten.map((a) => (
          <div key={a.id} className="zeile">
            <strong>{a.name}</strong><span className="muted">{JSON.stringify(a.filter)}</span>
            <span className={a.active ? "chip gut" : "chip"}>{a.active ? "aktiv" : "pausiert"}</span>
            <button onClick={async () => { await post(`/api/agents/${a.id}/toggle`, {}); lade(); }}>An/Aus</button>
            <button onClick={async () => { const r = await post(`/api/agents/${a.id}/check`, {}); meldung(`Prüfung fertig: ${r.gemeldet} neue Treffer gemeldet.`); lade(); }}>Jetzt prüfen</button>
            <button onClick={async () => { await api(`/api/agents/${a.id}`, { method: "DELETE" }); lade(); ladeBasis(); }}>Löschen</button>
          </div>
        ))}
        {agenten.length === 0 && <p className="muted">Noch keine Suchagenten.</p>}
      </section>
    </main>
  );
}

function AdapterView({ meldung, fehler, suche }) {
  const [adapters, setAdapters] = useState([]);
  const [url, setUrl] = useState("");
  const [kaQuery, setKaQuery] = useState("");
  const [kaPlz, setKaPlz] = useState("");
  const [feed, setFeed] = useState("");
  const [busy, setBusy] = useState(false);
  const [manuell, setManuell] = useState({ titel: "", plz: "", ort: "", preis: "", typ: "ETW", offer_type: "kauf", zimmer: "", wohnflaeche_m2: "", kaltmiete_monat: "", url: "" });
  const lade = useCallback(async () => setAdapters(await api("/api/adapters")), []);
  useEffect(() => { lade().catch(() => {}); }, [lade]);

  async function aktion(fn, okText) {
    setBusy(true); fehler("");
    try { const r = await fn(); meldung(okText(r)); lade(); suche(); }
    catch (e) { fehler(e.message); lade(); }
    finally { setBusy(false); }
  }

  return (
    <main>
      <section className="panel">
        <h3>Datenquellen (Adapter-Health)</h3>
        <table>
          <thead><tr><th>Portal</th><th>Klasse</th><th>Status</th><th>Letzter OK</th><th>Letzter Fehler</th><th>401/403/429</th><th>Inserate</th></tr></thead>
          <tbody>
            {adapters.map((a) => (
              <tr key={a.portal}>
                <td>{a.portal}</td><td>{a.klasse}</td>
                <td><span className={a.status === "ok" || a.status === "ready" ? "chip gut" : a.status === "blocked" ? "chip warn" : "chip"}>{a.status}</span></td>
                <td>{a.last_ok || "–"}</td><td className="klein">{a.last_error || "–"}</td>
                <td>{a.hits_401}/{a.hits_403}/{a.hits_429}</td><td>{a.total_seen}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted klein">
          Klasse A = offizielle API/Feed · B = höfliches Scraping (nur Privatmodus) ·
          C = URL-Import · D = lizenzierter Aggregator (0 €: deaktiviert).
          Scout24/Immowelt antworten automatisierten Abrufen mit 401/403 (Phase-0-Probe) –
          deren Objekte kommen per URL-Import (falls lesbar) oder manueller Erfassung.
        </p>
      </section>

      <section className="panel">
        <h3>URL-Import</h3>
        <div className="zeile">
          <input style={{ flex: 1 }} placeholder="Inserats-URL einfügen …" value={url} onChange={(e) => setUrl(e.target.value)} />
          <button disabled={busy} onClick={() => aktion(async () => post("/api/import", { url }), (r) => r.ist_neu ? "Objekt importiert." : "Objekt aktualisiert (kein neuer Preis).")}>Importieren</button>
        </div>
        <h3 style={{ marginTop: 18 }}>Kleinanzeigen-Poll (über lokalen API-LXC)</h3>
        <div className="zeile">
          <input placeholder="Suchbegriff (z. B. Wohnung)" value={kaQuery} onChange={(e) => setKaQuery(e.target.value)} />
          <input placeholder="PLZ" value={kaPlz} onChange={(e) => setKaPlz(e.target.value)} />
          <button disabled={busy} onClick={() => aktion(() => post("/api/poll/kleinanzeigen", { query: { query: kaQuery, plz: kaPlz } }), (r) => `${r.gesehen} Inserate gesehen, ${r.gemeldet ?? 0} Agenten-Treffer.`)}>
            Jetzt pollen (kann 1–2 Min. dauern)
          </button>
        </div>
        <h3 style={{ marginTop: 18 }}>OpenImmo-Feed (Makler-XML)</h3>
        <div className="zeile">
          <input style={{ flex: 1 }} placeholder="Feed-URL oder Dateipfad im Container" value={feed} onChange={(e) => setFeed(e.target.value)} />
          <button disabled={busy} onClick={() => aktion(() => post("/api/poll/openimmo", { quelle: feed }), (r) => `${r.gesehen} Inserate aus Feed gelesen.`)}>Feed lesen</button>
        </div>
      </section>

      <section className="panel">
        <h3>Manuelle Erfassung (Fallback für blockierte Portale)</h3>
        <form className="filter" onSubmit={(ev) => {
          ev.preventDefault();
          aktion(() => post("/api/objects/manual", {
            ...manuell,
            preis: manuell.preis ? Number(manuell.preis) : null,
            zimmer: manuell.zimmer ? Number(manuell.zimmer) : null,
            wohnflaeche_m2: manuell.wohnflaeche_m2 ? Number(manuell.wohnflaeche_m2) : null,
            kaltmiete_monat: manuell.kaltmiete_monat ? Number(manuell.kaltmiete_monat) : null,
            portal_objekt_id: `manuell-${Date.now()}`,
          }), () => "Objekt manuell angelegt.");
        }}>
          <input placeholder="Titel" value={manuell.titel} onChange={(e) => setManuell({ ...manuell, titel: e.target.value })} required />
          <input placeholder="PLZ" value={manuell.plz} onChange={(e) => setManuell({ ...manuell, plz: e.target.value })} />
          <input placeholder="Ort" value={manuell.ort} onChange={(e) => setManuell({ ...manuell, ort: e.target.value })} />
          <input placeholder="Preis €" value={manuell.preis} onChange={(e) => setManuell({ ...manuell, preis: e.target.value })} />
          <select value={manuell.typ} onChange={(e) => setManuell({ ...manuell, typ: e.target.value })}>
            <option value="ETW">Wohnung</option><option value="EFH">Haus</option><option value="MFH">Mehrfamilienhaus</option><option value="Grundstueck">Grundstück</option>
          </select>
          <input placeholder="Zimmer" value={manuell.zimmer} onChange={(e) => setManuell({ ...manuell, zimmer: e.target.value })} />
          <input placeholder="Wohnfläche m²" value={manuell.wohnflaeche_m2} onChange={(e) => setManuell({ ...manuell, wohnflaeche_m2: e.target.value })} />
          <input placeholder="Kaltmiete € (optional)" value={manuell.kaltmiete_monat} onChange={(e) => setManuell({ ...manuell, kaltmiete_monat: e.target.value })} />
          <input placeholder="Original-URL (optional)" value={manuell.url} onChange={(e) => setManuell({ ...manuell, url: e.target.value })} />
          <button disabled={busy}>Anlegen</button>
        </form>
      </section>
    </main>
  );
}

function AlarmeView() {
  const [alarme, setAlarme] = useState([]);
  useEffect(() => { api("/api/alerts?limit=100").then(setAlarme).catch(() => {}); }, []);
  return (
    <main><section className="panel">
      <h3>Alarme &amp; Ereignisse</h3>
      {alarme.map((a) => (
        <p key={a.id} className="zeile">
          <span className="chip">{a.kind}</span>
          <span>{a.titel || a.detail || ""} {a.ort ? `· ${a.plz} ${a.ort}` : ""}</span>
          <span className="muted klein">{a.created_at}{a.sent_at ? " · gesendet" : " · nur hier"}</span>
        </p>
      ))}
      {alarme.length === 0 && <p className="muted">Noch keine Ereignisse.</p>}
    </section></main>
  );
}

function Einstellungen({ meldung, fehler }) {
  const [werte, setWerte] = useState(null);
  useEffect(() => { api("/api/config").then((d) => setWerte(d.werte)).catch(() => {}); }, []);
  if (!werte) return <main className="panel">Lädt …</main>;
  const keys = Object.keys(werte);
  return (
    <main><section className="panel">
      <h3>Einstellungen</h3>
      <p className="muted klein">Geheimnisse (Telegram-Token, SMTP-Passwort) werden maskiert angezeigt; leer lassen = unverändert.</p>
      {keys.map((k) => {
        const w = werte[k];
        const isSecret = w && typeof w === "object" && "is_set" in w;
        return (
          <label key={k} className="cfg">
            <span>{k}{isSecret && w.is_set ? " (gesetzt)" : ""}</span>
            <input defaultValue={isSecret ? "" : String(w ?? "")}
              placeholder={isSecret ? "leer = unverändert" : ""}
              onChange={(e) => setWerte({ ...werte, [k]: isSecret ? e.target.value : e.target.value })} />
          </label>
        );
      })}
      <button onClick={async () => {
        fehler("");
        const out = {};
        for (const [k, v] of Object.entries(werte)) {
          out[k] = v && typeof v === "object" ? "" : v;
        }
        try { await post("/api/config", { werte: out }); meldung("Einstellungen gespeichert."); }
        catch (e) { fehler(e.message); }
      }}>Speichern</button>
    </section></main>
  );
}
