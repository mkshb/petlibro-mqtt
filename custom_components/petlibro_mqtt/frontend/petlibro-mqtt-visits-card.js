/* PETLIBRO visits card. Shipped with the PETLIBRO MQTT (local) integration and
 * served from /petlibro_mqtt/frontend/, so no dashboard resource is needed.
 * The recorded visits of one or all devices, one day at a time: thumbnails,
 * filters, a player inside the card. One file, no build step. */
const VISITS_VERSION = "0.1.0";
const VISITS_DOMAIN = "petlibro_mqtt";
const VISITS_TAG = "petlibro-mqtt-visits-card";
const VISITS_PAGE = 12;
// Signed URLs last 12 hours; the list is read again well before.
const VISITS_RELOAD_MS = 10 * 60000;

const VISITS_TEXT = {
  en: {
    title: "Visits", video: "1 video", videos: "{n} videos", today: "Today", yesterday: "Yesterday",
    prevDay: "Previous day", nextDay: "Next day", allDevices: "All devices", all: "All", detected: "Detected", more: "Show more",
    empty: "No videos yet.", emptyOff: "Turn on “Record visits” in the device's options, or press “Record video”.",
    recording: "Recording", manual: "Recorded by hand", interrupted: "Cut off by a restart",
    leadIn: "{n} s before the visit", older: "Older", newer: "Newer", download: "Download", delete: "Delete",
    close: "Close", confirmDelete: "Delete this video?", failed: "Failed", keep: "kept {n} days",
    cat: "Cat", urination: "Urine", defecation: "Stool", softStool: "Soft stool", wateryStool: "Watery stool",
    bloodyUrine: "Blood in urine", bloodyStool: "Blood in stool", worms: "Worms",
    before: "Before", after: "After", waste: "{n} g left", wasteHint: "Tare after minus before the visit (experimental)", unknownDevice: "Device",
    guess: "{n}?", guessHint: "The camera saw {n}, but the device gave the visit to no pet. It is not counted for {n}.",
    cfgDevice: "Device (empty: all)", cfgTitle: "Title (optional)",
  },
  de: {
    title: "Besuche", video: "1 Video", videos: "{n} Videos", today: "Heute", yesterday: "Gestern",
    prevDay: "Vorheriger Tag", nextDay: "Nächster Tag", allDevices: "Alle Geräte", all: "Alle", detected: "Erkannt", more: "Mehr anzeigen",
    empty: "Noch keine Videos.", emptyOff: "Schalte „Besuche aufnehmen“ in den Optionen des Geräts ein oder drücke „Video aufnehmen“.",
    recording: "Aufnahme läuft", manual: "Von Hand aufgenommen", interrupted: "Durch einen Neustart abgebrochen",
    leadIn: "{n} s vor dem Besuch", older: "Älter", newer: "Neuer", download: "Herunterladen", delete: "Löschen",
    close: "Schließen", confirmDelete: "Dieses Video löschen?", failed: "Fehlgeschlagen", keep: "{n} Tage aufbewahrt",
    cat: "Katze", urination: "Urin", defecation: "Kot", softStool: "Weicher Kot", wateryStool: "Wässriger Kot",
    bloodyUrine: "Blut im Urin", bloodyStool: "Blut im Kot", worms: "Würmer",
    before: "Vorher", after: "Nachher", waste: "{n} g hinterlassen", wasteHint: "Tara nach minus vor dem Besuch (experimentell)", unknownDevice: "Gerät",
    guess: "{n}?", guessHint: "Die Kamera hat {n} gesehen, das Gerät hat den Besuch aber keinem Haustier zugeordnet. Er zählt nicht für {n}.",
    cfgDevice: "Gerät (leer: alle)", cfgTitle: "Titel (optional)",
  },
};

// Detection types of the device and how they are shown.
// Detection types of the device (seen: cat, urination, soft_stool) and the
// app's findings; unknown ones are matched by their stem.
const DETECTIONS = {
  cat: ["cat", "mdi:cat"],
  urination: ["urination", "mdi:water"],
  soft_stool: ["softStool", "mdi:emoticon-poop"],
  watery_poop: ["wateryStool", "mdi:emoticon-poop"],
  bloody_pee: ["bloodyUrine", "mdi:alert-circle"],
  bloody_poop: ["bloodyStool", "mdi:alert-circle"],
  worms_in_poop: ["worms", "mdi:alert-circle"],
};
function detectionInfo(raw) {
  const name = String(raw).toLowerCase();
  if (DETECTIONS[name]) return DETECTIONS[name];
  if (/urin|pee/.test(name)) return ["urination", "mdi:water"];
  if (/stool|poop|fec/.test(name)) return [name.includes("_") ? name : "defecation", "mdi:emoticon-poop"];
  return [name, "mdi:paw"];
}

const vEsc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class PetlibroMqttVisitsCard extends HTMLElement {
  static getConfigElement() { return document.createElement(`${VISITS_TAG}-editor`); }
  static getStubConfig() { return {}; }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    this._items = null;
    this._devices = [];
    this._deviceOptions = [];
    this._days = [];
    // The day chosen; null: the newest day with visits, also when a new one starts.
    this._day = null;
    this._shownDay = null;
    this._seq = 0;
    this._shown = VISITS_PAGE;
    this._filter = { kind: "all", device: "" };
    this._open = null;
    this._watchKey = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._onChange(ev));
    this._render();
    this._load();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    // Read the list again when a recording starts or ends anywhere shown.
    const key = this._watched().map((id) => `${id}=${hass.states[id]?.state}`).join("|");
    if (key !== this._watchKey) {
      const changed = this._watchKey !== null;
      this._watchKey = key;
      if (changed) this._load();
      else this._render();
    }
    if (first) this._load();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), VISITS_RELOAD_MS);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._timer = null;
  }

  getCardSize() { return 8; }
  getGridOptions() { return { columns: 12, min_columns: 6 }; }

  get _lang() { return String(this._hass?.locale?.language || this._hass?.language || "en"); }
  get _t() { return VISITS_TEXT[this._lang.slice(0, 2)] || VISITS_TEXT.en; }
  get _tz() {
    return this._hass?.locale?.time_zone === "server" ? this._hass?.config?.time_zone : undefined;
  }

  // The recorder entities (recording now, last recording) of the shown devices.
  _watched() {
    const ids = [];
    for (const ent of Object.values(this._hass?.entities || {})) {
      if (!ent || ent.platform !== VISITS_DOMAIN) continue;
      if (!["recording", "last_recording"].includes(ent.translation_key)) continue;
      if (this._config?.device_id && ent.device_id !== this._config.device_id) continue;
      ids.push(ent.entity_id);
    }
    return ids.sort();
  }

  get _recordingNow() {
    return this._watched().some((id) => id.startsWith("binary_sensor.") && this._hass.states[id]?.state === "on");
  }

  // The visits of one day (the chosen one, else the newest) and the list of days.
  async _load() {
    if (!this._hass) return;
    const seq = ++this._seq; // a newer request wins
    const msg = { type: `${VISITS_DOMAIN}/recordings`, day: this._day || "latest" };
    const device = this._config?.device_id || this._filter.device;
    if (device) msg.device_id = device;
    let result;
    try {
      result = await this._hass.callWS(msg);
    } catch (err) {
      if (seq !== this._seq) return;
      this._error = err?.message || String(err);
      this._items = this._items || [];
      this._render();
      return;
    }
    if (seq !== this._seq) return;
    const days = result.days || [];
    if (this._day && !days.some((d) => d.day === this._day)) {
      // The chosen day is gone (deleted or cleaned up): back to the newest.
      this._day = null;
      this._load();
      return;
    }
    this._items = result.recordings || [];
    this._days = days;
    this._shownDay = result.day || null;
    this._devices = result.devices || [];
    if (!this._filter.device) this._deviceOptions = this._devices;
    this._error = null;
    if (this._open && !this._items.some((i) => i.id === this._open)) this._open = null;
    this._render();
  }

  _goto(day) {
    if (!day || day === this._shownDay) return;
    this._day = day === this._days[0]?.day ? null : day;
    this._shownDay = day;
    this._items = null;
    this._open = null;
    this._shown = VISITS_PAGE;
    this._filter.kind = "all";
    this._render();
    this._load();
  }

  // ── formatting ─────────────────────────────────────────────
  _date(iso) { const d = new Date(iso); return Number.isFinite(d.getTime()) ? d : null; }
  _time(item) {
    const d = this._date(item.start);
    return d ? d.toLocaleTimeString(this._lang, { hour: "2-digit", minute: "2-digit", timeZone: this._tz }) : "";
  }
  _dayLabel(day) {
    const t = this._t;
    const fmt = (d) => d.toLocaleDateString("sv-SE", { timeZone: this._tz });
    const now = new Date();
    if (day === fmt(now)) return t.today;
    if (day === fmt(new Date(now.getTime() - 86400000))) return t.yesterday;
    const d = new Date(`${day}T12:00:00`);
    return Number.isFinite(d.getTime())
      ? d.toLocaleDateString(this._lang, { weekday: "short", day: "numeric", month: "short" })
      : day;
  }
  _duration(seconds) {
    if (typeof seconds !== "number") return "";
    const s = Math.round(seconds);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  _size(bytes) {
    if (!bytes) return "0 MB";
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
  }
  _detections(item) {
    const seen = new Map();
    const named = this._pets(item).length > 0 || this._guesses(item).length > 0;
    for (const raw of item.detections || []) {
      const [key, icon] = detectionInfo(raw);
      // "Cat" says nothing more once the device named the cat.
      if (key === "cat" && named) continue;
      if (!seen.has(key)) seen.set(key, { label: this._t[key] || key.replace(/_/g, " "), icon });
    }
    return [...seen.values()];
  }
  _pets(item) { return (item.pets || []).map((p) => p?.name).filter(Boolean); }
  // The camera's matches when the device gave the visit to no pet: a guess.
  _guesses(item) {
    if (this._pets(item).length) return [];
    return (item.camera_pets || []).map((p) => p?.name).filter(Boolean);
  }
  _guessHint(names) { return this._t.guessHint.replaceAll("{n}", names.join(", ")); }

  // ── filtering ──────────────────────────────────────────────
  _filtered() {
    const { kind } = this._filter;
    return (this._items || []).filter((item) => {
      if (kind === "detected") return (item.detections || []).length > 0;
      if (kind.startsWith("pet:")) return this._pets(item).includes(kind.slice(4));
      return true;
    });
  }

  // ── rendering ──────────────────────────────────────────────
  _render() {
    if (!this.shadowRoot || !this._config) return;
    const t = this._t;
    const items = this._items;
    const recording = this._hass ? this._recordingNow : false;
    const count = this._devices.reduce((sum, d) => sum + (d.count || 0), 0);
    const usage = this._devices.reduce((sum, d) => sum + (d.usage || 0), 0);
    const keep = this._devices.length === 1 ? this._devices[0].keep_days : null;
    const sub = items ? [count === 1 ? t.video : t.videos.replace("{n}", count), this._size(usage), keep ? t.keep.replace("{n}", keep) : null].filter(Boolean).join(" · ") : "";
    const header = `
      <div class="head">
        <div class="titles"><div class="name">${vEsc(this._config.title || t.title)}</div><div class="sub">${vEsc(sub)}</div></div>
        ${recording ? `<span class="rec"><span class="recdot"></span>${vEsc(t.recording)}</span>` : ""}
      </div>`;

    let body;
    if (!items && !this._days.length) {
      body = `<div class="loading"><ha-circular-progress indeterminate size="small"></ha-circular-progress></div>`;
    } else if (!items) {
      body = this._filters() + `<div class="loading"><ha-circular-progress indeterminate size="small"></ha-circular-progress></div>`;
    } else if (this._open) {
      body = this._player();
    } else if (!this._days.length) {
      const off = this._devices.length && this._devices.every((d) => !d.enabled);
      body = `<div class="empty"><ha-icon icon="mdi:filmstrip-box-multiple"></ha-icon><div>${vEsc(t.empty)}</div>${off || !this._devices.length ? `<div class="hint">${vEsc(t.emptyOff)}</div>` : ""}</div>`;
    } else {
      body = this._filters() + this._grid();
    }
    const error = this._error ? `<div class="error">${vEsc(t.failed)}: ${vEsc(this._error)}</div>` : "";
    if (!this.shadowRoot.querySelector("ha-card")) {
      this.shadowRoot.innerHTML = `<style>${VISITS_STYLE}</style><ha-card><div class="top"></div><div class="body"></div></ha-card>`;
    }
    this.shadowRoot.querySelector(".top").innerHTML = header + error;
    // A playing video stays when the list is read again.
    const bodyEl = this.shadowRoot.querySelector(".body");
    const playing = bodyEl.querySelector("video")?.dataset.id;
    if (this._open && playing === this._open) return;
    bodyEl.innerHTML = body;
  }

  _filters() {
    const t = this._t;
    const items = this._items || [];
    const days = this._days;
    const index = days.findIndex((d) => d.day === this._shownDay);
    const older = index >= 0 ? days[index + 1] : undefined;
    const newer = index > 0 ? days[index - 1] : undefined;
    const pets = [...new Set(items.flatMap((i) => this._pets(i)))];
    const chip = (kind, label) =>
      `<button class="chip ${this._filter.kind === kind ? "sel" : ""}" data-kind="${vEsc(kind)}">${vEsc(label)}</button>`;
    const hasDetections = items.some((i) => (i.detections || []).length);
    const devices = this._deviceOptions;
    return `
      <div class="filters">
        <div class="daynav">
          <button class="nav" data-goto="${vEsc(older?.day || "")}" ${older ? "" : "disabled"} title="${vEsc(t.prevDay)}" aria-label="${vEsc(t.prevDay)}"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
          <select data-day aria-label="${vEsc(t.title)}">
            ${days.map((d) => `<option value="${vEsc(d.day)}" ${d.day === this._shownDay ? "selected" : ""}>${vEsc(`${this._dayLabel(d.day)} · ${d.count}`)}</option>`).join("")}
          </select>
          <button class="nav" data-goto="${vEsc(newer?.day || "")}" ${newer ? "" : "disabled"} title="${vEsc(t.nextDay)}" aria-label="${vEsc(t.nextDay)}"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
        </div>
        ${!this._config?.device_id && devices.length > 1 ? `
        <select data-device aria-label="${vEsc(t.allDevices)}">
          <option value="">${vEsc(t.allDevices)}</option>
          ${devices.map((d) => `<option value="${vEsc(d.device_id)}" ${d.device_id === this._filter.device ? "selected" : ""}>${vEsc(d.device)}</option>`).join("")}
        </select>` : ""}
        ${hasDetections || pets.length ? chip("all", t.all) : ""}
        ${hasDetections ? chip("detected", t.detected) : ""}
        ${pets.map((p) => chip(`pet:${p}`, p)).join("")}
      </div>`;
  }

  _grid() {
    const t = this._t;
    const items = this._filtered();
    const shown = items.slice(0, this._shown);
    const multi = this._deviceOptions.length > 1;
    let html = `<div class="grid">`;
    for (const item of shown) {
      const marks = this._detections(item).map((d) => `<ha-icon icon="${d.icon}" title="${vEsc(d.label)}"></ha-icon>`);
      if (item.trigger === "manual") marks.push(`<ha-icon icon="mdi:gesture-tap" title="${vEsc(t.manual)}"></ha-icon>`);
      if (item.trigger === "interrupted") marks.push(`<ha-icon icon="mdi:alert-outline" title="${vEsc(t.interrupted)}"></ha-icon>`);
      const pets = this._pets(item);
      const guesses = this._guesses(item);
      html += `
        <button class="tile" data-open="${vEsc(item.id)}" aria-label="${vEsc(`${this._dayLabel(item.day)} ${this._time(item)}`)}">
          ${item.thumbnail ? `<img loading="lazy" alt="" src="${vEsc(item.thumbnail)}">` : `<ha-icon class="nothumb" icon="mdi:filmstrip"></ha-icon>`}
          ${marks.length ? `<span class="marks">${marks.join("")}</span>` : ""}
          ${pets.length ? `<span class="pet">${vEsc(pets.join(", "))}</span>` : ""}
          ${guesses.length ? `<span class="pet guess" title="${vEsc(this._guessHint(guesses))}">${vEsc(this._t.guess.replace("{n}", guesses.join(", ")))}</span>` : ""}
          <span class="meta"><span class="where">${vEsc(this._time(item))}${multi ? ` · ${vEsc(item.device || "")}` : ""}</span><span>${vEsc(this._duration(item.duration))}</span></span>
        </button>`;
    }
    html += "</div>";
    if (items.length > shown.length) html += `<button class="more" data-more="1">${vEsc(t.more)}</button>`;
    return html;
  }

  _player() {
    const t = this._t;
    const items = this._filtered();
    const index = items.findIndex((i) => i.id === this._open);
    const item = items[index] || (this._items || []).find((i) => i.id === this._open);
    if (!item) return "";
    const newer = index > 0 ? items[index - 1] : null;
    const older = index >= 0 && index < items.length - 1 ? items[index + 1] : null;
    const tags = [
      ...this._detections(item).map((d) => `<span class="tag"><ha-icon icon="${d.icon}"></ha-icon>${vEsc(d.label)}</span>`),
      ...this._pets(item).map((p) => `<span class="tag"><ha-icon icon="mdi:cat"></ha-icon>${vEsc(p)}</span>`),
      ...this._guesses(item).map((p) => `<span class="tag guess" title="${vEsc(this._guessHint([p]))}"><ha-icon icon="mdi:cat"></ha-icon>${vEsc(t.guess.replace("{n}", p))}</span>`),
    ];
    if (typeof item.weight === "number") {
      const weight = item.weight >= 1000
        ? `${(item.weight / 1000).toLocaleString(this._lang, { maximumFractionDigits: 2 })} kg`
        : `${item.weight} g`;
      tags.push(`<span class="tag"><ha-icon icon="mdi:scale"></ha-icon>${vEsc(weight)}</span>`);
    }
    if (typeof item.waste === "number" && item.waste >= 1) {
      tags.push(`<span class="tag" title="${vEsc(t.wasteHint)}"><ha-icon icon="mdi:weight-gram"></ha-icon>${vEsc(t.waste.replace("{n}", Math.round(item.waste)))}</span>`);
    }
    if (item.trigger === "manual") tags.push(`<span class="tag"><ha-icon icon="mdi:gesture-tap"></ha-icon>${vEsc(t.manual)}</span>`);
    if (item.trigger === "interrupted") tags.push(`<span class="tag"><ha-icon icon="mdi:alert-outline"></ha-icon>${vEsc(t.interrupted)}</span>`);
    if (item.lead_in >= 1) tags.push(`<span class="tag"><ha-icon icon="mdi:history"></ha-icon>${vEsc(t.leadIn.replace("{n}", Math.round(item.lead_in)))}</span>`);
    const admin = !!this._hass?.user?.is_admin;
    return `
      <div class="player">
        <video data-id="${vEsc(item.id)}" controls autoplay playsinline muted preload="metadata" ${item.thumbnail ? `poster="${vEsc(item.thumbnail)}"` : ""} src="${vEsc(item.video)}"></video>
        <div class="info">
          <div class="when">${vEsc(this._dayLabel(item.day))}, ${vEsc(this._time(item))} · ${vEsc(this._duration(item.duration))}${this._devices.length > 1 ? ` · ${vEsc(item.device || "")}` : ""}</div>
          ${tags.length ? `<div class="tags">${tags.join("")}</div>` : ""}
        </div>
        ${item.before || item.after ? `<div class="shots">
          ${[["before", t.before], ["after", t.after]].filter(([k]) => item[k]).map(([k, label]) => `
            <a class="shot" href="${vEsc(item[k])}" target="_blank" rel="noopener"><img loading="lazy" alt="${vEsc(label)}" src="${vEsc(item[k])}"><span>${vEsc(label)}</span></a>`).join("")}
        </div>` : ""}
        <div class="controls">
          <button class="btn" data-open="${vEsc(newer?.id || "")}" ${newer ? "" : "disabled"}><ha-icon icon="mdi:chevron-left"></ha-icon>${vEsc(t.newer)}</button>
          <button class="btn" data-open="${vEsc(older?.id || "")}" ${older ? "" : "disabled"}>${vEsc(t.older)}<ha-icon icon="mdi:chevron-right"></ha-icon></button>
          <span class="spacer"></span>
          <a class="icon" href="${vEsc(item.video)}" download title="${vEsc(t.download)}" aria-label="${vEsc(t.download)}"><ha-icon icon="mdi:download"></ha-icon></a>
          ${admin ? `<button class="icon" data-delete="${vEsc(item.id)}" title="${vEsc(t.delete)}" aria-label="${vEsc(t.delete)}"><ha-icon icon="mdi:delete-outline"></ha-icon></button>` : ""}
          <button class="icon" data-close="1" title="${vEsc(t.close)}" aria-label="${vEsc(t.close)}"><ha-icon icon="mdi:close"></ha-icon></button>
        </div>
      </div>`;
  }

  // ── events ─────────────────────────────────────────────────
  _onClick(ev) {
    const el = ev.target.closest("[data-open],[data-close],[data-more],[data-kind],[data-delete],[data-goto]");
    if (!el || el.disabled) return;
    const d = el.dataset;
    if (d.goto !== undefined) { this._goto(d.goto); return; }
    if (d.open !== undefined) { if (d.open) { this._open = d.open; this._render(); } return; }
    if (d.close) { this._open = null; this._render(); return; }
    if (d.more) { this._shown += VISITS_PAGE; this._render(); return; }
    if (d.kind) { this._filter.kind = d.kind; this._shown = VISITS_PAGE; this._render(); return; }
    if (d.delete) this._delete(d.delete);
  }

  _onChange(ev) {
    if (ev.target?.dataset?.device !== undefined) {
      this._filter.device = ev.target.value;
      this._filter.kind = "all";
      this._day = null;
      this._items = null;
      this._open = null;
      this._shown = VISITS_PAGE;
      this._render();
      this._load();
    } else if (ev.target?.dataset?.day !== undefined) {
      this._goto(ev.target.value);
    }
  }

  async _delete(id) {
    if (!window.confirm(this._t.confirmDelete)) return;
    const items = this._filtered();
    const index = items.findIndex((i) => i.id === id);
    const next = items[index + 1] || items[index - 1];
    try {
      await this._hass.callWS({ type: `${VISITS_DOMAIN}/recordings/delete`, recording: id });
      this._open = next ? next.id : null;
      await this._load();
    } catch (err) {
      this.dispatchEvent(new CustomEvent("hass-notification", {
        bubbles: true, composed: true, detail: { message: `${this._t.failed}: ${err?.message || err}` },
      }));
    }
  }
}

const VISITS_STYLE = `
  ha-card { overflow: hidden; padding: 14px 16px 12px; }
  .top, .body { display: flex; flex-direction: column; gap: 12px; }
  .top { margin-bottom: 12px; }
  button { font: inherit; color: inherit; cursor: pointer; border: none; background: none; padding: 0; }
  button:disabled { opacity: 0.4; cursor: default; }
  .head { display: flex; align-items: center; gap: 12px; }
  .titles { flex: 1; min-width: 0; }
  .name { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; }
  .rec { display: flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 14px; font-size: 0.8em; font-weight: 500;
    color: var(--error-color, #db4437); background: rgba(219, 68, 55, 0.12); }
  .recdot { width: 8px; height: 8px; border-radius: 50%; background: var(--error-color, #db4437); animation: blink 1.2s infinite; }
  @keyframes blink { 50% { opacity: 0.25; } }
  .loading { display: flex; justify-content: center; padding: 24px; }
  .empty { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 20px 8px; text-align: center;
    color: var(--secondary-text-color); --mdc-icon-size: 40px; }
  .hint { font-size: 0.85em; max-width: 320px; }
  .error { color: var(--error-color, #db4437); font-size: 0.85em; }
  .filters { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; padding-bottom: 2px; }
  .filters::-webkit-scrollbar { display: none; }
  select { font: inherit; font-size: 0.85em; color: var(--primary-text-color); background: var(--secondary-background-color);
    border: none; border-radius: 16px; padding: 6px 10px; flex: none; }
  .chip { flex: none; padding: 6px 12px; border-radius: 16px; font-size: 0.85em; background: var(--secondary-background-color);
    color: var(--secondary-text-color); white-space: nowrap; }
  .chip.sel { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .daynav { display: flex; align-items: center; gap: 2px; flex: none; }
  .nav { width: 32px; height: 32px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    color: var(--secondary-text-color); }
  .nav:hover:not(:disabled) { background: var(--secondary-background-color); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
  .tile { position: relative; aspect-ratio: 16 / 9; border-radius: 10px; overflow: hidden; background: #2a2f36; color: #fff; }
  .tile img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
  .tile .nothumb { position: absolute; inset: 0; margin: auto; width: 32px; height: 32px; color: #b7bec8; }
  .tile::after { content: ""; position: absolute; inset: 55% 0 0; background: linear-gradient(transparent, rgba(0, 0, 0, 0.65)); }
  .meta { position: absolute; left: 8px; right: 8px; bottom: 6px; z-index: 1; display: flex; justify-content: space-between; gap: 6px;
    font-size: 0.8em; font-weight: 500; white-space: nowrap; overflow: hidden; }
  .meta .where { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .marks { position: absolute; left: 6px; top: 6px; z-index: 1; display: flex; gap: 2px; padding: 2px 4px; border-radius: 8px;
    background: rgba(0, 0, 0, 0.55); --mdc-icon-size: 16px; }
  .pet { position: absolute; right: 6px; top: 6px; z-index: 1; padding: 2px 8px; border-radius: 8px; font-size: 0.75em;
    background: rgba(0, 0, 0, 0.55); max-width: 60%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .guess { opacity: 0.75; font-style: italic; }
  .more { align-self: center; padding: 8px 16px; border-radius: 18px; border: 1px solid var(--primary-color); color: var(--primary-color);
    font-weight: 500; }
  .player { display: flex; flex-direction: column; gap: 10px; }
  video { width: 100%; aspect-ratio: 16 / 9; border-radius: 10px; background: #000; display: block; }
  .when { font-weight: 500; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
  .tag { display: flex; align-items: center; gap: 4px; padding: 3px 10px; border-radius: 12px; font-size: 0.8em;
    background: var(--secondary-background-color); color: var(--secondary-text-color); --mdc-icon-size: 16px; }
  .shots { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .shot { position: relative; display: block; aspect-ratio: 16 / 9; border-radius: 8px; overflow: hidden; background: #2a2f36; }
  .shot img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .shot span { position: absolute; left: 6px; bottom: 4px; padding: 1px 8px; border-radius: 8px; font-size: 0.75em; color: #fff;
    background: rgba(0, 0, 0, 0.55); }
  .controls { display: flex; align-items: center; gap: 6px; }
  .btn { display: flex; align-items: center; gap: 2px; padding: 6px 10px 6px 6px; border-radius: 18px;
    background: var(--secondary-background-color); font-size: 0.85em; font-weight: 500; }
  .spacer { flex: 1; }
  .icon { width: 40px; height: 40px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    color: var(--secondary-text-color); text-decoration: none; }
  .icon:hover, .btn:hover:not(:disabled), .chip:hover { filter: brightness(0.95); }
`;

class PetlibroMqttVisitsCardEditor extends HTMLElement {
  setConfig(config) { this._config = { ...(config || {}) }; this._render(); }
  set hass(hass) { this._hass = hass; this._render(); }

  _render() {
    if (!this._hass || !this._config) return;
    const t = VISITS_TEXT[String(this._hass.locale?.language || "en").slice(0, 2)] || VISITS_TEXT.en;
    const created = !this._form;
    if (created) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (s) => ({ device_id: t.cfgDevice, title: t.cfgTitle }[s.name]);
      this._form.addEventListener("value-changed", (ev) => {
        const config = { ...this._config, ...ev.detail.value };
        for (const key of ["device_id", "title"]) if (!config[key]) delete config[key];
        this._config = config;
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      });
    }
    this._form.hass = this._hass;
    this._form.data = this._config;
    this._form.schema = [
      { name: "device_id", selector: { device: { filter: { integration: VISITS_DOMAIN } } } },
      { name: "title", selector: { text: {} } },
    ];
    if (created) this.appendChild(this._form);
  }
}

if (!customElements.get(VISITS_TAG)) {
  customElements.define(VISITS_TAG, PetlibroMqttVisitsCard);
  customElements.define(`${VISITS_TAG}-editor`, PetlibroMqttVisitsCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: VISITS_TAG,
    name: "PETLIBRO visits (MQTT)",
    description: "Recorded visits of PETLIBRO devices, one day at a time: thumbnails, filters and a player",
    preview: true,
  });
  console.info(`%c PETLIBRO-MQTT-VISITS-CARD %c ${VISITS_VERSION} `, "background:#0277bd;color:#fff", "");
}
