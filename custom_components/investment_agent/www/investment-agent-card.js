/**
 * Investment-Agent V16.38 – Dynamische Portfolio- & Watchlist-Karte für Home Assistant
 *
 * Features:
 * - Zeigt ausschließlich aktive Positionen (menge > 0) – komplett verkaufte Aktien
 *   verschwinden sofort automatisch ohne YAML-Änderung!
 * - Zeigt Stückzahl, aktuellen Kurs (€), Positionswert (€), Depotanteil (%), Tages-%
 *   und einen eingebetteten SVG-Verlaufschart je Position.
 * - Klick auf eine Position oder einen Watchlist-Slot öffnet direkt den nativen
 *   Home-Assistant-Verlaufsdialog (Recorder & Langzeitstatistik).
 * - 1-Klick-ISIN-/Ticker-Kopierbutton gemäß V16.36/V16.38.
 * - Unterstützt mode: "portfolio" (eigene Positionen) und mode: "watchlist" (10 Slots).
 *
 * Ressource in HA registrieren:
 *   URL: /investment_agent/investment-agent-card.js
 *   Typ: JavaScript-Modul
 */

class InvestmentAgentPortfolioCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = { mode: "portfolio", title: "Meine Positionen", hide_hold_default: false };
    this._filter = "ALL";
    this._showHold = true;
    this._lastSig = "";
  }

  setConfig(config) {
    this._config = {
      mode: config.mode || "portfolio",
      title:
        config.title ||
        (config.mode === "watchlist"
          ? "Watchlist (10 Echtzeit-Slots)"
          : "Meine Positionen (Live & Verlauf)"),
      hide_hold_default: Boolean(config.hide_hold_default),
    };
    this._showHold = !this._config.hide_hold_default;
    this._render();
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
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
    const prefix =
      this._config.mode === "watchlist" ? "sensor.inv_watch_" : "sensor.inv_wert_";
    const parts = [this._filter, String(this._showHold)];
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

  _copyIsin(event, text) {
    event.stopPropagation();
    if (!text || text === "ISIN nicht bestätigt") return;
    const btn = event.currentTarget;
    const orig = btn.textContent;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).catch(() => {});
    }
    btn.textContent = "✓ Kopiert";
    setTimeout(() => {
      btn.textContent = orig;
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

  _buildSparklineSvg(points, fallbackColor) {
    if (!Array.isArray(points) || points.length < 2) {
      return `<div class="spark-empty">Verlauf wird aufgezeichnet …</div>`;
    }
    const nums = points.map(Number).filter((n) => !Number.isNaN(n));
    if (nums.length < 2) {
      return `<div class="spark-empty">Verlauf wird aufgezeichnet …</div>`;
    }
    const min = Math.min(...nums);
    const max = Math.max(...nums);
    const span = max - min || 1;
    const w = 180;
    const h = 42;
    const pad = 3;
    const coords = nums.map((v, i) => {
      const x = pad + (i / (nums.length - 1)) * (w - pad * 2);
      const y = h - pad - ((v - min) / span) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const up = nums[nums.length - 1] >= nums[0];
    const stroke = fallbackColor || (up ? "var(--success-color, #22c55e)" : "var(--error-color, #ef4444)");
    return `
      <svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="30-Tage-Verlauf">
        <polyline fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="${coords.join(" ")}" />
      </svg>
      <div class="spark-range">
        <span>30T Tief: ${this._fmtEur(min, min < 1 ? 4 : 2)}</span>
        <span>Hoch: ${this._fmtEur(max, max < 1 ? 4 : 2)}</span>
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
      default:
        return { label: cat === "BEOBACHTEN" ? "Beobachten" : "Halten", cls: "b-muted" };
    }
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
    // Sortierung nach V16.38-Dringlichkeit (Priorität aufsteigend, dann Wert absteigend)
    list.sort((a, b) => (a.prioritaet || 50) - (b.prioritaet || 50) || b.wert - a.wert);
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

  _renderPortfolio() {
    const all = this._getActivePositions();
    const filtered = all.filter((p) => {
      if (this._filter === "ACTION" && p.kategorie === "HALTEN") return false;
      if (this._filter === "ING" && p.plattform !== "ING") return false;
      if (this._filter === "BISON" && p.plattform !== "BISON") return false;
      if (!this._showHold && p.kategorie === "HALTEN") return false;
      return true;
    });

    const holdCount = all.filter((p) => p.kategorie === "HALTEN").length;

    const cardsHtml = filtered.length
      ? filtered
          .map((p) => {
            const badge = this._badgeMeta(p.kategorie);
            const dayCls =
              p.tagesaenderung_prozent > 0
                ? "pos"
                : p.tagesaenderung_prozent < 0
                ? "neg"
                : "muted";
            const isinHtml =
              p.isin && p.isin !== "ISIN nicht bestätigt"
                ? `<button class="isin-btn" data-copy="${p.isin}" title="ISIN/Ticker kopieren">${p.isin} 📋</button>`
                : `<span class="isin-missing">ISIN offen</span>`;
            const kursDigits = Number(p.kurs_eur) < 1 ? 4 : 2;
            const mengeFmt = Number(p.menge).toLocaleString("de-DE", {
              maximumFractionDigits: 4,
            });

            return `
              <div class="tile" data-entity="${p.entityId}">
                <div class="tile-top">
                  <div class="tile-title-wrap">
                    <div class="tile-name">${p.name}</div>
                    <div class="tile-sub">${p.plattform} · ${p.symbol || "—"} · ${isinHtml}</div>
                  </div>
                  <span class="badge ${badge.cls}">${p.aktion_label || badge.label}</span>
                </div>

                <div class="tile-metrics">
                  <div>
                    <div class="metric-label">Positionswert</div>
                    <div class="metric-val">${this._fmtEur(p.wert)}</div>
                    <div class="metric-sub">${p.depot_anteil_prozent || 0} % Depot</div>
                  </div>
                  <div>
                    <div class="metric-label">Stück × Kurs</div>
                    <div class="metric-val-sm">${mengeFmt} × ${this._fmtEur(p.kurs_eur, kursDigits)}</div>
                    <div class="metric-sub ${dayCls}">Heute: ${this._fmtPct(p.tagesaenderung_prozent)}</div>
                  </div>
                </div>

                <div class="spark-wrap">
                  ${this._buildSparklineSvg(p.sparkline_30d)}
                </div>

                <div class="tile-footer">
                  <span class="source">${p.live ? "● Live" : "○ Snapshot"} · ${p.quelle || ""}</span>
                  ${
                    p.kursEntityId
                      ? `<button class="mini-btn" data-more="${p.kursEntityId}">Kurs-Chart</button>`
                      : ""
                  }
                </div>
              </div>
            `;
          })
          .join("")
      : `<div class="empty">Keine aktiven Positionen für diesen Filter. Komplett verkaufte Titel (Menge = 0) werden automatisch ausgeblendet.</div>`;

    return `
      <div class="header">
        <div>
          <div class="title">${this._config.title}</div>
          <div class="subtitle">${all.length} aktive Positionen · Klick öffnet HA-Verlaufschart</div>
        </div>
        <div class="filters">
          <button class="chip ${this._filter === "ALL" ? "active" : ""}" data-filter="ALL">Alle (${all.length})</button>
          <button class="chip ${this._filter === "ACTION" ? "active" : ""}" data-filter="ACTION">Prüfen/Risiko</button>
          <button class="chip ${this._filter === "ING" ? "active" : ""}" data-filter="ING">ING</button>
          <button class="chip ${this._filter === "BISON" ? "active" : ""}" data-filter="BISON">BISON</button>
          <button class="chip ${!this._showHold ? "active" : ""}" data-toggle-hold="1">${this._showHold ? `Halten ausblenden (${holdCount})` : `Halten anzeigen (${holdCount})`}</button>
        </div>
      </div>
      <div class="grid">${cardsHtml}</div>
    `;
  }

  _renderWatchlist() {
    const slots = this._getWatchlistSlots();
    const activeCount = slots.filter((s) => s.aktiv).length;

    const cardsHtml = slots
      .map((s) => {
        if (!s.aktiv) {
          return `
            <div class="tile tile-free">
              <div class="tile-top">
                <div class="tile-name muted">Slot ${s.slot} · Frei</div>
                <span class="badge b-muted">Unbelegt</span>
              </div>
              <div class="empty-slot">Belegbar über Dienst <code>investment_agent.set_watchlist_slot</code></div>
            </div>
          `;
        }
        const badge = this._badgeMeta(s.kategorie);
        const dayCls =
          s.tagesaenderung_prozent > 0
            ? "pos"
            : s.tagesaenderung_prozent < 0
            ? "neg"
            : "muted";
        const isinHtml =
          s.isin && s.isin !== "ISIN nicht bestätigt"
            ? `<button class="isin-btn" data-copy="${s.isin}">${s.isin} 📋</button>`
            : `<span class="isin-missing">ISIN offen</span>`;

        return `
          <div class="tile" data-entity="${s.entityId || ""}">
            <div class="tile-top">
              <div class="tile-title-wrap">
                <div class="tile-name"><span class="slot-tag">#${s.slot}</span> ${s.name}</div>
                <div class="tile-sub">${s.symbol} · ${isinHtml}</div>
              </div>
              <span class="badge ${badge.cls}">${badge.label}</span>
            </div>

            <div class="tile-metrics">
              <div>
                <div class="metric-label">Kurs (EUR)</div>
                <div class="metric-val">${this._fmtEur(s.kurs_eur ?? s.state)}</div>
              </div>
              <div>
                <div class="metric-label">Tagesänderung</div>
                <div class="metric-val-sm ${dayCls}">${this._fmtPct(s.tagesaenderung_prozent)}</div>
              </div>
            </div>

            <div class="spark-wrap">
              ${this._buildSparklineSvg(s.sparkline_30d)}
            </div>

            ${s.bedingung ? `<div class="note">${s.bedingung}</div>` : ""}
          </div>
        `;
      })
      .join("");

    return `
      <div class="header">
        <div>
          <div class="title">${this._config.title}</div>
          <div class="subtitle">${activeCount} von 10 Slots aktiv · Jeder Titel schreibt eigene HA-Historie mit</div>
        </div>
      </div>
      <div class="grid">${cardsHtml || '<div class="empty">Noch keine Watchlist-Slots geladen.</div>'}</div>
    `;
  }

  _render() {
    if (!this.shadowRoot) return;
    const body =
      this._config.mode === "watchlist"
        ? this._renderWatchlist()
        : this._renderPortfolio();

    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        ha-card { padding: 14px; }
        .header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; }
        .title { font-size: 16px; font-weight: 600; color: var(--primary-text-color); }
        .subtitle { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
        .filters { display: flex; flex-wrap: wrap; gap: 6px; }
        .chip {
          border: 1px solid var(--divider-color);
          background: transparent;
          color: var(--primary-text-color);
          border-radius: 999px;
          padding: 4px 10px;
          font-size: 12px;
          cursor: pointer;
        }
        .chip.active {
          background: var(--primary-color);
          color: var(--text-primary-color, #fff);
          border-color: var(--primary-color);
        }
        .grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
          gap: 10px;
        }
        .tile {
          background: var(--secondary-background-color, rgba(127,127,127,0.06));
          border: 1px solid var(--divider-color);
          border-radius: 12px;
          padding: 12px;
          cursor: pointer;
          transition: border-color 0.15s ease;
          display: flex;
          flex-direction: column;
          gap: 8px;
        }
        .tile:hover { border-color: var(--primary-color); }
        .tile-free { opacity: 0.72; cursor: default; border-style: dashed; }
        .tile-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
        .tile-title-wrap { min-width: 0; }
        .tile-name { font-size: 14px; font-weight: 600; color: var(--primary-text-color); }
        .tile-sub { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
        .slot-tag { font-family: monospace; opacity: 0.75; }
        .badge {
          font-size: 11px;
          font-weight: 600;
          padding: 2px 8px;
          border-radius: 999px;
          white-space: nowrap;
          border: 1px solid currentColor;
        }
        .b-red { color: var(--error-color, #ef4444); }
        .b-green { color: var(--success-color, #22c55e); }
        .b-amber { color: var(--warning-color, #f59e0b); }
        .b-blue { color: var(--info-color, #3b82f6); }
        .b-muted { color: var(--secondary-text-color); }
        .tile-metrics { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
        .metric-label { font-size: 11px; color: var(--secondary-text-color); }
        .metric-val { font-size: 16px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
        .metric-val-sm { font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
        .metric-sub { font-size: 12px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
        .pos { color: var(--success-color, #22c55e); }
        .neg { color: var(--error-color, #ef4444); }
        .muted { color: var(--secondary-text-color); }
        .spark-wrap { margin-top: 2px; }
        .spark { width: 100%; height: 42px; display: block; }
        .spark-range { display: flex; justify-content: space-between; font-size: 11px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
        .spark-empty { font-size: 11px; color: var(--secondary-text-color); padding: 10px 0; text-align: center; }
        .tile-footer { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding-top: 6px; border-top: 1px solid var(--divider-color); }
        .source { font-size: 11px; color: var(--secondary-text-color); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .isin-btn, .mini-btn {
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
          color: var(--primary-text-color);
          border-radius: 6px;
          padding: 1px 6px;
          font-size: 11px;
          font-family: monospace;
          cursor: pointer;
        }
        .isin-missing { font-size: 11px; opacity: 0.7; }
        .note { font-size: 11px; color: var(--secondary-text-color); border-top: 1px solid var(--divider-color); padding-top: 6px; }
        .empty, .empty-slot { font-size: 12px; color: var(--secondary-text-color); padding: 12px 4px; }
      </style>
      <ha-card>${body}</ha-card>
    `;

    // Event Listener binden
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
      btn.addEventListener("click", (e) => this._copyIsin(e, btn.getAttribute("data-copy")));
    });
    this.shadowRoot.querySelectorAll("[data-more]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._openMoreInfo(btn.getAttribute("data-more"));
      });
    });
    this.shadowRoot.querySelectorAll(".tile[data-entity]").forEach((tile) => {
      tile.addEventListener("click", () => {
        this._openMoreInfo(tile.getAttribute("data-entity"));
      });
    });
  }
}

if (!customElements.get("investment-agent-portfolio-card")) {
  customElements.define("investment-agent-portfolio-card", InvestmentAgentPortfolioCard);
}
