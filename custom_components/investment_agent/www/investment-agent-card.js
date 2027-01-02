/**
 * Investment-Agent V16.38 – Moderne Broker-UI für Home Assistant (v1.2.0)
 *
 * Neu in v1.2.0:
 * - Zeitraum-Umschalter (1H · 1T · 1W · 1M · 1J) direkt in Portfolio & Watchlist
 *   inkl. echter Start-/End-Zeitachse und Zeitraum-% an jedem Chart!
 * - Oben im Overview: Klare Top-Zusammenfassung aller Kauf-/Verkaufsempfehlungen
 *   und Prüfhinweise sortiert nach Wichtigkeit in Prozent (0–100 %) mit Balken.
 * - Direkter „↻ Kurse aktualisieren“-Button in der Übersicht.
 */

const CARD_VERSION = "v2.1.0";

const TF_LABELS = {
  "1h": "1 Std.",
  "1d": "1 Tag",
  "1w": "1 Woche",
  "1m": "1 Monat",
  "1y": "1 Jahr",
};

const SCHEDULE_LABELS = {
  manual: "Nur manuell",
  market_hourly: "Börsenzeiten stündlich (:15)",
  every_4h: "Alle 4 Std. (:15)",
  twice_daily: "2× täglich (09:15 & 16:15)",
  daily: "1× täglich (16:15)",
};

class InvestmentAgentPortfolioCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      mode: "portfolio",
      title: "",
      hide_hold_default: false,
      view: "cards",
      chat_url: "",
    };
    this._filter = "ALL";
    this._ovFilter = "ALL";
    this._newsOpen = false;
    this._newsTab = "ALL";
    this._privacyMode = this._readPrivacyFlag();
    this._showHold = true;
    this._view = "cards";
    this._search = "";
    this._sort = "prio";
    this._range = "1m";
    this._loadingRange = false;
    this._seriesCache = {};
    this._refreshing = false;
    this._lastSig = "";
    this._ageTimer = null;
    this._onPrivacyEvt = () => {
      const next = this._readPrivacyFlag();
      if (next !== this._privacyMode) {
        this._privacyMode = next;
        this._render();
      }
    };
  }

  _readPrivacyFlag() {
    try {
      return window.localStorage.getItem("inv_agent_privacy") === "1";
    } catch (_e) {
      return false;
    }
  }

  _togglePrivacyMode(e) {
    if (e) e.stopPropagation();
    this._privacyMode = !this._privacyMode;
    try {
      window.localStorage.setItem("inv_agent_privacy", this._privacyMode ? "1" : "0");
    } catch (_e) {
      // ignore storage errors
    }
    window.dispatchEvent(new CustomEvent("inv-agent-privacy-change"));
    this._render();
  }

  connectedCallback() {
    window.addEventListener("inv-agent-privacy-change", this._onPrivacyEvt);
    if (this._config.mode === "overview" && !this._ageTimer) {
      this._ageTimer = setInterval(() => {
        if (this._config.mode === "overview" && this._hass) {
          this._render();
        }
      }, 30000);
    }
  }

  disconnectedCallback() {
    window.removeEventListener("inv-agent-privacy-change", this._onPrivacyEvt);
    if (this._ageTimer) {
      clearInterval(this._ageTimer);
      this._ageTimer = null;
    }
  }

  setConfig(config) {
    this._config = {
      mode: config.mode || "portfolio",
      title: config.title || "",
      hide_hold_default: Boolean(config.hide_hold_default),
      view: config.view || "cards",
      chat_url: config.chat_url || "",
    };
    this._showHold = !this._config.hide_hold_default;
    this._view = this._config.view;
    if (this._config.mode === "overview" && !this._ageTimer) {
      this._ageTimer = setInterval(() => {
        if (this._config.mode === "overview" && this._hass) {
          this._render();
        }
      }, 30000);
    }
    this._render();
  }

  getCardSize() {
    return this._config.mode === "overview" ? 7 : 8;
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
    const parts = [
      mode,
      this._filter,
      this._ovFilter,
      String(this._newsOpen),
      this._newsTab,
      String(this._privacyMode),
      String(this._showHold),
      this._view,
      this._search,
      this._sort,
      this._range,
      String(this._loadingRange),
      String(this._refreshing),
    ];
    if (mode === "overview") {
      for (const k of [
        "sensor.investment_agent_handlungsbedarf",
        "sensor.investment_agent_depot_gesamt",
        "sensor.investment_agent_depot_ing",
        "sensor.investment_agent_depot_bison",
        "sensor.investment_agent_watchlist",
        "sensor.investment_agent_ki_status",
        "sensor.investment_agent_markt_news",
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

  async _selectRange(tf) {
    if (this._range === tf && this._seriesCache[tf]) return;
    this._range = tf;
    if (tf === "1m" && !this._seriesCache["1m"]) {
      // 1M ist sofort aus den Sensor-Attributen da – trotzdem optional Zeitstempel laden
      this._render();
      this._loadRangeFromApi(tf);
      return;
    }
    if (this._seriesCache[tf]) {
      this._render();
      return;
    }
    await this._loadRangeFromApi(tf);
  }

  async _loadRangeFromApi(tf) {
    if (!this._hass || !this._hass.callApi) return;
    this._loadingRange = true;
    this._render();
    try {
      const mode = this._config.mode === "watchlist" ? "watchlist" : "portfolio";
      const resp = await this._hass.callApi(
        "GET",
        `investment_agent/charts?range=${encodeURIComponent(tf)}&mode=${mode}`
      );
      if (resp && resp.series) {
        this._seriesCache[tf] = resp.series;
      }
    } catch (_err) {
      // Fallback bleibt auf Sensor-Sparkline
    } finally {
      this._loadingRange = false;
      this._render();
    }
  }

  async _triggerRefresh(event) {
    event.stopPropagation();
    if (!this._hass || this._refreshing) return;
    this._refreshing = true;
    this._render();
    try {
      await this._hass.callService("investment_agent", "refresh_now", {});
      this._seriesCache = {};
    } catch (_err) {
      // ignorieren
    } finally {
      setTimeout(() => {
        this._refreshing = false;
        this._render();
      }, 1500);
    }
  }

  async _triggerAiReview(event) {
    event.stopPropagation();
    if (!this._hass) return;
    const ki = this._hass.states["sensor.investment_agent_ki_status"];
    if (ki && ki.attributes && ki.attributes.running) return;
    try {
      await this._hass.callService("investment_agent", "run_ai_review", { mode: "full" });
    } catch (_err) {
      // ignorieren
    }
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

  _fmtSignedEur(val, digits = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const n = Number(val);
    return (
      (n > 0 ? "+" : "") +
      n.toLocaleString("de-DE", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      }) +
      " €"
    );
  }

  _fmtPrivEur(val, digits = 2) {
    if (this._privacyMode) return "•••• €";
    return this._fmtEur(val, digits);
  }

  _fmtPrivSignedEur(val, digits = 2) {
    if (this._privacyMode) {
      if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
      const n = Number(val);
      return (n > 0 ? "+" : n < 0 ? "−" : "") + "•••• €";
    }
    return this._fmtSignedEur(val, digits);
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

  _fmtAxisDate(unixSec, tf) {
    if (!unixSec) return "";
    const d = new Date(Number(unixSec) * 1000);
    if (Number.isNaN(d.getTime())) return "";
    if (tf === "1h" || tf === "1d") {
      return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    }
    if (tf === "1w") {
      return d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
    }
    if (tf === "1y") {
      return d.toLocaleDateString("de-DE", { month: "short", year: "2-digit" });
    }
    return d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  }

  _fmtElapsed(isoStr) {
    if (!isoStr) return "noch nie";
    const ts = new Date(isoStr).getTime();
    if (Number.isNaN(ts)) return "unbekannt";
    const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diffSec < 60) return "gerade eben";
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `vor ${mins} Min.`;
    const hrs = Math.floor(mins / 60);
    const remMin = mins % 60;
    if (hrs < 24) return remMin > 0 ? `vor ${hrs} Std. ${remMin} Min.` : `vor ${hrs} Std.`;
    const days = Math.floor(hrs / 24);
    return `vor ${days} Tag${days === 1 ? "" : "en"}`;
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

  _getSeriesForItem(item) {
    const tf = this._range;
    const cachedMap = this._seriesCache[tf];
    if (cachedMap && item.symbol && cachedMap[item.symbol]) {
      const s = cachedMap[item.symbol];
      if (Array.isArray(s.points) && s.points.length >= 2) {
        return {
          values: s.points.map((pt) => Number(pt.v)),
          startTs: s.start_ts,
          endTs: s.end_ts,
          changePct: s.change_pct,
          tf,
        };
      }
    }
    // Fallback auf 30T-Sparkline aus Sensor-Attributen
    const vals = Array.isArray(item.sparkline_30d) ? item.sparkline_30d.map(Number) : [];
    let changePct = item.monatsaenderung_prozent ?? null;
    if (changePct === null && vals.length >= 2 && vals[0] > 0) {
      changePct = ((vals[vals.length - 1] - vals[0]) / vals[0]) * 100;
    }
    return {
      values: vals,
      startTs: item.sparkline_30d_start || null,
      endTs: item.sparkline_30d_end || null,
      changePct,
      tf: tf === "1m" ? "1m" : (this._loadingRange ? tf : "1m"),
    };
  }

  _buildAreaChartSvg(seriesObj, uid, compact = false, overrideColor = null) {
    const nums = (seriesObj.values || []).filter((n) => !Number.isNaN(n) && n > 0);
    const tfLabel = TF_LABELS[seriesObj.tf] || "1 Monat";

    if (nums.length < 2) {
      if (compact) return `<span class="muted" style="font-size:11px">—</span>`;
      return `<div class="chart-empty">${this._loadingRange ? `Lade ${tfLabel} …` : `Keine ${tfLabel}-Daten`}</div>`;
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
    const color = overrideColor || (up ? "#22c55e" : "#ef4444");
    const startY = pts[0][1].toFixed(1);
    const endX = pts[pts.length - 1][0].toFixed(1);
    const endY = pts[pts.length - 1][1].toFixed(1);
    const gradId = `g_${uid.replace(/[^a-zA-Z0-9]/g, "")}_${seriesObj.tf}`;

    if (compact) {
      return `
        <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" style="display:block">
          <defs>
            <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="${color}" stop-opacity="0.30"/>
              <stop offset="100%" stop-color="${color}" stop-opacity="0.0"/>
            </linearGradient>
          </defs>
          <path d="${areaPath}" fill="url(#${gradId})" />
          <path d="${linePath}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      `;
    }

    const digits = min < 1 ? 4 : 2;
    const pct = seriesObj.changePct !== null && seriesObj.changePct !== undefined
      ? seriesObj.changePct
      : (first > 0 ? ((last - first) / first) * 100 : null);
    const startStr = this._fmtAxisDate(seriesObj.startTs, seriesObj.tf) || `Beginn (${tfLabel})`;
    const endStr = this._fmtAxisDate(seriesObj.endTs, seriesObj.tf) || "Aktuell";

    return `
      <div class="chart-top-meta">
        <span class="tf-pill">${tfLabel}</span>
        <span class="${(pct ?? (up ? 1 : -1)) >= 0 ? "pos" : "neg"} strong">${pct !== null ? this._fmtPct(pct) : "—"}</span>
      </div>
      <svg class="area-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="Verlauf ${tfLabel}">
        <defs>
          <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${color}" stop-opacity="0.32"/>
            <stop offset="100%" stop-color="${color}" stop-opacity="0.03"/>
          </linearGradient>
        </defs>
        <line x1="${padX}" y1="${startY}" x2="${w - padX}" y2="${startY}" stroke="currentColor" stroke-opacity="0.16" stroke-dasharray="3 3" stroke-width="1" />
        <path d="${areaPath}" fill="url(#${gradId})" />
        <path d="${linePath}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="${endX}" cy="${endY}" r="3" fill="${color}" />
      </svg>
      <div class="chart-axis">
        <span>${startStr}</span>
        <span class="muted">${this._fmtEur(min, digits)} – ${this._fmtEur(max, digits)}</span>
        <span>${endStr}</span>
      </div>
    `;
  }

  _badgeMeta(cat) {
    switch (cat) {
      case "VERKAUFEN":
        return { label: "VERKAUFEN", cls: "b-red" };
      case "TEILVERKAUFEN":
        return { label: "TEILVERKAUF", cls: "b-amber" };
      case "KAUFEN":
        return { label: "KAUFEN", cls: "b-green" };
      case "LIMIT_KAUF":
      case "LIMIT-KAUF":
        return { label: "LIMIT-KAUF", cls: "b-green" };
      case "NACHKAUFEN":
        return { label: "NACHKAUFEN", cls: "b-green" };
      case "VERKAUF_PRUEFEN":
        return { label: "Verkauf prüfen", cls: "b-amber" };
      case "KAUF_PRUEFEN":
        return { label: "Kauf prüfen", cls: "b-blue" };
      case "RISIKO_HALTEN":
        return { label: "Risiko-Halten", cls: "b-amber" };
      case "RESTWERT_HALTEN":
        return { label: "Restwertregel", cls: "b-muted" };
      case "ABWARTEN":
        return { label: "Abwarten", cls: "b-muted" };
      case "BEOBACHTEN":
        return { label: "Beobachten", cls: "b-muted" };
      default:
        return { label: "Halten", cls: "b-muted" };
    }
  }

  _renderV1640Chips(item) {
    const chips = [];
    if (item._limitChipHtml) {
      chips.push(item._limitChipHtml);
    }
    if (item.strategie) {
      chips.push(`<span class="v40-chip v40-strat">${item.strategie}</span>`);
    }
    if (item.koenigs_score !== null && item.koenigs_score !== undefined) {
      chips.push(`<span class="v40-chip" title="Unternehmensqualität (Königsanalyse 0–100)">Qualität <strong>${item.koenigs_score}</strong>/100</span>`);
    }
    if (item.kernscore_80 !== null && item.kernscore_80 !== undefined) {
      const norm = item.kernscore_100 ?? Math.round((Number(item.kernscore_80) / 80) * 100);
      chips.push(`<span class="v40-chip" title="80er-Kernscore (auf 100 normiert)">Kern <strong>${item.kernscore_80}/80</strong> (${norm})</span>`);
    }
    if (item.datenabdeckung_prozent !== null && item.datenabdeckung_prozent !== undefined) {
      chips.push(`<span class="v40-chip" title="Belastbarkeit / Datenabdeckung der Bewertung">Daten ${item.datenabdeckung_prozent} %</span>`);
    }
    const sz = item.sizing;
    if (sz && sz.stueck > 0) {
      chips.push(
        `<span class="v40-chip" title="Dynamische ING-Positionsgröße nach V16.40">ING: <strong>${sz.stueck} Stk.</strong> (${this._fmtEur(sz.kurswert_eur, 0)} · ${Number(sz.roundtrip_kosten_prozent || 0).toFixed(1)} % Geb.)</span>`
      );
    }
    if (item.stop_eur && item.ziel_realistisch_eur) {
      chips.push(
        `<span class="v40-chip">Stopp ${this._fmtEur(item.stop_eur)} → Ziel ${this._fmtEur(item.ziel_realistisch_eur)}</span>`
      );
    }
    if (item.crv_realistisch !== null && item.crv_realistisch !== undefined) {
      const crvParts = [
        item.crv_konservativ != null ? Number(item.crv_konservativ).toFixed(1) : null,
        `<strong>${Number(item.crv_realistisch).toFixed(2)}:1</strong>`,
        item.crv_optimistisch != null ? Number(item.crv_optimistisch).toFixed(1) : null,
      ].filter(Boolean);
      const crvCls = Number(item.crv_realistisch) >= 2.0 ? "v40-crv-ok" : "v40-crv-low";
      chips.push(
        `<span class="v40-chip ${crvCls}" title="CRV-Stresstest (Konservativ / Realistisch / Optimistisch inkl. 0,5 % Spread-Reserve)">CRV ${crvParts.join(" / ")}</span>`
      );
    }
    if (item.gueltig_bis) {
      chips.push(`<span class="v40-chip">Gültig bis ${item.gueltig_bis}</span>`);
    }
    let html = chips.length ? `<div class="v40-chips">${chips.join("")}</div>` : "";
    if (item.smart_money_hinweis) {
      html += `<div class="v40-sm">Smart Money: ${item.smart_money_hinweis}</div>`;
    }
    return html;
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

  _getLiveEurPrice(item) {
    const states = this._hass?.states;
    const slug = this._slug(item?.name || "");
    const tryNum = (v) => {
      const n = Number(v);
      return Number.isFinite(n) && n > 0 ? n : null;
    };
    if (states && slug) {
      const wl = states[`sensor.inv_watch_${slug}`];
      if (wl && wl.state !== "unavailable" && wl.state !== "unknown") {
        const p = tryNum(wl.attributes?.kurs_eur) ?? tryNum(wl.state);
        if (p) return p;
      }
      const kurs = states[`sensor.inv_kurs_${slug}`];
      if (kurs && kurs.state !== "unavailable" && kurs.state !== "unknown") {
        const p = tryNum(kurs.state);
        if (p) return p;
      }
      const wert = states[`sensor.inv_wert_${slug}`];
      if (wert) {
        const p = tryNum(wert.attributes?.kurs_eur);
        if (p) return p;
      }
    }
    const sym = String(item?.symbol || "").trim().toUpperCase();
    if (states && sym) {
      for (const [eid, st] of Object.entries(states)) {
        if (!eid.startsWith("sensor.inv_watch_") && !eid.startsWith("sensor.inv_wert_")) continue;
        if (String(st.attributes?.symbol || "").trim().toUpperCase() !== sym) continue;
        const p = tryNum(st.attributes?.kurs_eur) ?? (eid.startsWith("sensor.inv_watch_") ? tryNum(st.state) : null);
        if (p) return p;
      }
    }
    return tryNum(item?.kurs_eur);
  }

  _evalBuyLimitStatus(item, liveEurInput = null) {
    const liveEur =
      Number.isFinite(Number(liveEurInput)) && Number(liveEurInput) > 0
        ? Number(liveEurInput)
        : this._getLiveEurPrice(item);
    const limitEur = Number(item?.limit_eur || item?.einstieg_eur || 0);
    const stopEur = Number(item?.stop_eur || 0);
    const zielEur = Number(item?.ziel_realistisch_eur || item?.ziel_eur || 0);
    const gueltigBis = String(item?.gueltig_bis || "").trim();

    let isExpired = false;
    if (/^\d{4}-\d{2}-\d{2}$/.test(gueltigBis)) {
      const now = new Date();
      const todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
      isExpired = todayIso > gueltigBis;
    }

    const isStopBroken = Boolean(liveEur && stopEur > 0 && liveEur <= stopEur);
    const diffPct = liveEur && limitEur > 0 ? ((liveEur - limitEur) / limitEur) * 100 : null;
    const isOverLimit = diffPct !== null && diffPct > 0.2;
    const isRunaway =
      isOverLimit && (diffPct > 5.0 || (zielEur > 0 && liveEur >= zielEur * 0.95));

    const pDigits = (v) => (v < 1 ? 4 : 2);
    const fmtDiff = (d) => `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1).replace(".", ",")} %`;

    if (isExpired) {
      return {
        status: "EXPIRED",
        canBuyNow: false,
        dimmed: true,
        liveEur,
        limitEur,
        diffPct,
        chipHtml: `<span class="v40-chip v40-lim-bad">⌛ Signal abgelaufen (${this._escHtml(gueltigBis)}) – nicht mehr gültig</span>`,
      };
    }
    if (isStopBroken) {
      return {
        status: "STOP_BROKEN",
        canBuyNow: false,
        dimmed: true,
        liveEur,
        limitEur,
        diffPct,
        chipHtml: `<span class="v40-chip v40-lim-bad">⛔ Aktuell <strong>${this._fmtEur(liveEur, pDigits(liveEur))}</strong> ≤ Stopp ${this._fmtEur(stopEur, pDigits(stopEur))} – nicht kaufen</span>`,
      };
    }
    if (isRunaway) {
      return {
        status: "RUNAWAY",
        canBuyNow: false,
        dimmed: true,
        liveEur,
        limitEur,
        diffPct,
        chipHtml: `<span class="v40-chip v40-lim-bad">🚫 Aktuell <strong>${this._fmtEur(liveEur, pDigits(liveEur))}</strong> (${fmtDiff(diffPct)} über Limit ${this._fmtEur(limitEur, pDigits(limitEur))}) – nicht mehr empfehlenswert</span>`,
      };
    }
    if (isOverLimit) {
      return {
        status: "OVER_LIMIT",
        canBuyNow: false,
        dimmed: false,
        liveEur,
        limitEur,
        diffPct,
        chipHtml: `<span class="v40-chip v40-lim-wait">⏸️ Aktuell <strong>${this._fmtEur(liveEur, pDigits(liveEur))}</strong> → Limit ${this._fmtEur(limitEur, pDigits(limitEur))} (${fmtDiff(diffPct)} zu hoch – nicht teurer kaufen)</span>`,
      };
    }
    if (liveEur && limitEur > 0) {
      return {
        status: "IN_LIMIT",
        canBuyNow: true,
        dimmed: false,
        liveEur,
        limitEur,
        diffPct,
        chipHtml: `<span class="v40-chip v40-lim-ok">✅ Aktuell <strong>${this._fmtEur(liveEur, pDigits(liveEur))}</strong> ≤ Limit ${this._fmtEur(limitEur, pDigits(limitEur))} (${fmtDiff(diffPct)}) – im Kaufbereich</span>`,
      };
    }
    return {
      status: "OPEN",
      canBuyNow: true,
      dimmed: false,
      liveEur,
      limitEur,
      diffPct,
      chipHtml: liveEur
        ? `<span class="v40-chip">Aktuell <strong>${this._fmtEur(liveEur, pDigits(liveEur))}</strong></span>`
        : "",
    };
  }

  _buildRankedRecommendations(attrs) {
    const items = [];
    const vk = attrs.verkaufen || [];
    const kf = attrs.kaufen || [];
    const vp = attrs.verkauf_pruefen || [];
    const kp = attrs.kauf_pruefen || [];
    const wn = attrs.warnungen || [];

    vk.forEach((i) =>
      items.push({
        ...i,
        side: "SELL",
        order: true,
        badge: i.handlung === "TEILVERKAUFEN" ? "TEILVERKAUF (ORDER)" : "VERKAUFEN (ORDER)",
        badgeCls: "b-red",
        barColor: "#ef4444",
        accentCls: "accent-red",
        signalCls: "signal-sell-pulse",
        wichtigkeit: Number(i.wichtigkeit_prozent ?? 96),
        name: i.name,
        isin: i.isin,
        entityId: `sensor.inv_wert_${this._slug(i.name)}`,
        rightTop: i.limit_eur ? `Limit ${this._fmtEur(i.limit_eur)}` : this._fmtEur(i.wert_eur),
        rightSub: i.menge ? `${i.menge} Stk.` : "Freigegeben",
        text: i.begruendung || "Freigegebene Verkaufsempfehlung nach V16.40.",
      })
    );

    kf.forEach((i) => {
      const slug = this._slug(i.name);
      const posEnt = `sensor.inv_wert_${slug}`;
      const isExistingPos = i.handlung === "NACHKAUFEN" || Boolean(this._hass?.states?.[posEnt]);
      const st = this._evalBuyLimitStatus(i);
      const lim = st.limitEur || 0;
      const baseImp = Number(i.wichtigkeit_prozent ?? 92);

      let badge = i.handlung === "LIMIT-KAUF" ? "LIMIT-KAUF (V16.40)" : i.handlung === "NACHKAUFEN" ? "NACHKAUF (V16.40)" : "KAUFEN (V16.40)";
      let badgeCls = "b-cyan";
      let barColor = "#06b6d4";
      let accentCls = "accent-cyan";
      let signalCls = "signal-buy-blink";
      let wichtigkeit = baseImp;

      if (st.status === "EXPIRED") {
        badge = "ABGELAUFEN";
        badgeCls = "b-muted";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 30);
      } else if (st.status === "STOP_BROKEN") {
        badge = "NICHT KAUFEN (STOPP)";
        badgeCls = "b-red";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 30);
      } else if (st.status === "RUNAWAY") {
        badge = "NICHT KAUFEN (ÜBER LIMIT)";
        badgeCls = "b-muted";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 35);
      } else if (st.status === "OVER_LIMIT") {
        badge = "ÜBER LIMIT (WARTEN)";
        badgeCls = "b-amber";
        barColor = "#f59e0b";
        accentCls = "accent-amber";
        signalCls = "";
      } else if (st.status === "IN_LIMIT" && i.handlung === "LIMIT-KAUF") {
        badge = "LIMIT ERREICHT (V16.40)";
      }

      const liveStr = st.liveEur ? `Aktuell ${this._fmtEur(st.liveEur, st.liveEur < 1 ? 4 : 2)}` : "";
      const qtyStr = i.menge ? `${i.menge} Stk.` : i.sizing?.stueck ? `${i.sizing.stueck} Stk.` : "";
      const rightTop = lim > 0 ? `Limit ${this._fmtEur(lim, lim < 1 ? 4 : 2)}` : liveStr || this._fmtEur(i.kurs_eur);
      const rightSub = [liveStr && lim > 0 ? liveStr : "", qtyStr].filter(Boolean).join(" · ") || "Freigegeben";

      items.push({
        ...i,
        side: "BUY",
        order: true,
        canBuyNow: st.canBuyNow,
        buyStatus: st.status,
        _limitChipHtml: st.chipHtml,
        badge,
        badgeCls,
        barColor,
        accentCls,
        signalCls,
        wichtigkeit,
        name: i.name,
        isin: i.isin,
        entityId: isExistingPos ? posEnt : `sensor.inv_watch_${slug}`,
        rightTop,
        rightSub,
        text: i.begruendung || "Verifizierte Kaufempfehlung nach V16.40.",
      });
    });

    vp.forEach((i) => {
      const anteil = Number(i.depot_anteil_prozent || 0);
      const fallbackImp = !i.restwertregel
        ? Math.min(88, 64 + Math.min(18, Math.round(anteil * 1.6)))
        : Math.min(60, Math.max(38, 44 + Math.round(anteil * 8)));
      const isStrongSell = i.kategorie === "VERKAUFEN" || i.kategorie === "TEILVERKAUFEN" || i.handlung === "VERKAUFEN" || i.handlung === "TEILVERKAUFEN";
      items.push({
        ...i,
        side: "SELL",
        order: false,
        badge: i.aktion_label || (i.handlung === "TEILVERKAUFEN" ? "Teilverkauf prüfen" : "Verkauf prüfen"),
        badgeCls: isStrongSell ? "b-red" : "b-amber",
        barColor: isStrongSell ? "#ef4444" : "#f59e0b",
        accentCls: isStrongSell ? "accent-red" : "accent-amber",
        signalCls: isStrongSell ? "signal-sell-pulse" : "",
        wichtigkeit: Number(i.wichtigkeit_prozent ?? fallbackImp),
        name: i.name,
        isin: i.isin,
        restwert: Boolean(i.restwertregel),
        entityId: `sensor.inv_wert_${this._slug(i.name)}`,
        rightTop: this._fmtPrivEur(i.wert_eur),
        rightSub: `${anteil} % Depot`,
        text: i.begruendung || "Verkaufs-/Reduktionsprüfung empfohlen.",
      });
    });

    kp.forEach((i, idx) => {
      const isDirectBuy = i.kategorie === "LIMIT_KAUF" || i.kategorie === "KAUFEN" || i.handlung === "LIMIT-KAUF" || i.handlung === "KAUFEN";
      const st = this._evalBuyLimitStatus(i);
      const lim = st.limitEur || 0;
      const baseImp = Number(i.wichtigkeit_prozent ?? Math.max(54, 74 - idx * 6));

      let badge = i.kategorie === "LIMIT_KAUF" || i.handlung === "LIMIT-KAUF" ? "LIMIT-KAUF" : i.kategorie === "KAUFEN" ? "KAUFEN" : "Kauf prüfen";
      let badgeCls = isDirectBuy ? "b-cyan" : "b-blue";
      let barColor = isDirectBuy ? "#06b6d4" : "#3b82f6";
      let accentCls = isDirectBuy ? "accent-cyan" : "accent-blue";
      let signalCls = isDirectBuy && st.canBuyNow ? "signal-buy-blink" : "";
      let wichtigkeit = baseImp;

      if (st.status === "EXPIRED") {
        badge = "ABGELAUFEN";
        badgeCls = "b-muted";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 28);
      } else if (st.status === "STOP_BROKEN") {
        badge = "NICHT KAUFEN (STOPP)";
        badgeCls = "b-red";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 28);
      } else if (st.status === "RUNAWAY") {
        badge = "NICHT KAUFEN (ÜBER LIMIT)";
        badgeCls = "b-muted";
        barColor = "#94a3b8";
        accentCls = "accent-muted rank-dimmed";
        signalCls = "";
        wichtigkeit = Math.min(baseImp, 32);
      } else if (st.status === "OVER_LIMIT" && isDirectBuy) {
        badge = "ÜBER LIMIT (WARTEN)";
        badgeCls = "b-amber";
        barColor = "#f59e0b";
        accentCls = "accent-amber";
        signalCls = "";
      }

      const liveStr = st.liveEur ? `Aktuell ${this._fmtEur(st.liveEur, st.liveEur < 1 ? 4 : 2)}` : "";
      const qtyStr = i.sizing?.stueck ? `${i.sizing.stueck} Stk.` : "";
      const rightTop = lim > 0 ? `Limit ${this._fmtEur(lim, lim < 1 ? 4 : 2)}` : liveStr || this._fmtEur(i.kurs_eur);
      const rightSub = [liveStr && lim > 0 ? liveStr : "", qtyStr].filter(Boolean).join(" · ") || "Kandidat";

      items.push({
        ...i,
        side: "BUY",
        order: false,
        canBuyNow: isDirectBuy && st.canBuyNow,
        buyStatus: st.status,
        _limitChipHtml: st.chipHtml,
        badge,
        badgeCls,
        barColor,
        accentCls,
        signalCls,
        wichtigkeit,
        name: i.name,
        isin: i.isin,
        entityId: `sensor.inv_watch_${this._slug(i.name)}`,
        rightTop,
        rightSub,
        text: i.bedingung || i.begruendung || "Bodenbildung & V16.40-Prüfung abwarten.",
      });
    });

    wn.forEach((i) => {
      const isAddBuy = i.handlung === "NACHKAUFEN" || i.kategorie === "NACHKAUFEN";
      const st = isAddBuy ? this._evalBuyLimitStatus(i) : null;
      const allowBlink = isAddBuy && st?.canBuyNow;
      items.push({
        ...i,
        side: isAddBuy ? "BUY" : "RISK",
        order: false,
        canBuyNow: Boolean(allowBlink),
        buyStatus: st?.status,
        _limitChipHtml: st?.chipHtml || "",
        badge: isAddBuy
          ? st?.status === "RUNAWAY"
            ? "NICHT NACHKAUFEN (ÜBER LIMIT)"
            : st?.status === "OVER_LIMIT"
            ? "ÜBER LIMIT (WARTEN)"
            : "NACHKAUFEN"
          : (i.aktion_label || "Risiko / Restwert"),
        badgeCls: allowBlink ? "b-cyan" : st?.status === "OVER_LIMIT" ? "b-amber" : "b-muted",
        barColor: allowBlink ? "#06b6d4" : st?.status === "OVER_LIMIT" ? "#f59e0b" : "#94a3b8",
        accentCls: allowBlink ? "accent-cyan" : st?.status === "OVER_LIMIT" ? "accent-amber" : "accent-muted",
        signalCls: allowBlink ? "signal-buy-blink" : "",
        wichtigkeit: Number(i.wichtigkeit_prozent ?? (Number(i.wert_eur || 0) > 500 ? 55 : 35)),
        name: i.name,
        isin: i.isin,
        entityId: `sensor.inv_wert_${this._slug(i.name)}`,
        rightTop: this._fmtPrivEur(i.wert_eur),
        rightSub: isAddBuy ? "Nachkauf-Signal" : "Halten (Sonderfall)",
        text: i.begruendung || "",
      });
    });

    items.sort((a, b) => b.wichtigkeit - a.wichtigkeit);
    return items;
  }

  _renderPerfOverviewStrip(gesamtAttrs) {
    const periods = [
      {
        label: "Heute (1T)",
        eur: gesamtAttrs.heute_gv_eur,
        pct: gesamtAttrs.heute_rendite_prozent,
        maxScalePct: 4.0,
      },
      {
        label: "Diese Woche (1W)",
        eur: gesamtAttrs.woche_gv_eur,
        pct: gesamtAttrs.woche_rendite_prozent,
        maxScalePct: 8.0,
      },
      {
        label: "Dieser Monat (1M)",
        eur: gesamtAttrs.monat_gv_eur,
        pct: gesamtAttrs.monat_rendite_prozent,
        maxScalePct: 15.0,
      },
    ];

    const hasAny = periods.some((p) => p.eur !== null && p.eur !== undefined);
    if (!hasAny) return "";

    return `
      <div class="perf-strip" title="Gesamtdepot-Performance über Heute, 1 Woche & 1 Monat">
        ${periods
          .map((p) => {
            const hasVal = p.eur !== null && p.eur !== undefined;
            const eurNum = hasVal ? Number(p.eur) : 0;
            const pctNum = p.pct !== null && p.pct !== undefined ? Number(p.pct) : 0;
            const cls = !hasVal ? "perf-flat" : eurNum > 0 ? "perf-pos" : eurNum < 0 ? "perf-neg" : "perf-flat";
            const fillPct = hasVal ? Math.min(50, Math.max(4, Math.round((Math.abs(pctNum) / p.maxScalePct) * 50))) : 0;
            const barStyle =
              eurNum >= 0
                ? `left: 50%; width: ${fillPct}%;`
                : `right: 50%; width: ${fillPct}%;`;
            return `
              <div class="perf-card ${cls}">
                <div class="perf-head">
                  <span class="perf-lbl">${p.label}</span>
                  <span class="perf-pct">${hasVal ? this._fmtPct(p.pct) : "—"}</span>
                </div>
                <div class="perf-eur">${hasVal ? this._fmtPrivSignedEur(p.eur) : "—"}</div>
                <div class="perf-bar-track" aria-hidden="true">
                  <div class="perf-bar-mid"></div>
                  ${hasVal && eurNum !== 0 ? `<div class="perf-bar-fill" style="${barStyle}"></div>` : ""}
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  }

  _renderOverview() {
    const hb = this._hass?.states["sensor.investment_agent_handlungsbedarf"];
    const attrs = (hb && hb.attributes) || {};
    const gesamtSt = this._hass?.states["sensor.investment_agent_depot_gesamt"];
    const ingSt = this._hass?.states["sensor.investment_agent_depot_ing"];
    const bisonSt = this._hass?.states["sensor.investment_agent_depot_bison"];
    const gesamtAttrs = (gesamtSt && gesamtSt.attributes) || {};
    const ingAttrs = (ingSt && ingSt.attributes) || {};
    const bisonAttrs = (bisonSt && bisonSt.attributes) || {};

    const depotTotal = Number(gesamtSt?.state || 0);
    const depotIng = Number(ingSt?.state || 0);
    const depotBison = Number(bisonSt?.state || 0);
    const ingPct = depotTotal > 0 ? Math.round((depotIng / depotTotal) * 100) : 0;
    const bisonPct = depotTotal > 0 ? 100 - ingPct : 0;

    const offenGv = gesamtAttrs.offen_gv_eur;
    const offenPct = gesamtAttrs.offen_rendite_prozent;
    const realisiertGv = Number(gesamtAttrs.realisiert_gv_eur || 0);
    const realisierteCount = Number(gesamtAttrs.realisierte_trades_anzahl || 0);
    const gesamtBilanz = gesamtAttrs.gesamt_bilanz_eur;

    const ingGvPct = ingAttrs.offen_rendite_prozent;
    const bisonGvPct = bisonAttrs.offen_rendite_prozent;

    const vk = attrs.verkaufen || [];
    const kf = attrs.kaufen || [];
    const vp = attrs.verkauf_pruefen || [];
    const kp = attrs.kauf_pruefen || [];
    const limitAlarme = Array.isArray(attrs.limit_alarme) ? attrs.limit_alarme : [];
    const limits = attrs.portfolio_limits || {};
    const over10 = Array.isArray(limits.ueber_10_prozent) ? limits.ueber_10_prozent : [];
    const schluss = attrs.schlussuebersicht || {};
    const liveHits = attrs.live_hits || 0;
    const activeCount = attrs.active_position_count || 0;
    const openMarkets = Number(attrs.open_markets_count ?? gesamtAttrs.open_markets_count ?? 0);

    const allRanked = this._buildRankedRecommendations(attrs);
    const visibleRanked = allRanked.filter((item) => {
      if (this._ovFilter === "SELL") return item.side === "SELL";
      if (this._ovFilter === "BUY") return item.side === "BUY";
      if (this._ovFilter === "TOP") return item.wichtigkeit >= 60;
      return true;
    });

    const actionableBuyCount = allRanked.filter((r) => r.side === "BUY" && r.order && r.canBuyNow).length;
    const waitingLimitCount = allRanked.filter((r) => r.side === "BUY" && r.order && r.buyStatus === "OVER_LIMIT").length;

    const summarySignalCls =
      vk.length > 0
        ? "summary-active signal-sell-pulse"
        : actionableBuyCount > 0
        ? "summary-buy signal-buy-blink"
        : "";
    const summaryBanner =
      vk.length > 0 || actionableBuyCount > 0
        ? `<div class="summary-banner ${summarySignalCls}">
             <strong>V16.40 Handlungsbedarf aktiv:</strong> ${vk.length} Verkaufs-Signal(e) · ${actionableBuyCount} sofort/im Limit kaufbar${waitingLimitCount > 0 ? ` · ${waitingLimitCount} über Limit (warten)` : ""} – bitte Broker-Kurs & Details unten prüfen (keine automatische Order).
           </div>`
        : waitingLimitCount > 0
        ? `<div class="summary-banner">
             <strong>⏸️ Limit-Kauf(e) warten:</strong> ${waitingLimitCount} Limit-Empfehlung(en) liegen aktuell <strong>über dem Einstiegslimit</strong> – nicht teurer kaufen, sondern erst ab Erreichen des Limits einsteigen.
           </div>`
        : `<div class="summary-banner">
             <strong>Zusammenfassung:</strong> Aktuell <strong>0 freigegebene Sofort-Orders</strong> (weder sofort verkaufen noch sofort kaufen). Unten stehen alle <strong>${vp.length} Verkaufs- & ${kp.length} Kaufprüfungen</strong> sortiert nach <strong>Handlungs-Priorität (%)</strong>.
           </div>`;

    const limitAlarmHtml = limitAlarme.length
      ? `<div class="limit-alarm-wrap">
           ${limitAlarme
             .map((al) => {
               const isStop = al.typ === "STOPP_UNTERSCHRITTEN";
               return `<div class="limit-alarm-pill ${isStop ? "signal-sell-pulse la-stop" : "signal-buy-blink la-buy"}">
                 ${isStop ? "🚨 <strong>Stopp unterschritten:</strong>" : "🎯 <strong>Limit erreicht:</strong>"}
                 ${this._escHtml(al.name)} aktuell <strong>${this._fmtEur(al.kurs_eur)}</strong> (Marke ${this._fmtEur(al.ziel_eur)})
               </div>`;
             })
             .join("")}
         </div>`
      : "";

    const klumpenItems = over10
      .filter((x) => !/\betf\b/i.test(String(x.name || "")))
      .map((x) => `${this._escHtml(x.name)} ${Number(x.anteil_prozent).toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`);
    if (limits.krypto_limit_ok === false && limits.krypto_aktuell_prozent !== undefined) {
      klumpenItems.push(`Krypto ${Number(limits.krypto_aktuell_prozent).toLocaleString("de-DE", { maximumFractionDigits: 1 })} % (>15 %)`);
    }
    const klumpenHtml = klumpenItems.length
      ? `<div class="klumpen-pill">⚠️ Klumpen (&gt;10 %): <strong>${klumpenItems.join(" · ")}</strong></div>`
      : "";

    const rankedHtml = visibleRanked.length
      ? visibleRanked
          .map(
            (r) => `
          <div class="rank-row ${r.accentCls} ${r.signalCls || ""}" data-entity="${r.entityId}">
            <div class="rank-pct-box" title="Handlungs-Priorität (keine Gewinnwahrscheinlichkeit)">
              <div class="rank-prio-lbl">Priorität</div>
              <div class="rank-pct" style="color:${r.barColor}">${r.wichtigkeit} %</div>
              <div class="rank-bar-track">
                <div class="rank-bar-fill" style="width:${r.wichtigkeit}%; background:${r.barColor}"></div>
              </div>
            </div>

            <div class="rank-mid">
              <div class="rank-title">
                <span class="strong">${this._renderNameLink(r)}</span>
                ${this._isinBtn(r.isin)}
                <span class="badge ${r.badgeCls}">${r.badge}</span>
                ${r.restwert ? `<span class="tag-soft">Restwertregel</span>` : ""}
              </div>
              ${this._renderV1640Chips(r)}
              <div class="rank-reason">${r.text}</div>
            </div>

            <div class="rank-right">
              <div class="rank-val">${r.rightTop}</div>
              <div class="rank-sub">${r.rightSub}</div>
            </div>
          </div>`
          )
          .join("")
      : `<div class="empty">Keine Einträge in dieser Filtergruppe.</div>`;

    const ki = this._hass?.states["sensor.investment_agent_ki_status"];
    const kiAttrs = (ki && ki.attributes) || {};
    const kiRunning = Boolean(kiAttrs.running);
    const kiHasKey = Boolean(kiAttrs.api_key_configured);
    const kiSched = SCHEDULE_LABELS[kiAttrs.schedule] || "Börsenzeiten (:15)";
    const kiNewsCount = Number(kiAttrs.news_count || 0);
    const kiSourcesCount = Number(kiAttrs.sources_count || 0);
    const chatUrl = (this._config.chat_url || kiAttrs.chat_url || "").trim();

    const quotesAge = this._fmtElapsed(attrs.updated_at);
    const kiAge = kiAttrs.last_run ? this._fmtElapsed(kiAttrs.last_run) : null;
    const kiLastRunClock = kiAttrs.last_run
      ? new Date(kiAttrs.last_run).toLocaleString("de-DE", {
          day: "2-digit",
          month: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
        })
      : null;

    const wlAdded = Array.isArray(kiAttrs.watchlist_added) ? kiAttrs.watchlist_added : [];
    const wlRemoved = Array.isArray(kiAttrs.watchlist_removed) ? kiAttrs.watchlist_removed : [];
    const rotParts = [];
    if (wlAdded.length) rotParts.push(`+${wlAdded.length} neu`);
    if (wlRemoved.length) rotParts.push(`−${wlRemoved.length} entf.`);
    const rotTag = rotParts.length ? ` · Watchlist: ${rotParts.join(" / ")}` : "";

    const newsTag =
      kiNewsCount > 0
        ? ` · ${kiNewsCount} Live-News`
        : kiSourcesCount > 0
        ? ` · ${kiSourcesCount} Web-Quellen`
        : "";

    const kiBarHtml = kiHasKey
      ? `<div class="ki-bar" data-entity="sensor.investment_agent_ki_status">
           <div class="ki-left">
             <strong>🤖 Gemini V16.40 (${kiAttrs.model || "gemini-3.8-flash"}):</strong>
             <span>${kiRunning ? (ki?.state || "Prüft gerade dein Depot …") : (kiAttrs.summary || `Status: ${ki?.state || "Bereit"}`)}</span>
             ${kiAttrs.last_error ? `<span class="neg"> · Fehler: ${kiAttrs.last_error}</span>` : ""}
           </div>
           <div class="ki-meta">
             <span>Takt: ${kiSched}</span>
             <span>· Letzter KI-Abruf: <strong>${kiAge ? `${kiAge} (${kiLastRunClock})` : "noch kein Lauf"}</strong>${newsTag}${rotTag}</span>
           </div>
         </div>`
      : `<div class="ki-bar ki-setup">
           <div class="ki-left">
             <strong>🤖 Automatischer Gemini-V16.40-Prüflauf bereit:</strong>
             <span>Trage deinen Gemini API-Key beim Zahnrad (⚙️) unter <em>Einstellungen → Geräte & Dienste → Investment-Agent</em> ein.</span>
           </div>
         </div>`;

    const chatBtnHtml = chatUrl
      ? `<a class="chat-btn" href="${chatUrl.replace(/"/g, "&quot;")}" target="_blank" rel="noopener noreferrer" title="Chat öffnen zum Hochladen neuer Depot-Fotos / Abrechnungen">📸 Depot-Foto (Chat)</a>`
      : "";

    const offenCls = offenGv !== null && offenGv !== undefined ? (Number(offenGv) >= 0 ? "pl-pill-pos" : "pl-pill-neg") : "pl-pill-flat";
    const realCls = realisierteCount > 0 ? (realisiertGv >= 0 ? "pl-pill-pos" : "pl-pill-neg") : "pl-pill-flat";
    const totalBalCls = gesamtBilanz !== null && gesamtBilanz !== undefined ? (Number(gesamtBilanz) >= 0 ? "pl-pill-pos" : "pl-pill-neg") : "pl-pill-flat";

    const balanceHtml =
      offenGv !== null && offenGv !== undefined
        ? `<div class="pl-balance-row">
             <span class="pl-pill ${offenCls}" title="Summe aller offenen Positionen mit bekanntem Einstand">
               Offen (seit Kauf): <strong>${this._fmtPrivSignedEur(offenGv)} (${this._fmtPct(offenPct)})</strong>
             </span>
             <span class="pl-pill ${realCls}" title="Verbuchte Gewinne/Verluste aus verkauften Positionen">
               Realisiert (${realisierteCount} ${realisierteCount === 1 ? "Verkauf" : "Verkäufe"}): <strong>${this._fmtPrivSignedEur(realisiertGv)}</strong>
             </span>
             <span class="pl-pill ${totalBalCls}" title="Gesamtbilanz = Offen + Realisiert">
               Gesamtbilanz: <strong>${this._fmtPrivSignedEur(gesamtBilanz)}</strong>
             </span>
           </div>`
        : "";

    const marketLabel =
      openMarkets > 0
        ? `${openMarkets} Markt${openMarkets === 1 ? "" : "e"} offen`
        : "Börsen geschl.";

    return `
      <div class="hero">
        <div class="hero-main" data-entity="sensor.investment_agent_depot_gesamt" title="Klick für Gesamtdepot-Verlauf">
          <div class="hero-kicker">INVESTMENT-AGENT V16.40 · ADAPTIVE RISIKO- & CHANCENANALYSE</div>
          <div class="hero-value">${this._fmtPrivEur(depotTotal)}</div>
          ${this._renderPerfOverviewStrip(gesamtAttrs)}
          ${balanceHtml}
          <div class="hero-split">
            <span class="split-pill" data-entity="sensor.investment_agent_depot_ing">
              ING <strong>${this._fmtPrivEur(depotIng)}</strong> (${ingPct} %)${ingGvPct !== null && ingGvPct !== undefined ? ` <span class="${Number(ingGvPct) >= 0 ? "pos" : "neg"} strong">${this._fmtPct(ingGvPct)}</span>` : ""}
            </span>
            <span class="split-pill" data-entity="sensor.investment_agent_depot_bison">
              BISON <strong>${this._fmtPrivEur(depotBison)}</strong> (${bisonPct} %)${bisonGvPct !== null && bisonGvPct !== undefined ? ` <span class="${Number(bisonGvPct) >= 0 ? "pos" : "neg"} strong">${this._fmtPct(bisonGvPct)}</span>` : ""}
            </span>
            <span class="split-pill muted">● ${liveHits}/${activeCount} Kurse · ${marketLabel} · <strong>${quotesAge}</strong></span>
          </div>
          ${klumpenHtml}
        </div>

        <div class="hero-right">
          <div class="kpi-row">
            <div class="kpi ${vk.length > 0 ? "kpi-red signal-sell-pulse" : ""}">
              <div class="kpi-num">${vk.length}</div>
              <div class="kpi-lbl">Verkaufen</div>
            </div>
            <div class="kpi ${kf.length > 0 ? "kpi-cyan signal-buy-blink" : ""}">
              <div class="kpi-num">${kf.length}</div>
              <div class="kpi-lbl">Kaufen</div>
            </div>
            <div class="kpi kpi-amber">
              <div class="kpi-num">${vp.length}</div>
              <div class="kpi-lbl">Verk. prüfen</div>
            </div>
            <div class="kpi kpi-blue">
              <div class="kpi-num">${kp.length}</div>
              <div class="kpi-lbl">Kauf prüfen</div>
            </div>
          </div>
          <div class="btn-row">
            <button class="ai-btn ${kiRunning ? "ai-running" : ""}" data-ai-run="1" ${!kiHasKey || kiRunning ? "disabled" : ""}>
              ${kiRunning ? "🤖 Gemini prüft …" : "🤖 KI-Prüflauf (V16.40)"}
            </button>
            ${chatBtnHtml}
            <button class="refresh-btn" data-refresh="1">${this._refreshing ? "↻ Aktualisiere …" : "↻ Kurse"}</button>
            <button class="refresh-btn ${this._privacyMode ? "privacy-active" : ""}" data-toggle-privacy="1" title="Datenschutz-Modus: Euro-Beträge aus-/einblenden">${this._privacyMode ? "🙈" : "👁️"}</button>
          </div>
        </div>
      </div>

      ${limitAlarmHtml}
      ${kiBarHtml}
      ${this._renderMarketIntelSection()}
      ${summaryBanner}

      <div class="rank-head">
        <div class="sec-title">Kauf- & Verkaufsempfehlungen nach Priorität (%)</div>
        <div class="filters" style="margin:0">
          <button class="chip ${this._ovFilter === "ALL" ? "active" : ""}" data-ov-filter="ALL">Alle (${allRanked.length})</button>
          <button class="chip ${this._ovFilter === "TOP" ? "active" : ""}" data-ov-filter="TOP">Wichtig (≥ 60 %)</button>
          <button class="chip ${this._ovFilter === "SELL" ? "active" : ""}" data-ov-filter="SELL">Verkauf (${vk.length + vp.length})</button>
          <button class="chip ${this._ovFilter === "BUY" ? "active" : ""}" data-ov-filter="BUY">Kauf (${kf.length + kp.length})</button>
        </div>
      </div>

      <div class="rank-list">${rankedHtml}</div>
      ${this._renderNewChancesSection()}

      <div class="ov-foot">
        <span><strong>Schlussübersicht:</strong> ${schluss.verkaufen_text || "Keine freigegebene Verkaufsorder."} · ${schluss.kaufen_text || "Keine freigegebene Kauforder."}</span>
        <span class="ver-tag">${CARD_VERSION}</span>
      </div>
    `;
  }

  _escHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  _buildGoogleSearchUrl(item) {
    const rawName = String(item?.name || "").trim();
    const sym = String(item?.symbol || "").trim();
    const isin = String(item?.isin || "").trim();
    const plattform = String(item?.plattform || "").toUpperCase();
    const klasse = String(item?.anlageklasse || "").toLowerCase();
    const isCrypto =
      klasse === "krypto" ||
      plattform === "BISON" ||
      sym.toUpperCase().endsWith("-EUR") ||
      sym.toUpperCase().endsWith("-USD") ||
      /^(BTC|ETH|XRP|SOL|LINK|DOGE|POL|LTC|ADA)$/i.test(rawName);
    const isEtf = klasse === "etf" || /\betf\b/i.test(rawName);

    const cryptoFullNames = {
      BTC: "Bitcoin",
      ETH: "Ethereum",
      XRP: "XRP Ripple",
      SOL: "Solana",
      LINK: "Chainlink",
      DOGE: "Dogecoin",
      POL: "Polygon POL",
      LTC: "Litecoin",
      ADA: "Cardano",
    };

    let q = "";
    if (isCrypto) {
      const full = cryptoFullNames[rawName.toUpperCase()] || rawName;
      q = `${full} Kurs EUR`;
    } else if (isEtf) {
      const cleanIsin = isin && isin !== "ISIN nicht bestätigt" ? isin : "";
      const etfSuffix = /\betf\b/i.test(rawName) ? "Kurs" : "ETF Kurs";
      q = [rawName, cleanIsin, etfSuffix].filter(Boolean).join(" ");
    } else {
      const extra = rawName.length <= 4 && sym ? ` ${sym}` : "";
      q = `${rawName}${extra} Aktie`;
    }
    return `https://www.google.com/search?hl=de&q=${encodeURIComponent(q)}`;
  }

  _renderNameLink(item, prefixHtml = "") {
    const url = this._buildGoogleSearchUrl(item);
    return `<a class="ext-name-link" href="${url}" target="_blank" rel="noopener noreferrer" data-ext-link="1" title="Bei Google öffnen (Chart & aktuelle Infos)">${prefixHtml}<span class="ext-name-txt">${this._escHtml(item?.name || "")}</span><span class="ext-ico" aria-hidden="true">↗</span></a>`;
  }

  _renderProChartLink(symbol) {
    const sym = String(symbol || "").trim();
    if (!sym) return "";
    const url = `https://finance.yahoo.com/quote/${encodeURIComponent(sym)}/chart`;
    return `<a class="mini-btn mini-link" href="${url}" target="_blank" rel="noopener noreferrer" data-ext-link="1" title="Interaktiver Profi-Chart (Kerzen, Indikatoren & Kennzahlen)">Chart ↗</a>`;
  }

  _renderMarketIntelSection() {
    const st = this._hass?.states["sensor.investment_agent_markt_news"];
    const a = (st && st.attributes) || {};
    const makro = a.makro || {};
    const geoAlarm = String(a.geopolitik_alarm || "NORMAL").toUpperCase();
    const geoGrund = String(a.geopolitik_grund || "").trim();
    const kiGeoText = String(a.ki_geopolitik_einschaetzung || "").trim();
    const geoNews = Array.isArray(a.geopolitik_eilmeldungen) ? a.geopolitik_eilmeldungen : [];
    const marktNews = Array.isArray(a.markt_news) ? a.markt_news : [];
    const whales = Array.isArray(a.grossaktionaere_whales) ? a.grossaktionaere_whales : [];
    const kiHints = Array.isArray(a.ki_markt_whale_hinweise) ? a.ki_markt_whale_hinweise : [];

    // 1. Kompaktes Makro-, Benchmark-, Angst- & Rohstoff-Barometer
    const pills = [];
    const fmtDiff = (d) =>
      d !== null && d !== undefined
        ? ` <span class="${Number(d) >= 0 ? "pos" : "neg"}">${Number(d) > 0 ? "+" : ""}${Number(d).toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%</span>`
        : "";

    for (const [key, fallbackLbl] of [
      ["dax", "DAX"],
      ["sp500", "S&P 500"],
    ]) {
      const m = makro[key];
      if (!m || m.wert === undefined) continue;
      const valStr = Number(m.wert).toLocaleString("de-DE", { maximumFractionDigits: 0 });
      pills.push(`<span class="macro-pill">${this._escHtml(m.label || fallbackLbl)} <strong>${valStr}</strong>${fmtDiff(m.diff_pct)}</span>`);
    }
    if (makro.vix && makro.vix.wert !== undefined) {
      const v = Number(makro.vix.wert);
      const cls = v >= 25 ? "macro-red" : v >= 18 ? "macro-amber" : "macro-green";
      pills.push(`<span class="macro-pill ${cls}" title="US-Angstbarometer (VIX)">VIX <strong>${v.toLocaleString("de-DE", { maximumFractionDigits: 1 })}</strong>${fmtDiff(makro.vix.diff_pct)}</span>`);
    }
    if (makro.crypto_fg && makro.crypto_fg.wert !== undefined) {
      const fg = Number(makro.crypto_fg.wert);
      const cls = fg <= 25 ? "macro-red" : fg >= 75 ? "macro-green" : "macro-amber";
      pills.push(`<span class="macro-pill ${cls}" title="Crypto Fear & Greed Index (BISON-Stimmung)">Crypto F&G <strong>${fg}</strong> · ${this._escHtml(makro.crypto_fg.status || "")}</span>`);
    }
    for (const [key, fallbackLbl] of [
      ["eurusd", "EUR/USD"],
      ["kupfer", "Kupfer"],
      ["gold", "Gold"],
      ["oel", "Öl"],
      ["gas", "Gas"],
      ["us10y", "US 10J"],
    ]) {
      const m = makro[key];
      if (!m || m.wert === undefined) continue;
      const digits = key === "eurusd" ? 4 : key === "gold" ? 0 : 2;
      const valStr = Number(m.wert).toLocaleString("de-DE", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
      const unitStr = m.einheit === "%" ? " %" : m.einheit === "USD/lb" ? " $/lb" : m.einheit === "USD" ? " $" : "";
      pills.push(`<span class="macro-pill">${this._escHtml(m.label || fallbackLbl)} <strong>${valStr}${unitStr}</strong>${fmtDiff(m.diff_pct)}</span>`);
    }

    const macroHtml = pills.length
      ? `<div class="macro-bar">${pills.join("")}</div>`
      : "";

    // 1b. Geopolitik- & Energie-Schock-Banner (nur sichtbar bei aktivem Alarm HOCH/MITTEL)
    let geoBannerHtml = "";
    if (geoAlarm === "HOCH" || (geoAlarm === "MITTEL" && (geoGrund || kiGeoText))) {
      const isHigh = geoAlarm === "HOCH";
      geoBannerHtml = `
        <div class="geo-alert-banner ${isHigh ? "geo-high" : "geo-mid"}">
          <div class="geo-alert-head">
            <strong>${isHigh ? "🌍 Geopolitik-/Energie-Alarm (HOCH)" : "🌍 Geopolitik-Hinweis"}:</strong>
            ${this._escHtml(geoGrund)}
          </div>
          ${kiGeoText ? `<div class="geo-alert-ki">🤖 <strong>Depot-Wirkung & Chance:</strong> ${this._escHtml(kiGeoText)}</div>` : ""}
        </div>
      `;
    }

    const totalItems = geoNews.length + marktNews.length + whales.length;
    if (!macroHtml && !geoBannerHtml && totalItems === 0 && kiHints.length === 0) return "";

    // 2. Aufklappbarer Bereich für Geopolitik/Energie, globale Börsen-News, Großaktionäre & Krypto-Whales
    const allFeed = [
      ...geoNews.map((x) => ({ ...x, _group: "GEO" })),
      ...whales.map((x) => ({
        ...x,
        _group: String(x.kategorie || "").toLowerCase().includes("krypto") ? "CRYPTO" : "WHALES",
      })),
      ...marktNews.map((x) => ({ ...x, _group: "MARKET" })),
    ];

    const filteredFeed = allFeed.filter((item) => {
      if (this._newsTab === "GEO") return item._group === "GEO";
      if (this._newsTab === "WHALES") return item._group === "WHALES";
      if (this._newsTab === "CRYPTO") return item._group === "CRYPTO";
      if (this._newsTab === "MARKET") return item._group === "MARKET";
      return true;
    });

    const whaleCount = allFeed.filter((x) => x._group === "WHALES").length;
    const cryptoWhaleCount = allFeed.filter((x) => x._group === "CRYPTO").length;

    const kiHintsHtml = kiHints.length || kiGeoText
      ? `<div class="whale-ki-box">
           <div class="whale-ki-title">🤖 KI-Einordnung (Geopolitik, Makro, Großaktionäre & Whales)</div>
           ${kiGeoText ? `<div class="geo-ki-line">🌍 ${this._escHtml(kiGeoText)}</div>` : ""}
           ${kiHints.length ? `<ul>${kiHints.map((h) => `<li>${this._escHtml(h)}</li>`).join("")}</ul>` : ""}
         </div>`
      : "";

    const drawerBodyHtml = this._newsOpen
      ? `<div class="news-drawer-body">
           ${kiHintsHtml}
           <div class="filters" style="margin:6px 0 8px">
             <button class="chip ${this._newsTab === "ALL" ? "active" : ""}" data-news-tab="ALL">Alle (${allFeed.length})</button>
             ${geoNews.length ? `<button class="chip ${this._newsTab === "GEO" ? "active" : ""}" data-news-tab="GEO">🌍 Geopolitik & Energie (${geoNews.length})</button>` : ""}
             <button class="chip ${this._newsTab === "WHALES" ? "active" : ""}" data-news-tab="WHALES">🏦 Großaktionäre & SEC (${whaleCount})</button>
             <button class="chip ${this._newsTab === "CRYPTO" ? "active" : ""}" data-news-tab="CRYPTO">🐋 Krypto-Whales (${cryptoWhaleCount})</button>
             <button class="chip ${this._newsTab === "MARKET" ? "active" : ""}" data-news-tab="MARKET">📰 Börsen-News (${marktNews.length})</button>
           </div>
           <div class="news-list">
             ${
               filteredFeed.length
                 ? filteredFeed
                     .map((item) => {
                       const tagCls =
                         item._group === "GEO"
                           ? "nt-geo"
                           : item._group === "WHALES"
                           ? "nt-whale"
                           : item._group === "CRYPTO"
                           ? "nt-crypto"
                           : "nt-market";
                       const tagLbl = this._escHtml(item.kategorie || item.quelle || "News");
                       const meta = [item.quelle, item.datum].filter(Boolean).map((s) => this._escHtml(s)).join(" · ");
                       const inner = `
                         <span class="news-tag ${tagCls}">${tagLbl}</span>
                         <span class="news-title">${this._escHtml(item.titel)}</span>
                         <span class="news-meta">${meta}</span>
                       `;
                       if (item.link && /^https?:\/\//i.test(item.link)) {
                         return `<a class="news-item" href="${this._escHtml(item.link)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
                       }
                       return `<div class="news-item">${inner}</div>`;
                     })
                     .join("")
                 : `<div class="empty">Aktuell keine Meldungen in dieser Kategorie.</div>`
             }
           </div>
         </div>`
      : "";

    const drawerHtml =
      totalItems > 0 || kiHints.length > 0
        ? `<div class="news-drawer">
             <button class="news-toggle" data-toggle-news="1" aria-expanded="${this._newsOpen ? "true" : "false"}">
               <span>📰 <strong>Geopolitik, Börsen-News & Whales</strong> · ${geoNews.length ? `${geoNews.length} Geo · ` : ""}${marktNews.length} Markt · ${whales.length} Whales${kiHints.length ? ` · ${kiHints.length} KI-Hinweise` : ""}</span>
               <span class="news-chev">${this._newsOpen ? "Zuklappen ▴" : "Aufklappen ▾"}</span>
             </button>
             ${drawerBodyHtml}
           </div>`
        : "";

    return `${macroHtml}${geoBannerHtml}${drawerHtml}`;
  }

  _renderNewChancesSection() {
    const st = this._hass?.states["sensor.investment_agent_markt_news"];
    const chancen = Array.isArray(st?.attributes?.ki_neue_chancen)
      ? st.attributes.ki_neue_chancen
      : [];
    if (!chancen.length) return "";

    return `
      <div class="chances-wrap">
        <div class="sec-title" style="margin-bottom:8px">🔎 Neu entdeckte Chancen aus Tages- & Großaktionärs-News (V16.40)</div>
        <div class="chances-grid">
          ${chancen
            .map((c) => {
              const isCheck = String(c.einordnung || "").toUpperCase().includes("KAUF");
              const badgeCls = isCheck ? "b-blue" : "b-muted";
              const idTag = [c.symbol, c.isin].filter(Boolean).map((s) => this._escHtml(s)).join(" · ");
              return `
                <div class="chance-card">
                  <div class="chance-head">
                    <div>
                      <strong>${this._renderNameLink(c)}</strong>
                      ${idTag ? `<div class="t-sub">${idTag}</div>` : ""}
                    </div>
                    <span class="badge ${badgeCls}">${this._escHtml(c.einordnung || "BEOBACHTEN")}</span>
                  </div>
                  ${c.thema ? `<div class="v40-chips"><span class="v40-chip v40-strat">${this._escHtml(c.thema)}</span></div>` : ""}
                  <div class="rank-reason">${this._escHtml(c.begruendung || "")}</div>
                </div>
              `;
            })
            .join("")}
        </div>
      </div>
    `;
  }

  _renderTimeframeBar() {
    const items = [
      ["1h", "1H"],
      ["1d", "1T"],
      ["1w", "1W"],
      ["1m", "1M"],
      ["1y", "1J"],
    ];
    return `
      <div class="tf-switch" role="group" aria-label="Chart-Zeitraum">
        ${items
          .map(
            ([k, lbl]) =>
              `<button class="tf-btn ${this._range === k ? "active" : ""}" data-range="${k}">${lbl}</button>`
          )
          .join("")}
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
    } else if (this._sort === "pl_desc") {
      filtered.sort((a, b) => (b.gewinn_verlust_eur ?? -999999) - (a.gewinn_verlust_eur ?? -999999));
    } else if (this._sort === "pl_asc") {
      filtered.sort((a, b) => (a.gewinn_verlust_eur ?? 999999) - (b.gewinn_verlust_eur ?? 999999));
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
                <th class="r">Seit Kauf</th>
                <th class="r">1T</th>
                <th>Verlauf (${TF_LABELS[this._range]})</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              ${filtered
                .map((p) => {
                  const badge = this._badgeMeta(p.kategorie);
                  const ser = this._getSeriesForItem(p);
                  const d = p.tagesaenderung_prozent;
                  const dCls = d > 0 ? "pos" : d < 0 ? "neg" : "muted";
                  const hasPL =
                    (p.gewinn_verlust_eur !== null && p.gewinn_verlust_eur !== undefined) ||
                    (p.rendite_prozent !== null && p.rendite_prozent !== undefined);
                  const isGain = hasPL ? Number(p.gewinn_verlust_eur ?? p.rendite_prozent) >= 0 : null;
                  const plCls = isGain === true ? "pos" : isGain === false ? "neg" : "muted";
                  const kDigits = Number(p.kurs_eur) < 1 ? 4 : 2;
                  return `
                    <tr data-entity="${p.entityId}">
                      <td>
                        <div class="t-name">${this._renderNameLink(p)}</div>
                        <div class="t-sub">${p.plattform} · ${p.symbol} · ${p.markt_status || "Schlusskurs"} · ${p.depot_anteil_prozent || 0} %</div>
                      </td>
                      <td>${this._isinBtn(p.isin)}</td>
                      <td class="r mono">${this._privacyMode ? "•••" : Number(p.menge).toLocaleString("de-DE", { maximumFractionDigits: 4 })}</td>
                      <td class="r mono">${this._fmtEur(p.kurs_eur, kDigits)}</td>
                      <td class="r mono strong">${this._fmtPrivEur(p.wert)}</td>
                      <td class="r mono strong ${plCls}">
                        ${hasPL ? `${this._fmtPrivSignedEur(p.gewinn_verlust_eur)}<div class="t-sub ${plCls}">${this._fmtPct(p.rendite_prozent)}</div>` : "—"}
                      </td>
                      <td class="r mono ${dCls}">${this._fmtPct(d)}</td>
                      <td>${this._buildAreaChartSvg(ser, "t_" + p.slug, true)}</td>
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
              const ser = this._getSeriesForItem(p);
              const d = p.tagesaenderung_prozent;
              const dayPillCls = d > 0 ? "pill-pos" : d < 0 ? "pill-neg" : "pill-flat";
              const kDigits = Number(p.kurs_eur) < 1 ? 4 : 2;
              const mengeFmt = this._privacyMode ? "•••" : Number(p.menge).toLocaleString("de-DE", { maximumFractionDigits: 4 });

              const hasPL =
                (p.gewinn_verlust_eur !== null && p.gewinn_verlust_eur !== undefined) ||
                (p.rendite_prozent !== null && p.rendite_prozent !== undefined);
              const isGain = hasPL ? Number(p.gewinn_verlust_eur ?? p.rendite_prozent) >= 0 : null;
              const cardPlCls = isGain === true ? "card-pl-pos" : isGain === false ? "card-pl-neg" : "";
              const plBannerCls = isGain === true ? "pl-bar-pos" : isGain === false ? "pl-bar-neg" : "pl-bar-flat";

              // Dynamische Heatmap-Farbintensität NUR für die äußere Karte:
              // Stark gespreizte Kurve (Math.pow(absPct / 80, 1.25)):
              // ~3 % = fast neutral, ~25–40 % = mittel, ab 80 % = sattes Tiefgrün / Tiefrot
              let heatStyle = "";
              let heatHighCls = "";
              if (hasPL && isGain !== null) {
                const absPct = Math.abs(Number(p.rendite_prozent ?? 0));
                const t = Math.min(1, Math.pow(absPct / 80, 1.25));
                const fillRgb = isGain ? "22, 163, 74" : "220, 38, 38";
                const borderRgb = isGain ? "34, 197, 94" : "239, 68, 68";
                const bgTop = (t * 0.62).toFixed(3);
                const bgBot = (t * 0.42).toFixed(3);
                const borderA = (0.20 + t * 0.80).toFixed(3);
                const borderW = t >= 0.65 ? "border-width: 2px;" : "";
                const glow = t >= 0.45 ? `box-shadow: 0 0 ${Math.round(10 + t * 14)}px rgba(${borderRgb}, ${(0.10 + t * 0.26).toFixed(3)});` : "";
                if (t >= 0.55) heatHighCls = "card-heat-high";
                heatStyle = `style="border-color: rgba(${borderRgb}, ${borderA}); ${borderW} background: linear-gradient(180deg, rgba(${fillRgb}, ${bgTop}) 0%, rgba(${fillRgb}, ${bgBot}) 100%), var(--secondary-background-color, rgba(127,127,127,0.07)); ${glow}"`;
              }

              const plText = hasPL
                ? `${p.gewinn_verlust_eur !== null && p.gewinn_verlust_eur !== undefined ? this._fmtPrivSignedEur(p.gewinn_verlust_eur) : ""}${p.rendite_prozent !== null && p.rendite_prozent !== undefined ? ` (${this._fmtPct(p.rendite_prozent)})` : ""}`
                : "Einstand offen";

              const mktInfo = [p.plattform, p.symbol || "—", p.exchange, p.markt_status]
                .filter(Boolean)
                .join(" · ");
              const netTag =
                p.wert > 0 && p.wert < 300 && p.netto_verkauf_eur !== null && p.netto_verkauf_eur !== undefined
                  ? `<span class="sc-meta" title="Geschätzter Nettoerlös nach ING/BISON-Gebühren">Netto ~${this._fmtPrivEur(p.netto_verkauf_eur)}</span>`
                  : "";

              const isSellSignal =
                p.kategorie === "VERKAUFEN" ||
                p.kategorie === "TEILVERKAUFEN" ||
                p.handlung === "VERKAUFEN" ||
                p.handlung === "TEILVERKAUFEN";
              const isBuySignal =
                p.kategorie === "KAUFEN" ||
                p.kategorie === "NACHKAUFEN" ||
                p.handlung === "KAUFEN" ||
                p.handlung === "NACHKAUFEN";
              const cardSignalCls = isSellSignal
                ? "signal-sell-pulse"
                : isBuySignal
                ? "signal-buy-blink"
                : "";

              return `
                <div class="stock-card ${cardPlCls} ${heatHighCls} ${cardSignalCls}" ${heatStyle} data-entity="${p.entityId}">
                  <div class="sc-head">
                    <div class="sc-id">
                      <div class="sc-name">${this._renderNameLink(p)}</div>
                      <div class="sc-meta">${mktInfo}</div>
                    </div>
                    <span class="badge ${isBuySignal ? "b-cyan" : isSellSignal ? "b-red" : badge.cls}">${p.aktion_label || badge.label}</span>
                  </div>

                  <div class="sc-price-row">
                    <div>
                      <div class="sc-val">${this._fmtPrivEur(p.wert)}</div>
                      <div class="sc-sub">${mengeFmt} Stk. × ${this._fmtEur(p.kurs_eur, kDigits)} · ${p.depot_anteil_prozent || 0} %</div>
                    </div>
                    <span class="day-pill ${dayPillCls}" title="Veränderung zum letzten Handelstag (1T)">1T ${this._fmtPct(d)}</span>
                  </div>

                  <div class="sc-pl-bar ${plBannerCls}">
                    <span class="muted">Seit Kauf</span>
                    <strong>${plText}</strong>
                  </div>

                  <div class="sc-chart">
                    ${this._buildAreaChartSvg(ser, "p_" + p.slug, false)}
                  </div>

                  <div class="sc-foot">
                    ${this._isinBtn(p.isin)}
                    ${netTag}
                    <div class="foot-actions">
                      ${this._renderProChartLink(p.symbol)}
                      ${
                        p.kursEntityId
                          ? `<button class="mini-btn" data-more="${p.kursEntityId}">HA-History</button>`
                          : ""
                      }
                    </div>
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
          <div class="subtitle">${all.length} aktive Positionen · Karte = <strong>Seit Kauf</strong> · Chart = <strong>${TF_LABELS[this._range]}</strong>${this._loadingRange ? " (lade …)" : ""}</div>
        </div>
        <div class="controls">
          ${this._renderTimeframeBar()}
          <input class="search" type="search" placeholder="Suchen…" value="${this._search.replace(/"/g, "&quot;")}" />
          <select class="select-sort">
            <option value="prio" ${this._sort === "prio" ? "selected" : ""}>Sort: Priorität</option>
            <option value="value" ${this._sort === "value" ? "selected" : ""}>Sort: Wert €</option>
            <option value="pl_desc" ${this._sort === "pl_desc" ? "selected" : ""}>Sort: Gewinn €</option>
            <option value="pl_asc" ${this._sort === "pl_asc" ? "selected" : ""}>Sort: Verlust €</option>
            <option value="day_desc" ${this._sort === "day_desc" ? "selected" : ""}>Sort: 1T Gewinner</option>
            <option value="day_asc" ${this._sort === "day_asc" ? "selected" : ""}>Sort: 1T Verlierer</option>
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
    const activeSlots = slots.filter((s) => s.aktiv);
    const activeCount = activeSlots.length;
    const freeCount = Math.max(0, 10 - activeCount);

    const cards = activeSlots
      .map((s) => {
        const badge = this._badgeMeta(s.kategorie);
        const ser = this._getSeriesForItem(s);
        const d = s.tagesaenderung_prozent;
        const dayPillCls = d > 0 ? "pill-pos" : d < 0 ? "pill-neg" : "pill-flat";
        const price = s.kurs_eur ?? s.state;
        const kDigits = Number(price) < 1 ? 4 : 2;
        const mktSub = [s.exchange, s.markt_status || (s.live ? "Schlusskurs" : "Referenz")]
          .filter(Boolean)
          .join(" · ");
        const isWlBuy =
          s.kategorie === "KAUFEN" ||
          s.kategorie === "LIMIT_KAUF" ||
          s.handlung === "KAUFEN" ||
          s.handlung === "LIMIT-KAUF";
        const wlLimitSt = s.einstieg_eur || s.limit_eur ? this._evalBuyLimitStatus(s, price) : null;
        const wlBlink = isWlBuy && (!wlLimitSt || wlLimitSt.canBuyNow);
        let wlBadgeLabel = badge.label;
        let wlBadgeCls = wlBlink ? "b-cyan" : badge.cls;
        if (wlLimitSt?.status === "EXPIRED") {
          wlBadgeLabel = "Abgelaufen";
          wlBadgeCls = "b-muted";
        } else if (wlLimitSt?.status === "STOP_BROKEN") {
          wlBadgeLabel = "Stopp verletzt";
          wlBadgeCls = "b-red";
        } else if (wlLimitSt?.status === "RUNAWAY") {
          wlBadgeLabel = "Über Limit";
          wlBadgeCls = "b-muted";
        } else if (wlLimitSt?.status === "OVER_LIMIT" && isWlBuy) {
          wlBadgeLabel = "Über Limit (Warten)";
          wlBadgeCls = "b-amber";
        } else if (wlLimitSt?.status === "IN_LIMIT" && isWlBuy) {
          wlBadgeLabel = "Limit erreicht";
          wlBadgeCls = "b-cyan";
        }
        const slotForChips = wlLimitSt ? { ...s, _limitChipHtml: wlLimitSt.chipHtml } : s;
        return `
          <div class="stock-card ${wlBlink ? "signal-buy-blink" : ""} ${wlLimitSt?.dimmed ? "rank-dimmed" : ""}" data-entity="${s.entityId || ""}">
            <div class="sc-head">
              <div class="sc-id">
                <div class="sc-name">${this._renderNameLink(s, `<span class="slot-num">#${s.slot}</span> `)}</div>
                <div class="sc-meta">${s.symbol}</div>
              </div>
              <span class="badge ${wlBadgeCls}">${wlBadgeLabel}</span>
            </div>

            <div class="sc-price-row">
              <div>
                <div class="sc-val">${this._fmtEur(price, kDigits)}</div>
                <div class="sc-sub">${mktSub}</div>
              </div>
              <span class="day-pill ${dayPillCls}" title="Veränderung zum letzten Handelstag (1T)">1T ${this._fmtPct(d)}</span>
            </div>

            <div class="sc-chart">
              ${this._buildAreaChartSvg(ser, "w_" + (s.slug || s.slot), false)}
            </div>

            ${this._renderV1640Chips(slotForChips)}
            ${s.bedingung ? `<div class="sc-note">${s.bedingung}</div>` : ""}

            <div class="sc-foot">
              ${this._isinBtn(s.isin)}
              <div class="foot-actions">
                ${this._renderProChartLink(s.symbol)}
                <span class="sc-meta">HA-Historie</span>
              </div>
            </div>
          </div>
        `;
      })
      .join("");

    return `
      <div class="toolbar">
        <div>
          <div class="title">${this._config.title || "Watchlist – Dynamische Chancen"}</div>
          <div class="subtitle">${activeCount}/10 aktiv · ${freeCount} frei (KI fügt automatisch hinzu & entfernt) · Zeitraum: <strong>${TF_LABELS[this._range]}</strong>${this._loadingRange ? " (lade …)" : ""}</div>
        </div>
        <div class="controls">
          ${this._renderTimeframeBar()}
        </div>
      </div>
      <div class="card-grid">${cards || '<div class="empty">Aktuell keine aktiven Watchlist-Kandidaten – die KI füllt beim nächsten Prüflauf automatisch nach.</div>'}</div>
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
        ha-card { padding: 16px; border-radius: var(--ha-card-border-radius, 14px); overflow: hidden; }
        * { box-sizing: border-box; }
        .muted { color: var(--secondary-text-color); }
        .pos { color: #22c55e; }
        .neg { color: #ef4444; }
        .mono { font-variant-numeric: tabular-nums; font-family: var(--code-font-family, monospace); }
        .strong { font-weight: 700; }

        /* Hero Overview */
        .hero {
          display: grid;
          grid-template-columns: 1.4fr 1fr;
          gap: 16px;
          align-items: center;
          padding-bottom: 14px;
          border-bottom: 1px solid var(--divider-color);
        }
        @media (max-width: 820px) { .hero { grid-template-columns: 1fr; } }
        .hero-main { cursor: pointer; }
        .hero-kicker { font-size: 11px; letter-spacing: 0.06em; font-weight: 600; color: var(--secondary-text-color); }
        .hero-value { font-size: 32px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 2px; color: var(--primary-text-color); }
        .pl-balance-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
        .pl-pill {
          display: inline-flex; align-items: center; gap: 4px;
          padding: 4px 9px; border-radius: 8px; font-size: 11.5px;
          font-variant-numeric: tabular-nums; border: 1px solid var(--divider-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          color: var(--primary-text-color);
        }
        .pl-pill-pos { border-color: rgba(34,197,94,0.55); background: rgba(34,197,94,0.12); color: #22c55e; }
        .pl-pill-neg { border-color: rgba(239,68,68,0.55); background: rgba(239,68,68,0.12); color: #ef4444; }
        .pl-pill-flat { color: var(--secondary-text-color); }
        .hero-split { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px; font-size: 12px; color: var(--secondary-text-color); }
        .split-pill { cursor: pointer; }
        .split-pill strong { color: var(--primary-text-color); }
        .alloc-bar { display: flex; height: 6px; border-radius: 999px; overflow: hidden; margin-top: 10px; background: var(--divider-color); max-width: 380px; }
        .alloc-ing { background: #3b82f6; }
        .alloc-bison { background: #a855f7; }

        .hero-right { display: flex; flex-direction: column; gap: 8px; }
        .kpi-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
        @media (max-width: 520px) { .kpi-row { grid-template-columns: repeat(2, 1fr); } }
        .kpi {
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          border: 1px solid var(--divider-color);
          border-radius: 12px;
          padding: 9px 6px;
          text-align: center;
        }
        .kpi-num { font-size: 21px; font-weight: 700; font-variant-numeric: tabular-nums; }
        .kpi-lbl { font-size: 11px; color: var(--secondary-text-color); margin-top: 1px; }
        .kpi-red { border-color: rgba(239,68,68,0.6); }
        .kpi-red .kpi-num { color: #ef4444; }
        .kpi-green { border-color: rgba(34,197,94,0.6); }
        .kpi-green .kpi-num { color: #22c55e; }
        .kpi-amber .kpi-num { color: #f59e0b; }
        .kpi-blue .kpi-num { color: #3b82f6; }

        .btn-row { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 6px; }
        .ai-btn {
          border: 1px solid var(--primary-color);
          background: var(--primary-color);
          color: var(--text-primary-color, #fff);
          border-radius: 8px;
          padding: 5px 12px;
          font-size: 12px;
          font-weight: 600;
          cursor: pointer;
        }
        .ai-btn[disabled] { opacity: 0.45; cursor: not-allowed; }
        .chat-btn {
          display: inline-flex;
          align-items: center;
          text-decoration: none;
          border: 1px solid var(--divider-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          color: var(--primary-text-color);
          border-radius: 8px;
          padding: 5px 11px;
          font-size: 12px;
          font-weight: 600;
          cursor: pointer;
        }
        .chat-btn:hover { border-color: var(--primary-color); }
        .refresh-btn {
          border: 1px solid var(--divider-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          color: var(--primary-text-color);
          border-radius: 8px;
          padding: 5px 11px;
          font-size: 12px;
          cursor: pointer;
        }
        .refresh-btn:hover { border-color: var(--primary-color); }

        .ki-bar {
          margin-top: 12px;
          padding: 9px 12px;
          border-radius: 10px;
          font-size: 12px;
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: center;
          gap: 8px;
          cursor: pointer;
          background: rgba(59,130,246,0.09);
          border: 1px solid rgba(59,130,246,0.35);
          color: var(--primary-text-color);
        }
        .ki-setup { cursor: default; border-style: dashed; }
        .ki-meta { font-size: 11px; color: var(--secondary-text-color); white-space: nowrap; }

        /* Summary & Ranked % List */
        .summary-banner {
          margin-top: 12px;
          padding: 10px 13px;
          border-radius: 10px;
          font-size: 12px;
          line-height: 1.45;
          color: var(--primary-text-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          border: 1px solid var(--divider-color);
        }
        .summary-active { border-color: #ef4444; background: rgba(239,68,68,0.10); }

        .rank-head {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: center;
          gap: 10px;
          margin-top: 14px;
          margin-bottom: 10px;
        }
        .sec-title { font-size: 14px; font-weight: 700; color: var(--primary-text-color); }
        .rank-list { display: flex; flex-direction: column; gap: 7px; }
        .rank-row {
          display: grid;
          grid-template-columns: 74px 1fr auto;
          align-items: center;
          gap: 12px;
          padding: 9px 12px;
          border-radius: 11px;
          cursor: pointer;
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
          border: 1px solid var(--divider-color);
          border-left-width: 3px;
          transition: border-color 0.15s ease;
        }
        @media (max-width: 620px) {
          .rank-row { grid-template-columns: 62px 1fr; }
          .rank-right { grid-column: 2; text-align: left !important; }
        }
        .rank-row:hover { border-color: var(--primary-color); }
        .accent-red { border-left-color: #ef4444; }
        .accent-green { border-left-color: #22c55e; }
        .accent-amber { border-left-color: #f59e0b; }
        .accent-blue { border-left-color: #3b82f6; }
        .accent-muted { border-left-color: var(--secondary-text-color); }

        .rank-pct-box { display: flex; flex-direction: column; gap: 3px; }
        .rank-prio-lbl { font-size: 9.5px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); line-height: 1; }
        .rank-pct { font-size: 15px; font-weight: 800; font-variant-numeric: tabular-nums; line-height: 1; }
        .rank-bar-track { width: 100%; height: 5px; border-radius: 999px; background: var(--divider-color); overflow: hidden; }
        .rank-bar-fill { height: 100%; border-radius: 999px; }

        .rank-mid { min-width: 0; }
        .rank-title { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 13px; color: var(--primary-text-color); }
        .v40-chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
        .v40-chip {
          font-size: 10.5px; line-height: 1.2; padding: 2px 6px; border-radius: 6px;
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
          color: var(--secondary-text-color);
          font-variant-numeric: tabular-nums;
        }
        .v40-chip strong { color: var(--primary-text-color); }
        .v40-strat { border-color: rgba(59,130,246,0.4); color: #3b82f6; }
        .v40-crv-ok { border-color: rgba(34,197,94,0.45); color: #22c55e; }
        .v40-crv-ok strong { color: #22c55e; }
        .v40-crv-low { border-color: rgba(245,158,11,0.45); color: #f59e0b; }
        .v40-sm { font-size: 11px; color: var(--secondary-text-color); margin-top: 3px; font-style: italic; }
        .rank-reason { font-size: 12px; color: var(--secondary-text-color); margin-top: 4px; line-height: 1.35; }
        .rank-right { text-align: right; white-space: nowrap; }
        .rank-val { font-size: 14px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
        .rank-sub { font-size: 11px; color: var(--secondary-text-color); }
        .tag-soft { font-size: 10px; padding: 1px 6px; border-radius: 999px; border: 1px solid var(--divider-color); color: var(--secondary-text-color); }

        .ov-foot {
          display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px;
          margin-top: 14px; padding-top: 11px; border-top: 1px solid var(--divider-color);
          font-size: 12px; color: var(--secondary-text-color);
        }
        .ver-tag { font-family: monospace; font-size: 11px; opacity: 0.7; }

        /* Toolbar, Timeframe Switcher & Controls */
        .toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 10px; }
        .title { font-size: 16px; font-weight: 700; color: var(--primary-text-color); }
        .subtitle { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
        .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }

        .tf-switch, .view-switch {
          display: inline-flex;
          border: 1px solid var(--divider-color);
          border-radius: 8px;
          overflow: hidden;
          background: var(--secondary-background-color, rgba(127,127,127,0.06));
        }
        .tf-btn, .vs-btn {
          border: none; background: transparent; color: var(--secondary-text-color);
          padding: 6px 9px; font-size: 12px; font-weight: 600; cursor: pointer;
        }
        .tf-btn.active, .vs-btn.active { background: var(--primary-color); color: var(--text-primary-color, #fff); }

        .search, .select-sort {
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          border: 1px solid var(--divider-color);
          color: var(--primary-text-color);
          border-radius: 8px;
          padding: 6px 10px;
          font-size: 12px;
        }
        .search { width: 155px; max-width: 100%; }

        .filters { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
        .chip {
          border: 1px solid var(--divider-color); background: transparent;
          color: var(--primary-text-color); border-radius: 999px;
          padding: 4px 11px; font-size: 12px; cursor: pointer;
        }
        .chip.active { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }

        /* Multi-Column Stock Card Grid */
        .card-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(255px, 1fr));
          gap: 12px;
        }
        .stock-card {
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
          border: 1.5px solid var(--divider-color);
          border-radius: 14px;
          padding: 13px;
          cursor: pointer;
          display: flex;
          flex-direction: column;
          gap: 8px;
          transition: border-color 0.15s ease, transform 0.15s ease;
        }
        .stock-card.card-pl-pos {
          border-color: rgba(34,197,94,0.35);
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
        }
        .stock-card.card-pl-neg {
          border-color: rgba(239,68,68,0.35);
          background: var(--secondary-background-color, rgba(127,127,127,0.07));
        }
        .stock-card.card-heat-high .sc-meta,
        .stock-card.card-heat-high .sc-sub,
        .stock-card.card-heat-high .sc-note {
          color: var(--primary-text-color);
          opacity: 0.84;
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

        .sc-pl-bar {
          display: flex; justify-content: space-between; align-items: center; gap: 6px;
          padding: 6px 10px; border-radius: 9px; font-size: 12px;
          font-variant-numeric: tabular-nums;
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
        }
        .pl-bar-pos strong { color: #22c55e; }
        .pl-bar-neg strong { color: #ef4444; }
        .pl-bar-flat strong { color: var(--secondary-text-color); }

        .day-pill { font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums; padding: 3px 8px; border-radius: 8px; white-space: nowrap; }
        .pill-pos { background: var(--card-background-color); border: 1px solid rgba(34,197,94,0.45); color: #22c55e; }
        .pill-neg { background: var(--card-background-color); border: 1px solid rgba(239,68,68,0.45); color: #ef4444; }
        .pill-flat { background: var(--card-background-color); border: 1px solid var(--divider-color); color: var(--secondary-text-color); }

        .sc-chart {
          margin-top: 2px;
          padding: 7px 8px 6px;
          border-radius: 10px;
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
        }
        .chart-top-meta { display: flex; justify-content: space-between; align-items: center; font-size: 11px; margin-bottom: 3px; }
        .tf-pill {
          font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 5px;
          background: var(--card-background-color); border: 1px solid var(--divider-color);
          color: var(--secondary-text-color);
        }
        .area-chart { width: 100%; height: 54px; display: block; }
        .chart-axis {
          display: flex; justify-content: space-between; gap: 6px;
          font-size: 10px; color: var(--secondary-text-color);
          font-variant-numeric: tabular-nums; margin-top: 3px;
        }
        .chart-empty { font-size: 11px; color: var(--secondary-text-color); text-align: center; padding: 14px 0; }
        .sc-note { font-size: 11px; color: var(--secondary-text-color); line-height: 1.35; }
        .sc-foot { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; padding-top: 8px; border-top: 1px solid var(--divider-color); }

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

        /* v1.7.0 Makro-Barometer, Aufklappbare News/Whales & Neue Chancen */
        .macro-bar {
          display: flex;
          flex-wrap: wrap;
          gap: 6px;
          margin-top: 10px;
        }
        .macro-pill {
          font-size: 11px;
          padding: 4px 8px;
          border-radius: 8px;
          border: 1px solid var(--divider-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          color: var(--secondary-text-color);
          font-variant-numeric: tabular-nums;
          white-space: nowrap;
        }
        .macro-pill strong { color: var(--primary-text-color); }
        .macro-green { border-color: rgba(34,197,94,0.45); }
        .macro-amber { border-color: rgba(245,158,11,0.45); }
        .macro-red { border-color: rgba(239,68,68,0.50); }

        .news-drawer {
          margin-top: 10px;
          border: 1px solid var(--divider-color);
          border-radius: 10px;
          background: var(--secondary-background-color, rgba(127,127,127,0.06));
          overflow: hidden;
        }
        .news-toggle {
          width: 100%;
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 8px;
          padding: 9px 12px;
          background: transparent;
          border: none;
          color: var(--primary-text-color);
          font-size: 12px;
          text-align: left;
          cursor: pointer;
        }
        .news-toggle:hover { background: rgba(127,127,127,0.07); }
        .news-chev { font-size: 11px; color: var(--secondary-text-color); white-space: nowrap; font-weight: 600; }
        .news-drawer-body {
          padding: 4px 12px 12px;
          border-top: 1px solid var(--divider-color);
        }
        .whale-ki-box {
          margin: 6px 0 8px;
          padding: 8px 10px;
          border-radius: 8px;
          border: 1px solid rgba(168,85,247,0.35);
          background: rgba(168,85,247,0.07);
          font-size: 11.5px;
          color: var(--primary-text-color);
        }
        .whale-ki-title { font-weight: 700; margin-bottom: 4px; font-size: 11.5px; }
        .whale-ki-box ul { margin: 0; padding-left: 16px; line-height: 1.4; }
        .whale-ki-box li { margin-bottom: 2px; }

        .news-list {
          display: flex;
          flex-direction: column;
          gap: 5px;
          max-height: 330px;
          overflow-y: auto;
        }
        .news-item {
          display: grid;
          grid-template-columns: auto 1fr auto;
          align-items: center;
          gap: 8px;
          padding: 7px 9px;
          border-radius: 8px;
          border: 1px solid var(--divider-color);
          background: var(--card-background-color);
          color: var(--primary-text-color);
          text-decoration: none;
          font-size: 12px;
          transition: border-color 0.15s ease;
        }
        a.news-item:hover { border-color: var(--primary-color); }
        @media (max-width: 620px) {
          .news-item { grid-template-columns: 1fr; gap: 3px; }
        }
        .news-tag {
          font-size: 10px;
          font-weight: 700;
          padding: 2px 6px;
          border-radius: 6px;
          white-space: nowrap;
          justify-self: start;
        }
        .nt-whale { background: rgba(245,158,11,0.14); color: #f59e0b; border: 1px solid rgba(245,158,11,0.40); }
        .nt-crypto { background: rgba(168,85,247,0.14); color: #c084fc; border: 1px solid rgba(168,85,247,0.40); }
        .nt-market { background: rgba(59,130,246,0.12); color: #60a5fa; border: 1px solid rgba(59,130,246,0.35); }
        .news-title { font-weight: 500; line-height: 1.3; }
        .news-meta { font-size: 10.5px; color: var(--secondary-text-color); white-space: nowrap; }

        .chances-wrap { margin-top: 14px; }
        .chances-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
          gap: 9px;
        }
        .chance-card {
          padding: 10px 12px;
          border-radius: 10px;
          border: 1px solid rgba(59,130,246,0.35);
          background: var(--secondary-background-color, rgba(127,127,127,0.06));
        }
        .chance-head {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
          gap: 8px;
          font-size: 13px;
          color: var(--primary-text-color);
        }

        /* v1.7.1 Kauf-Signal = Türkis blinken · Verkauf-Signal = Rot pulsieren */
        .kpi-cyan { border-color: #06b6d4; background: rgba(6,182,212,0.16); color: #22d3ee; }
        .kpi-cyan .kpi-num { color: #22d3ee; }
        .accent-cyan { border-left-color: #06b6d4; }
        .b-cyan { color: #22d3ee; background: rgba(6,182,212,0.16); border-color: #06b6d4; }
        .summary-buy { border-color: #06b6d4; background: rgba(6,182,212,0.12); }

        @keyframes signalBuyBlink {
          0%, 100% {
            border-color: rgba(6, 182, 212, 1);
            box-shadow: 0 0 22px rgba(6, 182, 212, 0.72), inset 0 0 18px rgba(20, 184, 166, 0.34);
          }
          50% {
            border-color: rgba(6, 182, 212, 0.24);
            box-shadow: 0 0 4px rgba(6, 182, 212, 0.12), inset 0 0 3px rgba(20, 184, 166, 0.06);
          }
        }
        @keyframes signalSellPulse {
          0%, 100% {
            border-color: rgba(239, 68, 68, 0.55);
            box-shadow: 0 0 6px rgba(239, 68, 68, 0.22), inset 0 0 4px rgba(220, 38, 38, 0.10);
          }
          50% {
            border-color: rgba(239, 68, 68, 1);
            box-shadow: 0 0 24px rgba(239, 68, 68, 0.78), inset 0 0 20px rgba(220, 38, 38, 0.36);
          }
        }
        .signal-buy-blink {
          border-width: 2px !important;
          border-color: #06b6d4 !important;
          animation: signalBuyBlink 1.3s ease-in-out infinite;
        }
        .signal-sell-pulse {
          border-width: 2px !important;
          border-color: #ef4444 !important;
          animation: signalSellPulse 1.8s ease-in-out infinite;
        }
        @media (prefers-reduced-motion: reduce) {
          .signal-buy-blink, .signal-sell-pulse { animation: none; }
        }

        /* v2.0.0 Grafische Performance-Übersicht (Heute · Woche · Monat), Klumpen-Warnung & Live-Limit-Alarme */
        .perf-strip {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          gap: 8px;
          margin: 10px 0 8px;
        }
        @media (max-width: 520px) {
          .perf-strip { gap: 6px; }
        }
        .perf-card {
          padding: 8px 10px 9px;
          border-radius: 10px;
          border: 1px solid var(--divider-color);
          background: var(--secondary-background-color, rgba(127,127,127,0.08));
          font-variant-numeric: tabular-nums;
        }
        .perf-pos { border-color: rgba(34,197,94,0.42); background: linear-gradient(180deg, rgba(34,197,94,0.11) 0%, rgba(34,197,94,0.03) 100%); }
        .perf-neg { border-color: rgba(239,68,68,0.42); background: linear-gradient(180deg, rgba(239,68,68,0.11) 0%, rgba(239,68,68,0.03) 100%); }
        .perf-head {
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 4px;
          font-size: 10.5px;
          color: var(--secondary-text-color);
        }
        .perf-lbl { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .perf-pct { font-weight: 700; white-space: nowrap; }
        .perf-pos .perf-pct, .perf-pos .perf-eur { color: #22c55e; }
        .perf-neg .perf-pct, .perf-neg .perf-eur { color: #ef4444; }
        .perf-eur {
          font-size: 15px;
          font-weight: 800;
          margin: 3px 0 6px;
          line-height: 1.15;
          color: var(--primary-text-color);
        }
        @media (max-width: 520px) {
          .perf-eur { font-size: 13px; }
          .perf-card { padding: 7px 7px 8px; }
        }
        .perf-bar-track {
          position: relative;
          height: 6px;
          border-radius: 999px;
          background: rgba(127,127,127,0.22);
          overflow: hidden;
        }
        .perf-bar-mid {
          position: absolute;
          left: 50%;
          top: 0;
          bottom: 0;
          width: 1.5px;
          background: rgba(255,255,255,0.45);
          transform: translateX(-50%);
          z-index: 2;
        }
        .perf-bar-fill {
          position: absolute;
          top: 0;
          bottom: 0;
          border-radius: 999px;
        }
        .perf-pos .perf-bar-fill { background: linear-gradient(90deg, #16a34a, #4ade80); }
        .perf-neg .perf-bar-fill { background: linear-gradient(270deg, #dc2626, #f87171); }

        .klumpen-pill {
          margin-top: 7px;
          display: inline-block;
          font-size: 11px;
          padding: 3px 9px;
          border-radius: 8px;
          border: 1px solid rgba(245,158,11,0.48);
          background: rgba(245,158,11,0.11);
          color: var(--primary-text-color);
        }
        .limit-alarm-wrap {
          display: flex;
          flex-direction: column;
          gap: 6px;
          margin-top: 10px;
        }
        .limit-alarm-pill {
          padding: 8px 12px;
          border-radius: 10px;
          font-size: 12px;
          color: var(--primary-text-color);
        }
        .la-buy { background: rgba(6,182,212,0.14); }
        .la-stop { background: rgba(239,68,68,0.15); }
        .privacy-active {
          border-color: var(--primary-color) !important;
          background: rgba(59,130,246,0.18) !important;
        }
        .ext-name-link {
          color: inherit;
          text-decoration: none;
          display: inline-flex;
          align-items: center;
          gap: 3px;
          max-width: 100%;
          min-width: 0;
        }
        .ext-name-txt {
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          min-width: 0;
        }
        .ext-name-link:hover {
          color: var(--primary-color);
          text-decoration: underline;
        }
        .ext-ico {
          font-size: 10px;
          opacity: 0.55;
          flex-shrink: 0;
        }
        .ext-name-link:hover .ext-ico { opacity: 1; }
        .foot-actions {
          display: inline-flex;
          align-items: center;
          gap: 5px;
        }
        .mini-link {
          text-decoration: none;
          display: inline-flex;
          align-items: center;
        }
        .v40-lim-ok {
          color: #06b6d4;
          border-color: rgba(6,182,212,0.55);
          background: rgba(6,182,212,0.12);
          font-weight: 600;
        }
        .v40-lim-wait {
          color: #f59e0b;
          border-color: rgba(245,158,11,0.55);
          background: rgba(245,158,11,0.12);
          font-weight: 600;
        }
        .v40-lim-bad {
          color: #ef4444;
          border-color: rgba(239,68,68,0.45);
          background: rgba(239,68,68,0.10);
          font-weight: 600;
        }
        .rank-dimmed {
          opacity: 0.68;
        }
        .geo-alert-banner {
          margin-top: 8px;
          padding: 8px 11px;
          border-radius: 10px;
          font-size: 11.5px;
          line-height: 1.4;
          color: var(--primary-text-color);
        }
        .geo-high {
          border: 1px solid rgba(239,68,68,0.58);
          background: rgba(239,68,68,0.11);
        }
        .geo-mid {
          border: 1px solid rgba(245,158,11,0.50);
          background: rgba(245,158,11,0.09);
        }
        .geo-alert-ki {
          margin-top: 4px;
          color: var(--secondary-text-color);
        }
        .geo-ki-line {
          font-size: 11.5px;
          font-weight: 600;
          margin-bottom: 4px;
          color: var(--primary-text-color);
        }
        .nt-geo {
          color: #ef4444;
          border-color: rgba(239,68,68,0.45);
          background: rgba(239,68,68,0.10);
        }
      </style>
      <ha-card>${body}</ha-card>
    `;

    // Events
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
    this.shadowRoot.querySelectorAll("[data-range]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._selectRange(btn.getAttribute("data-range"));
      });
    });
    this.shadowRoot.querySelectorAll("[data-refresh]").forEach((btn) => {
      btn.addEventListener("click", (e) => this._triggerRefresh(e));
    });
    this.shadowRoot.querySelectorAll("[data-toggle-privacy]").forEach((btn) => {
      btn.addEventListener("click", (e) => this._togglePrivacyMode(e));
    });
    this.shadowRoot.querySelectorAll("[data-ai-run]").forEach((btn) => {
      btn.addEventListener("click", (e) => this._triggerAiReview(e));
    });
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
    this.shadowRoot.querySelectorAll("[data-ov-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._ovFilter = btn.getAttribute("data-ov-filter");
        this._render();
      });
    });
    this.shadowRoot.querySelectorAll("[data-toggle-news]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._newsOpen = !this._newsOpen;
        this._render();
      });
    });
    this.shadowRoot.querySelectorAll("[data-news-tab]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this._newsTab = btn.getAttribute("data-news-tab");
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
    this.shadowRoot.querySelectorAll("[data-ext-link]").forEach((a) => {
      a.addEventListener("click", (e) => e.stopPropagation());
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
