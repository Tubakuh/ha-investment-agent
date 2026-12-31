/**
 * Investment-Agent V16.38 – Moderne Broker-UI für Home Assistant (v1.1.0)
 *
 * Unterstützte Modi:
 * - mode: "overview"  -> Hero-Depotkopf + 2-Spalten-Handlungsbedarf (ersetzt Markdown-Textwand)
 * - mode: "portfolio" -> Alle aktiven Positionen (auto-hide bei menge == 0) mit Gradient-Charts,
 *                        Suche, Filter & Umschalter Kacheln / Kompakte Tabelle
 * - mode: "watchlist" -> 10 rotierende Kandidaten-Slots mit Gradient-Charts & Live-Kursen
 *
 * 100 % native Home-Assistant-Theme-Variablen (Dark & Light Mode), zero HACS-Frontend-Abhängigkeiten.
 */

class InvestmentAgentPortfolioCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      mode: "portfolio",
      title: "",
      hide_hold_default: false,
      view: "cards",
    };
    this._filter = "ALL";
    this._showHold = true;
    this._view = "cards";
    this._search = "";
    this._sort = "prio";
    this._lastSig = "";
  }

  setConfig(config) {
    this._config = {
      mode: config.mode || "portfolio",
      title: config.title || "",
      hide_hold_default: Boolean(config.hide_hold_default),
      view: config.view || "cards",
    };
    this._showHold = !this._config.hide_hold_default;
    this._view = this._config.view;
    this._render();
  }

  getCardSize() {
    return this._config.mode === "overview" ? 6 : 8;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 6 };
  }

  set hass(hass) {
    this._hass = hass;
    const sig = this._computeStateSignature();
    if (sig !== this._lastSig) {
      this._lastSig = sig;
      this._render();
    }
  }

  _computeStateSignature() {
    if (!this._hass) return "";
    const states = this._hass.states;
    const mode = this._config.mode;
    const parts = [mode, this._filter, String(this._showHold), this._view, this._search, this._sort];
    if (mode === "overview") {
      for (const k of [
        "sensor.investment_agent_handlungsbedarf",
        "sensor.investment_agent_depot_gesamt",
        "sensor.investment_agent_depot_ing",
        "sensor.investment_agent_depot_bison",
        "sensor.investment_agent_watchlist",
      ]) {
        const st = states[k];
        if (st) parts.push(`${k}:${st.state}:${st.last_updated}`);
      }
      return parts.join("|");
    }
    const prefix = mode === "watchlist" ? "sensor.inv_watch_" : "sensor.inv_wert_";
    for (const key of Object.keys(states)) {
      if (key.startsWith(prefix) || key === "sensor.investment_agent_watchlist") {
        const st = states[key];
        parts.push(`${key}:${st.state}:${st.last_updated}`);
      }
    }
    return parts.join("|");
  }

  _openMoreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(
      new CustomEvent("hass-more-info", {
        bubbles: true,
        composed: true,
        detail: { entityId },
      })
    );
  }

  _copyText(event, text) {
    event.stopPropagation();
    if (!text || text === "ISIN nicht bestätigt") return;
    const btn = event.currentTarget;
    const orig = btn.innerHTML;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).catch(() => {});
    }
    btn.textContent = "✓ Kopiert";
    setTimeout(() => {
      btn.innerHTML = orig;
    }, 1200);
  }

  _fmtEur(val, digits = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return (
      Number(val).toLocaleString("de-DE", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      }) + " €"
    );
  }

  _fmtPct(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const n = Number(val);
    return (
      (n > 0 ? "+" : "") +
      n.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) +
      " %"
    );
  }

  _slug(name) {
    return String(name || "")
      .toLowerCase()
      .replace(/ä/g, "ae")
      .replace(/ö/g, "oe")
      .replace(/ü/g, "ue")
      .replace(/ß/g, "ss")
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_|_$/g, "");
  }

  _buildAreaChartSvg(points, uid, compact = false) {
    if (!Array.isArray(points) || points.length < 2) {
      return compact
        ? `<span class="muted" style="font-size:11px">—</span>`
        : `<div class="chart-empty">Verlauf wird aufgezeichnet …</div>`;
    }
    const nums = points.map(Number).filter((n) => !Number.isNaN(n));
    if (nums.length < 2) {
      return compact
        ? `<span class="muted" style="font-size:11px">—</span>`
        : `<div class="chart-empty">Verlauf wird aufgezeichnet …</div>`;
    }

    const min = Math.min(...nums);
    const max = Math.max(...nums);
    const span = max - min || 1;
    const w = compact ? 92 : 240;
    const h = compact ? 26 : 56;
    const padX = 4;
    const padY = 5;

    const pts = nums.map((v, i) => {
      const x = padX + (i / (nums.length - 1)) * (w - padX * 2);
      const y = h - padY - ((v - min) / span) * (h - padY * 2);
      return [x, y];
    });
    const linePath = pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const areaPath = `${linePath} L${pts[pts.length - 1][0].toFixed(1)},${(h - 1).toFixed(1)} L${pts[0][0].toFixed(1)},${(h - 1).toFixed(1)} Z`;

    const first = nums[0];
    const last = nums[nums.length - 1];
    const up = last >= first;
    const color = up ? "#22c55e" : "#ef4444";
    const startY = pts[0][1].toFixed(1);
    const endX = pts[pts.length - 1][0].toFixed(1);
    const endY = pts[pts.length - 1][1].toFixed(1);
    const gradId = `g_${uid.replace(/[^a-zA-Z0-9]/g, "")}`;

    if (compact) {
      return `
        <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" style="display:block">
          <defs>
            <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="${color}" stop-opacity="0.28"/>
              <stop offset="100%" stop-color="${color}" stop-opacity="0.0"/>
            </linearGradient>
          </defs>
          <path d="${areaPath}" fill="url(#${gradId})" />
          <path d="${linePath}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      `;
    }

    const digits = min < 1 ? 4 : 2;
    const pct30 = first > 0 ? ((last - first) / first) * 100 : null;
    return `
      <svg class="area-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="30-Tage-Kursverlauf">
        <defs>
          <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${color}" stop-opacity="0.30"/>
            <stop offset="100%" stop-color="${color}" stop-opacity="0.02"/>
          </linearGradient>
        </defs>
        <line x1="${padX}" y1="${startY}" x2="${w - padX}" y2="${startY}" stroke="currentColor" stroke-opacity="0.16" stroke-dasharray="3 3" stroke-width="1" />
        <path d="${areaPath}" fill="url(#${gradId})" />
        <path d="${linePath}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="${endX}" cy="${endY}" r="3" fill="${color}" />
      </svg>
      <div class="chart-meta">
        <span>30T: ${this._fmtEur(min, digits)} – ${this._fmtEur(max, digits)}</span>
        <span class="${up ? "pos" : "neg"}">${pct30 !== null ? `30T ${this._fmtPct(pct30)}` : ""}</span>
      </div>
    `;
  }

  _badgeMeta(cat) {
    switch (cat) {
      case "VERKAUFEN":
        return { label: "VERKAUFEN", cls: "b-red" };
      case "KAUFEN":
        return { label: "KAUFEN", cls: "b-green" };
      case "VERKAUF_PRUEFEN":
        return { label: "Verkauf prüfen", cls: "b-amber" };
      case "KAUF_PRUEFEN":
        return { label: "Kauf prüfen", cls: "b-blue" };
      case "RISIKO_HALTEN":
        return { label: "Risiko-Halten", cls: "b-amber" };
      case "RESTWERT_HALTEN":
        return { label: "Restwertregel", cls: "b-muted" };
      case "BEOBACHTEN":
        return { label: "Beobachten", cls: "b-muted" };
      default:
        return { label: "Halten", cls: "b-muted" };
    }
  }

  _isinBtn(isin) {
    if (!isin || isin === "ISIN nicht bestätigt") {
      return `<span class="isin-missing">ISIN offen</span>`;
    }
    return `<button class="isin-btn" data-copy="${isin}" title="ISIN/Ticker kopieren">${isin}</button>`;
  }

  _getActivePositions() {
    if (!this._hass) return [];
    const list = [];
    for (const [entityId, st] of Object.entries(this._hass.states)) {
      if (!entityId.startsWith("sensor.inv_wert_")) continue;
      if (st.state === "unavailable" || st.state === "unknown") continue;
      const a = st.attributes || {};
      if (!a.aktiv || Number(a.menge || 0) <= 0) continue;
      list.push({
        entityId,
        kursEntityId: a.kurs_entity_id,
        wert: Number(st.state),
        ...a,
      });
    }
    return list;
  }

  _getWatchlistSlots() {
    if (!this._hass) return [];
    const overview = this._hass.states["sensor.investment_agent_watchlist"];
    const baseSlots = (overview && overview.attributes && overview.attributes.slots) || [];
    const watchBySlug = {};
    for (const [entityId, st] of Object.entries(this._hass.states)) {
      if (!entityId.startsWith("sensor.inv_watch_")) continue;
      const a = st.attributes || {};
      if (a.slug) {
        watchBySlug[a.slug] = { entityId, state: st.state, ...a };
      }
    }
    if (baseSlots.length > 0) {
      return baseSlots.map((s) => {
        const live = s.slug ? watchBySlug[s.slug] : null;
        return live ? { ...s, ...live } : s;
      });
    }
    return Object.values(watchBySlug).sort((a, b) => (a.slot || 99) - (b.slot || 99));
  }

  _renderOverview() {
    const hb = this._hass?.states["sensor.investment_agent_handlungsbedarf"];
    const attrs = (hb && hb.attributes) || {};
    const depotTotal = Number(this._hass?.states["sensor.investment_agent_depot_gesamt"]?.state || 0);
    const depotIng = Number(this._hass?.states["sensor.investment_agent_depot_ing"]?.state || 0);
    const depotBison = Number(this._hass?.states["sensor.investment_agent_depot_bison"]?.state || 0);
    const ingPct = depotTotal > 0 ? Math.round((depotIng / depotTotal) * 100) : 0;
    const bisonPct = depotTotal > 0 ? 100 - ingPct : 0;

    const vk = attrs.verkaufen || [];
    const kf = attrs.kaufen || [];
    const vp = attrs.verkauf_pruefen || [];
    const kp = attrs.kauf_pruefen || [];
    const wn = attrs.warnungen || [];
    const schluss = attrs.schlussuebersicht || {};
    const liveHits = attrs.live_hits || 0;
    const activeCount = attrs.active_position_count || 0;

    const sellOrderHtml =
      vk.length > 0
        ? vk
            .map(
              (i) => `
            <div class="action-row accent-red" data-entity="sensor.inv_wert_${this._slug(i.name)}">
              <div class="ar-left">
                <div class="ar-name">${i.name} ${this._isinBtn(i.isin)}</div>
                <div class="ar-sub">${i.begruendung || ""}</div>
              </div>
              <div class="ar-right">
                <span class="badge b-red">VERKAUFEN</span>
                <div class="ar-val">Limit ${this._fmtEur(i.limit_eur)}</div>
              </div>
            </div>`
            )
            .join("")
        : `<div class="quiet-box"><span class="dot dot-muted"></span>Keine freigegebene Verkaufsorder</div>`;

    const buyOrderHtml =
      kf.length > 0
        ? kf
            .map(
              (i) => `
            <div class="action-row accent-green" data-entity="sensor.inv_watch_${this._slug(i.name)}">
              <div class="ar-left">
                <div class="ar-name">${i.name} ${this._isinBtn(i.isin)}</div>
                <div class="ar-sub">${i.begruendung || ""}</div>
              </div>
              <div class="ar-right">
                <span class="badge b-green">KAUFEN</span>
                <div class="ar-val">Limit ${this._fmtEur(i.limit_eur)}</div>
              </div>
            </div>`
            )
            .join("")
        : `<div class="quiet-box"><span class="dot dot-muted"></span>Keine freigegebene Kauforder</div>`;

    const vpHtml = vp.length
      ? vp
          .map(
            (i) => `
          <div class="action-row accent-amber" data-entity="sensor.inv_wert_${this._slug(i.name)}">
            <div class="ar-left">
              <div class="ar-name">
                <span>${i.name}</span>
                ${this._isinBtn(i.isin)}
                ${i.restwertregel ? `<span class="tag-soft">Restwert</span>` : ""}
              </div>
              <div class="ar-sub">${i.aktion_label || "Verkauf prüfen"}</div>
            </div>
            <div class="ar-right">
              <div class="ar-val">${this._fmtEur(i.wert_eur)}</div>
              <div class="ar-sub">${i.depot_anteil_prozent || 0} % Depot</div>
            </div>
          </div>`
          )
          .join("")
      : `<div class="quiet-box">Keine offenen Verkaufsprüfungen</div>`;

    const kpHtml = kp.length
      ? kp
          .map(
            (i) => `
          <div class="action-row accent-blue" data-entity="sensor.inv_watch_${this._slug(i.name)}">
            <div class="ar-left">
              <div class="ar-name"><span>${i.name}</span> ${this._isinBtn(i.isin)}</div>
              <div class="ar-sub">${i.bedingung || i.begruendung || "Bodenbildung abwarten"}</div>
            </div>
            <div class="ar-right">
              <div class="ar-val">${this._fmtEur(i.kurs_eur)}</div>
              <div class="ar-sub">Kandidat</div>
            </div>
          </div>`
          )
          .join("")
      : `<div class="quiet-box">Keine offenen Kaufprüfungen</div>`;

    const wnHtml = wn.length
      ? wn
          .map(
            (i) => `
          <div class="action-row accent-muted" data-entity="sensor.inv_wert_${this._slug(i.name)}">
            <div class="ar-left">
              <div class="ar-name"><span>${i.name}</span> ${this._isinBtn(i.isin)}</div>
              <div class="ar-sub">${i.aktion_label || "Risikoprüfung"}</div>
            </div>
            <div class="ar-right">
              <div class="ar-val">${this._fmtEur(i.wert_eur)}</div>
            </div>
          </div>`
          )
          .join("")
      : "";

    return `
      <div class="hero">
        <div class="hero-main" data-entity="sensor.investment_agent_depot_gesamt" title="Klick für Gesamtdepot-Verlauf">
          <div class="hero-kicker">INVESTMENT-AGENT V16.38 · LIVE-DEPOTWERT</div>
          <div class="hero-value">${this._fmtEur(depotTotal)}</div>
          <div class="hero-split">
            <span class="split-pill" data-entity="sensor.investment_agent_depot_ing">ING <strong>${this._fmtEur(depotIng)}</strong> (${ingPct} %)</span>
            <span class="split-pill" data-entity="sensor.investment_agent_depot_bison">BISON <strong>${this._fmtEur(depotBison)}</strong> (${bisonPct} %)</span>
            <span class="split-pill muted">● ${liveHits}/${activeCount} Live</span>
          </div>
          <div class="alloc-bar" aria-hidden="true">
            <div class="alloc-ing" style="width:${ingPct}%"></div>
            <div class="alloc-bison" style="width:${bisonPct}%"></div>
          </div>
        </div>

        <div class="kpi-row">
          <div class="kpi ${vk.length > 0 ? "kpi-red" : ""}">
            <div class="kpi-num">${vk.length}</div>
            <div class="kpi-lbl">Verkaufen</div>
          </div>
          <div class="kpi ${kf.length > 0 ? "kpi-green" : ""}">
            <div class="kpi-num">${kf.length}</div>
            <div class="kpi-lbl">Kaufen</div>
          </div>
          <div class="kpi kpi-amber">
            <div class="kpi-num">${vp.length}</div>
            <div class="kpi-lbl">Verkauf prüfen</div>
          </div>
          <div class="kpi kpi-blue">
            <div class="kpi-num">${kp.length}</div>
            <div class="kpi-lbl">Kauf prüfen</div>
          </div>
        </div>
      </div>

      <div class="ov-grid">
        <div class="ov-col">
          <div class="sec-head"><span class="dot dot-red"></span>1. Verkaufen (freigegeben)</div>
          ${sellOrderHtml}

          <div class="sec-head" style="margin-top:14px"><span class="dot dot-amber"></span>3. Verkauf prüfen (${vp.length})</div>
          <div class="action-list">${vpHtml}</div>
        </div>

        <div class="ov-col">
          <div class="sec-head"><span class="dot dot-green"></span>2. Kaufen (freigegeben)</div>
          ${buyOrderHtml}

          <div class="sec-head" style="margin-top:14px"><span class="dot dot-blue"></span>4. Kauf prüfen (${kp.length})</div>
          <div class="action-list">${kpHtml}</div>

          ${
            wnHtml
              ? `<div class="sec-head" style="margin-top:14px"><span class="dot dot-muted"></span>5. Risiko- & Restwert-Halten (${wn.length})</div>
                 <div class="action-list">${wnHtml}</div>`
              : ""
          }
        </div>
      </div>

      <div class="ov-foot">
        <strong>Schlussübersicht:</strong>
        ${schluss.verkaufen_text || "Keine freigegebene Verkaufsorder."} ·
        ${schluss.kaufen_text || "Keine freigegebene Kauforder."}
      </div>
    `;
  }

  _renderPortfolio() {
    const all = this._getActivePositions();
    const q = this._search.trim().toLowerCase();
    const holdCount = all.filter((p) => p.kategorie === "HALTEN").length;

    const filtered = all.filter((p) => {
      if (this._filter === "ACTION" && p.kategorie === "HALTEN") return false;
      if (this._filter === "ING" && p.plattform !== "ING") return false;
      if (this._filter === "BISON" && p.plattform !== "BISON") return false;
      if (!this._showHold && p.kategorie === "HALTEN") return false;
      if (
        q &&
        !(
          String(p.name || "").toLowerCase().includes(q) ||
          String(p.symbol || "").toLowerCase().includes(q) ||
          String(p.isin || "").toLowerCase().includes(q)
        )
      ) {
        return false;
      }
      return true;
    });

    if (this._sort === "prio") {
      filtered.sort((a, b) => (a.prioritaet || 50) - (b.prioritaet || 50) || b.wert - a.wert);
    } else if (this._sort === "value") {
      filtered.sort((a, b) => b.wert - a.wert);
    } else if (this._sort === "day_desc") {
      filtered.sort((a, b) => (b.tagesaenderung_prozent ?? -999) - (a.tagesaenderung_prozent ?? -999));
    } else if (this._sort === "day_asc") {
      filtered.sort((a, b) => (a.tagesaenderung_prozent ?? 999) - (b.tagesaenderung_prozent ?? 999));
    }

    let contentHtml = "";
    if (!filtered.length) {
      contentHtml = `<div class="empty">Keine aktiven Positionen für diesen Filter. Verkaufte Aktien (Menge = 0) werden automatisch ausgeblendet.</div>`;
    } else if (this._view === "table") {
      contentHtml = `
        <div class="tbl-wrap">
          <table class="pos-table">
            <thead>
              <tr>
                <th>Position</th>
                <th>ISIN</th>
                <th class="r">Stück</th>
                <th class="r">Kurs</th>
                <th class="r">Wert</th>
                <th class="r">Heute</th>
                <th>30T</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              ${filtered
                .map((p) => {
                  const badge = this._badgeMeta(p.kategorie);
                  const d = p.tagesaenderung_prozent;
                  const dayCls = d > 0 ? "pos" : d < 0 ? "neg" : "muted";
                  const kDigits = Number(p.kurs_eur) < 1 ? 4 : 2;
                  return `
                    <tr data-entity="${p.entityId}">
                      <td>
                        <div class="t-name">${p.name}</div>
                        <div class="t-sub">${p.plattform} · ${p.symbol} · ${p.depot_anteil_prozent || 0} %</div>
                      </td>
                      <td>${this._isinBtn(p.isin)}</td>
                      <td class="r mono">${Number(p.menge).toLocaleString("de-DE", { maximumFractionDigits: 4 })}</td>
                      <td class="r mono">${this._fmtEur(p.kurs_eur, kDigits)}</td>
                      <td class="r mono strong">${this._fmtEur(p.wert)}</td>
                      <td class="r mono ${dayCls}">${this._fmtPct(d)}</td>
                      <td>${this._buildAreaChartSvg(p.sparkline_30d, "t_" + p.slug, true)}</td>
                      <td><span class="badge ${badge.cls}">${p.aktion_label || badge.label}</span></td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;
    } else {
      contentHtml = `
        <div class="card-grid">
          ${filtered
            .map((p) => {
              const badge = this._badgeMeta(p.kategorie);
              const d = p.tagesaenderung_prozent;
              const dayPillCls = d > 0 ? "pill-pos" : d < 0 ? "pill-neg" : "pill-flat";
              const kDigits = Number(p.kurs_eur) < 1 ? 4 : 2;
              const mengeFmt = Number(p.menge).toLocaleString("de-DE", { maximumFractionDigits: 4 });
              return `
                <div class="stock-card" data-entity="${p.entityId}">
                  <div class="sc-head">
                    <div class="sc-id">
                      <div class="sc-name">${p.name}</div>
                      <div class="sc-meta">${p.plattform} · ${p.symbol || "—"}</div>
                    </div>
                    <span class="badge ${badge.cls}">${p.aktion_label || badge.label}</span>
                  </div>

                  <div class="sc-price-row">
                    <div>
                      <div class="sc-val">${this._fmtEur(p.wert)}</div>
                      <div class="sc-sub">${mengeFmt} Stk. × ${this._fmtEur(p.kurs_eur, kDigits)} · ${p.depot_anteil_prozent || 0} %</div>
                    </div>
                    <span class="day-pill ${dayPillCls}">${this._fmtPct(d)}</span>
                  </div>

                  <div class="sc-chart">
                    ${this._buildAreaChartSvg(p.sparkline_30d, "p_" + p.slug, false)}
                  </div>

                  <div class="sc-foot">
                    ${this._isinBtn(p.isin)}
                    ${
                      p.kursEntityId
                        ? `<button class="mini-btn" data-more="${p.kursEntityId}">Kurs-Verlauf</button>`
                        : ""
                    }
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      `;
    }

    return `
      <div class="toolbar">
        <div>
          <div class="title">${this._config.title || "Meine Positionen"}</div>
          <div class="subtitle">${all.length} aktive Positionen · Klick auf Karte öffnet HA-Verlaufschart</div>
        </div>
        <div class="controls">
          <input class="search" type="search" placeholder="Suchen (Name, Symbol, ISIN)…" value="${this._search.replace(/"/g, "&quot;")}" />
          <select class="select-sort">
            <option value="prio" ${this._sort === "prio" ? "selected" : ""}>Sort: Dringlichkeit</option>
            <option value="value" ${this._sort === "value" ? "selected" : ""}>Sort: Wert €</option>
            <option value="day_desc" ${this._sort === "day_desc" ? "selected" : ""}>Sort: Tages-Gewinner</option>
            <option value="day_asc" ${this._sort === "day_asc" ? "selected" : ""}>Sort: Tages-Verlierer</option>
          </select>
          <div class="view-switch">
            <button class="vs-btn ${this._view === "cards" ? "active" : ""}" data-view="cards">Kacheln</button>
            <button class="vs-btn ${this._view === "table" ? "active" : ""}" data-view="table">Liste</button>
          </div>
        </div>
      </div>

      <div class="filters">
        <button class="chip ${this._filter === "ALL" ? "active" : ""}" data-filter="ALL">Alle (${all.length})</button>
        <button class="chip ${this._filter === "ACTION" ? "active" : ""}" data-filter="ACTION">Prüfen / Risiko</button>
        <button class="chip ${this._filter === "ING" ? "active" : ""}" data-filter="ING">ING</button>
        <button class="chip ${this._filter === "BISON" ? "active" : ""}" data-filter="BISON">BISON</button>
        <button class="chip ${!this._showHold ? "active" : ""}" data-toggle-hold="1">${this._showHold ? `Halten ausblenden (${holdCount})` : `Halten zeigen (${holdCount})`}</button>
      </div>

      ${contentHtml}
    `;
  }

  _renderWatchlist() {
    const slots = this._getWatchlistSlots();
    const activeCount = slots.filter((s) => s.aktiv).length;

    const cards = slots
      .map((s) => {
        if (!s.aktiv) {
          return `
            <div class="stock-card card-free">
              <div class="sc-head">
                <div class="sc-name muted">Slot #${s.slot} · Frei</div>
                <span class="badge b-muted">Frei</span>
              </div>
              <div class="sc-sub" style="margin-top:8px">
                Freier Echtzeit-Slot – belegbar über Dienst <code>investment_agent.set_watchlist_slot</code>
              </div>
            </div>
          `;
        }
        const badge = this._badgeMeta(s.kategorie);
        const d = s.tagesaenderung_prozent;
        const dayPillCls = d > 0 ? "pill-pos" : d < 0 ? "pill-neg" : "pill-flat";
        const price = s.kurs_eur ?? s.state;
        const kDigits = Number(price) < 1 ? 4 : 2;
        return `
          <div class="stock-card" data-entity="${s.entityId || ""}">
            <div class="sc-head">
              <div class="sc-id">
                <div class="sc-name"><span class="slot-num">#${s.slot}</span> ${s.name}</div>
                <div class="sc-meta">${s.symbol}</div>
              </div>
              <span class="badge ${badge.cls}">${badge.label}</span>
            </div>

            <div class="sc-price-row">
              <div>
                <div class="sc-val">${this._fmtEur(price, kDigits)}</div>
                <div class="sc-sub">${s.live ? "● Live-Kurs" : "○ Referenz"}</div>
              </div>
              <span class="day-pill ${dayPillCls}">${this._fmtPct(d)}</span>
            </div>

            <div class="sc-chart">
              ${this._buildAreaChartSvg(s.sparkline_30d, "w_" + (s.slug || s.slot), false)}
            </div>

            ${s.bedingung ? `<div class="sc-note">${s.bedingung}</div>` : ""}

            <div class="sc-foot">
              ${this._isinBtn(s.isin)}
              <span class="sc-meta">HA-Historie aktiv</span>
            </div>
          </div>
        `;
      })
      .join("");

    return `
      <div class="toolbar">
        <div>
          <div class="title">${this._config.title || "Watchlist – 10 Rotierende Slots"}</div>
          <div class="subtitle">${activeCount} von 10 Slots aktiv · Jeder Kandidat schreibt eine eigene saubere HA-Kurshistorie</div>
        </div>
      </div>
      <div class="card-grid">${cards || '<div class="empty">Noch keine Watchlist-Daten geladen.</div>'}</div>
    `;
  }

  _render() {
    if (!this.shadowRoot) return;
    const mode = this._config.mode;
    const body =
      mode === "overview"
        ? this._renderOverview()
        : mode === "watchlist"
        ? this._renderWatchlist()
        : this._renderPortfolio();

    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; width: 100%; }
        ha-card {
          padding: 16px;
          border-radius: var(--ha-card-border-radius, 14px);
          overflow: hidden;
        }
        * { box-sizing: border-box; }
        .muted { color: var(--secondary-text-color); }
        .pos { color: #22c55e; }
        .neg { color: #ef4444; }
        .mono { font-variant-numeric: tabular-nums; font-family: var(--code-font-family, monospace); }
        .strong { font-weight: 700; }

        /* Hero Overview */
        .hero {
          display: grid;
          grid-template-columns: 1.5fr 1fr;
          gap: 16px;
          align-items: center;
          padding-bottom: 16px;
          border-bottom: 1px solid var(--divider-color);
        }
        @media (max-width: 820px) { .hero { grid-template-columns: 1fr; } }
        .hero-main { cursor: pointer; }
        .hero-kicker { font-size: 11px; letter-spacing: 0.06em; font-weight: 600; color: var(--secondary-text-color); }
        .hero-value { font-size: 32px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 2px; color: var(--primary-text-color); }
        .hero-split { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px; font-size: 12px; color: var(--secondary-text-color); }
        .split-pill { cursor: pointer; }
        .split-pill strong { color: var(--primary-text-color); }
        .alloc-bar { display: flex; height: 6px; border-radius: 999px; overflow: hidden; margin-top: 10px; background: var(--divider-color); max-width: 380px; }
        .alloc-ing { background: #3b82f6; }
        .alloc-bison { background: #a855f7; }

        .kpi-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
        @media (max-width: 520px) { .kpi-row { grid-template-columns: repeat(2, 1fr); } }
        .kpi {
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          border: 1px solid var(--divider-color);
          border-radius: 12px;
          padding: 10px 8px;
          text-align: center;
        }
        .kpi-num { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; }
        .kpi-lbl { font-size: 11px; color: var(--secondary-text-color); margin-top: 2px; }
        .kpi-red { border-color: rgba(239,68,68,0.6); }
        .kpi-red .kpi-num { color: #ef4444; }
        .kpi-green { border-color: rgba(34,197,94,0.6); }
        .kpi-green .kpi-num { color: #22c55e; }
        .kpi-amber .kpi-num { color: #f59e0b; }
        .kpi-blue .kpi-num { color: #3b82f6; }

        .ov-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-top: 16px; }
        @media (max-width: 820px) { .ov-grid { grid-template-columns: 1fr; } }
        .sec-head { display: flex; align-items: center; gap: 7px; font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); margin-bottom: 8px; }
        .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
        .dot-red { background: #ef4444; }
        .dot-green { background: #22c55e; }
        .dot-amber { background: #f59e0b; }
        .dot-blue { background: #3b82f6; }
        .dot-muted { background: var(--secondary-text-color); opacity: 0.6; }

        .quiet-box {
          display: flex; align-items: center; gap: 8px;
          padding: 9px 12px; border-radius: 10px; font-size: 12px;
          color: var(--secondary-text-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.06));
          border: 1px dashed var(--divider-color);
        }
        .action-list { display: flex; flex-direction: column; gap: 6px; }
        .action-row {
          display: flex; justify-content: space-between; align-items: center; gap: 10px;
          padding: 8px 11px; border-radius: 10px; cursor: pointer;
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
          border: 1px solid var(--divider-color);
          border-left-width: 3px;
          transition: border-color 0.15s ease, transform 0.12s ease;
        }
        .action-row:hover { border-color: var(--primary-color); }
        .accent-red { border-left-color: #ef4444; }
        .accent-green { border-left-color: #22c55e; }
        .accent-amber { border-left-color: #f59e0b; }
        .accent-blue { border-left-color: #3b82f6; }
        .accent-muted { border-left-color: var(--secondary-text-color); }
        .ar-left { min-width: 0; }
        .ar-name { font-size: 13px; font-weight: 600; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; color: var(--primary-text-color); }
        .ar-sub { font-size: 11px; color: var(--secondary-text-color); margin-top: 2px; }
        .ar-right { text-align: right; shrink: 0; white-space: nowrap; }
        .ar-val { font-size: 13px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
        .tag-soft { font-size: 10px; padding: 1px 6px; border-radius: 999px; border: 1px solid var(--divider-color); color: var(--secondary-text-color); }
        .ov-foot { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--divider-color); font-size: 12px; color: var(--secondary-text-color); }

        /* Toolbar & Controls */
        .toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 10px; }
        .title { font-size: 16px; font-weight: 700; color: var(--primary-text-color); }
        .subtitle { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
        .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
        .search, .select-sort {
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          border: 1px solid var(--divider-color);
          color: var(--primary-text-color);
          border-radius: 8px;
          padding: 6px 10px;
          font-size: 12px;
        }
        .search { width: 200px; max-width: 100%; }
        .view-switch { display: inline-flex; border: 1px solid var(--divider-color); border-radius: 8px; overflow: hidden; }
        .vs-btn {
          border: none; background: transparent; color: var(--secondary-text-color);
          padding: 6px 10px; font-size: 12px; cursor: pointer;
        }
        .vs-btn.active { background: var(--primary-color); color: var(--text-primary-color, #fff); }

        .filters { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
        .chip {
          border: 1px solid var(--divider-color); background: transparent;
          color: var(--primary-text-color); border-radius: 999px;
          padding: 4px 11px; font-size: 12px; cursor: pointer;
        }
        .chip.active { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }

        /* Responsive Multi-Column Stock Card Grid */
        .card-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(255px, 1fr));
          gap: 12px;
        }
        .stock-card {
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
          border: 1px solid var(--divider-color);
          border-radius: 14px;
          padding: 13px;
          cursor: pointer;
          display: flex;
          flex-direction: column;
          gap: 9px;
          transition: border-color 0.15s ease, transform 0.15s ease;
        }
        .stock-card:hover { border-color: var(--primary-color); transform: translateY(-1px); }
        .card-free { opacity: 0.65; border-style: dashed; cursor: default; }
        .card-free:hover { transform: none; border-color: var(--divider-color); }

        .sc-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
        .sc-id { min-width: 0; }
        .sc-name { font-size: 14px; font-weight: 700; color: var(--primary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .slot-num { font-family: monospace; color: var(--secondary-text-color); font-weight: 600; }
        .sc-meta { font-size: 11px; color: var(--secondary-text-color); margin-top: 1px; }

        .sc-price-row { display: flex; justify-content: space-between; align-items: flex-end; gap: 8px; }
        .sc-val { font-size: 20px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--primary-text-color); line-height: 1.15; }
        .sc-sub { font-size: 11px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; margin-top: 2px; }

        .day-pill { font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums; padding: 3px 8px; border-radius: 8px; white-space: nowrap; }
        .pill-pos { background: rgba(34,197,94,0.16); color: #22c55e; }
        .pill-neg { background: rgba(239,68,68,0.16); color: #ef4444; }
        .pill-flat { background: rgba(127,127,127,0.15); color: var(--secondary-text-color); }

        .sc-chart { margin-top: 2px; }
        .area-chart { width: 100%; height: 54px; display: block; }
        .chart-meta { display: flex; justify-content: space-between; font-size: 11px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; margin-top: 3px; }
        .chart-empty { font-size: 11px; color: var(--secondary-text-color); text-align: center; padding: 14px 0; }
        .sc-note { font-size: 11px; color: var(--secondary-text-color); line-height: 1.35; }

        .sc-foot { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding-top: 8px; border-top: 1px solid var(--divider-color); }

        .badge { font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 999px; white-space: nowrap; border: 1px solid currentColor; }
        .b-red { color: #ef4444; background: rgba(239,68,68,0.10); }
        .b-green { color: #22c55e; background: rgba(34,197,94,0.10); }
        .b-amber { color: #f59e0b; background: rgba(245,158,11,0.10); }
        .b-blue { color: #3b82f6; background: rgba(59,130,246,0.10); }
        .b-muted { color: var(--secondary-text-color); }

        .isin-btn, .mini-btn {
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
          color: var(--primary-text-color);
          border-radius: 6px;
          padding: 2px 7px;
          font-size: 11px;
          font-family: monospace;
          cursor: pointer;
        }
        .isin-btn:hover, .mini-btn:hover { border-color: var(--primary-color); }
        .isin-missing { font-size: 11px; color: var(--secondary-text-color); opacity: 0.7; }

        /* Table View */
        .tbl-wrap { overflow-x: auto; }
        .pos-table { width: 100%; border-collapse: collapse; font-size: 12px; }
        .pos-table th { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--divider-color); color: var(--secondary-text-color); font-weight: 600; font-size: 11px; }
        .pos-table td { padding: 8px 6px; border-bottom: 1px solid var(--divider-color); vertical-align: middle; }
        .pos-table tbody tr { cursor: pointer; }
        .pos-table tbody tr:hover { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
        .pos-table .r { text-align: right; }
        .t-name { font-weight: 600; color: var(--primary-text-color); }
        .t-sub { font-size: 11px; color: var(--secondary-text-color); }
        .empty { font-size: 12px; color: var(--secondary-text-color); padding: 14px 4px; }
      </style>
      <ha-card>${body}</ha-card>
    `;

    // Bind events
    const searchEl = this.shadowRoot.querySelector(".search");
    if (searchEl) {
      searchEl.addEventListener("input", (e) => {
        this._search = e.target.value;
        const pos = e.target.selectionStart;
        this._render();
        const next = this.shadowRoot.querySelector(".search");
        if (next) {
          next.focus();
          if (pos !== null) next.setSelectionRange(pos, pos);
        }
      });
    }
    const sortEl = this.shadowRoot.querySelector(".select-sort");
    if (sortEl) {
      sortEl.addEventListener("change", (e) => {
        this._sort = e.target.value;
        this._render();
      });
    }
    this.shadowRoot.querySelectorAll("[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._view = btn.getAttribute("data-view");
        this._render();
      });
    });
    this.shadowRoot.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._filter = btn.getAttribute("data-filter");
        this._render();
      });
    });
    this.shadowRoot.querySelectorAll("[data-toggle-hold]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._showHold = !this._showHold;
        this._render();
      });
    });
    this.shadowRoot.querySelectorAll("[data-copy]").forEach((btn) => {
      btn.addEventListener("click", (e) => this._copyText(e, btn.getAttribute("data-copy")));
    });
    this.shadowRoot.querySelectorAll("[data-more]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._openMoreInfo(btn.getAttribute("data-more"));
      });
    });
    this.shadowRoot.querySelectorAll("[data-entity]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._openMoreInfo(el.getAttribute("data-entity"));
      });
    });
  }
}

if (!customElements.get("investment-agent-portfolio-card")) {
  customElements.define("investment-agent-portfolio-card", InvestmentAgentPortfolioCard);
}
