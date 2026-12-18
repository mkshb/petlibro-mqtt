/* PETLIBRO MQTT (local): petlibro-mqtt-fountain-card. Built from frontend-src/src/petlibro-mqtt-fountain-card.ts,
 * do not edit here: change the source and run `npm run build` in frontend-src/. */

// src/shared/util.ts
var DOMAIN = "petlibro_mqtt";
var ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
var esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ENTITIES[c] ?? c);
var language = (hass) => String(hass?.locale?.language || hass?.language || "en");
function texts(table, lang) {
  return table[lang.slice(0, 2)] ?? table.en;
}
function relativeTime(iso, lang) {
  const diff = (Date.parse(String(iso)) - Date.now()) / 1e3;
  if (!Number.isFinite(diff)) return "";
  const rtf = new Intl.RelativeTimeFormat(lang, { numeric: "auto" });
  const units = [["day", 86400], ["hour", 3600], ["minute", 60]];
  for (const [unit, seconds] of units) {
    if (Math.abs(diff) >= seconds) return rtf.format(Math.round(diff / seconds), unit);
  }
  return rtf.format(0, "minute");
}
function fire(element, type, detail) {
  element.dispatchEvent(new CustomEvent(type, { bubbles: true, composed: true, detail }));
}
function registerCard(info) {
  if (customElements.get(info.tag)) return;
  customElements.define(info.tag, info.card);
  customElements.define(`${info.tag}-editor`, info.editor);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: info.tag, name: info.name, description: info.description, preview: true });
  console.info(`%c ${info.tag.toUpperCase()} %c ${info.version} `, "background:#0277bd;color:#fff", "");
}

// src/shared/editor.ts
var FormEditor = class extends HTMLElement {
  _config;
  _hass;
  _form;
  /** Whether a field's value counts as empty (then it is left out). */
  isEmpty(_name, value) {
    return !value;
  }
  setConfig(config) {
    this._config = { ...config || {} };
    this._render();
  }
  set hass(hass) {
    this._hass = hass;
    this._render();
  }
  _render() {
    if (!this._hass || !this._config) return;
    const hass = this._hass;
    const created = !this._form;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (field) => this.label(field.name, language(this._hass));
      this._form.addEventListener("value-changed", (ev) => {
        const value = ev.detail.value;
        const config = { ...this._config, ...value };
        for (const field of this.schema(hass)) {
          if (this.isEmpty(field.name, config[field.name])) delete config[field.name];
        }
        this._config = config;
        fire(this, "config-changed", { config });
      });
    }
    this._form.hass = hass;
    this._form.data = this._config;
    this._form.schema = this.schema(hass);
    if (created) this.appendChild(this._form);
  }
};

// src/petlibro-mqtt-fountain-card.ts
var CARD_VERSION = "0.1.0";
var CARD_TAG = "petlibro-mqtt-fountain-card";
var ROLES = {
  weight: ["sensor", "water_weight"],
  waterAmount: ["sensor", "water_amount"],
  waterLevel: ["sensor", "water_level"],
  battery: ["sensor", "battery"],
  batteryState: ["sensor", "battery_state"],
  lastSeen: ["sensor", "last_presence"],
  filter: ["sensor", "filter_replacement"],
  removed: ["binary_sensor", "water_container_removed"],
  plugged: ["binary_sensor", "plugged_in"],
  pump: ["switch", "pump"],
  light: ["switch", "light"],
  filterLight: ["switch", "filter_reminder"],
  lowWater: ["number", "low_water_threshold"],
  filterInterval: ["number", "filter_interval"],
  filterReset: ["button", "filter_reset"],
  cleaning: ["sensor", "cleaning_due"],
  cleaningInterval: ["number", "cleaning_interval"],
  cleaningReset: ["button", "cleaning_reset"],
  calibrate: ["button", "calibrate_scale"],
  pumpMode: ["select", "pump_mode"],
  lightMode: ["select", "light_mode"],
  lightStart: ["time", "light_start"],
  lightEnd: ["time", "light_end"]
};
var FOUNTAIN_MARKER = "sensor:water_weight";
var BAD = /* @__PURE__ */ new Set(["unavailable", "unknown", ""]);
var LOW_BATTERY = 20;
var EN = {
  water: "Water",
  battery: "Battery",
  filter: "Filter",
  cleaning: "Cleaning",
  ok: "OK",
  unknown: "Unknown",
  due: "Due",
  inDays: "in {n} d",
  today: "today",
  removed: "Removed",
  charging: "Charging",
  lastSeen: "Last visit {t}",
  noVisit: "No visit seen yet",
  offline: "Offline",
  pump: "Pump",
  light: "Light",
  isOn: "on",
  isOff: "off",
  flowing: "Flowing",
  stopped: "Pump off",
  containerOff: "Water container removed",
  onBattery: "On battery",
  noDevice: "No PETLIBRO fountain found.",
  cfgDevice: "Device",
  cfgName: "Name (optional)",
  cfgImage: "Picture URL (optional)",
  gPump: "Pump",
  gLight: "Light",
  gDevice: "Device",
  mode: "Mode",
  enabled: "Enabled",
  hours: "Hours",
  start: "Start",
  end: "End",
  filterChange: "Filter change",
  every: "every",
  calibrate: "Calibrate",
  liftFirst: "Lift the water container off the scale first",
  low: "low",
  tooLow: "too low",
  noWater: "Too little water, pump off",
  reset: "Reset"
};
var DE = {
  water: "Wasser",
  battery: "Akku",
  filter: "Filter",
  cleaning: "Reinigung",
  ok: "OK",
  unknown: "Unbekannt",
  due: "Fällig",
  inDays: "in {n} T.",
  today: "heute",
  removed: "Abgenommen",
  charging: "Lädt",
  lastSeen: "Zuletzt besucht {t}",
  noVisit: "Noch kein Besuch gesehen",
  offline: "Offline",
  pump: "Pumpe",
  light: "Licht",
  isOn: "an",
  isOff: "aus",
  flowing: "Wasser fließt",
  stopped: "Pumpe aus",
  containerOff: "Wasserbehälter abgenommen",
  onBattery: "Akkubetrieb",
  noDevice: "Kein PETLIBRO-Brunnen gefunden.",
  cfgDevice: "Gerät",
  cfgName: "Name (optional)",
  cfgImage: "Bild-URL (optional)",
  gPump: "Pumpe",
  gLight: "Licht",
  gDevice: "Gerät",
  mode: "Modus",
  enabled: "Aktiv",
  hours: "Zeitraum",
  start: "Beginn",
  end: "Ende",
  filterChange: "Filterwechsel",
  every: "alle",
  calibrate: "Kalibrieren",
  liftFirst: "Erst den Wasserbehälter von der Waage nehmen",
  low: "wenig",
  tooLow: "zu wenig",
  noWater: "Zu wenig Wasser, Pumpe aus",
  reset: "Zurücksetzen"
};
var TEXT = { en: EN, de: DE };
var scheduled = (c) => c.is("lightMode", "schedule");
var INTERVAL_RESET = { filterInterval: "filterReset", cleaningInterval: "cleaningReset" };
var GROUPS = [
  ["gPump", [
    ["pumpMode", "select", void 0, "mode"]
  ]],
  ["gLight", [
    ["lightMode", "select", void 0, "hours"],
    ["lightStart", "time", scheduled, "start"],
    ["lightEnd", "time", scheduled, "end"]
  ]],
  ["gDevice", [
    ["lowWater", "number"],
    ["filterLight", "toggle"],
    ["filterInterval", "interval", void 0, "filterChange"],
    ["cleaningInterval", "interval", void 0, "cleaning"],
    ["calibrate", "press"]
  ]]
];
var domainOf = (entityId) => String(entityId || "").split(".")[0] ?? "";
function fountainDevices(hass) {
  const devices = [];
  for (const ent of Object.values(hass?.entities || {})) {
    if (!ent || ent.platform !== DOMAIN || !ent.device_id) continue;
    if (`${domainOf(ent.entity_id)}:${ent.translation_key}` === FOUNTAIN_MARKER && !devices.includes(ent.device_id)) devices.push(ent.device_id);
  }
  return devices;
}
function mapEntities(hass, deviceId) {
  const byKey = {};
  for (const ent of Object.values(hass?.entities || {})) {
    if (!ent || ent.platform !== DOMAIN || ent.device_id !== deviceId || !ent.translation_key) continue;
    byKey[`${domainOf(ent.entity_id)}:${ent.translation_key}`] = ent.entity_id;
  }
  const map = {};
  for (const [role, [domain, key]] of Object.entries(ROLES)) {
    const id = byKey[`${domain}:${key}`];
    if (id) map[role] = id;
  }
  return map;
}
var PetlibroMqttFountainCard = class extends HTMLElement {
  _config;
  _hass;
  _deviceId;
  _map = null;
  _last = null;
  _online = false;
  static getConfigElement() {
    return document.createElement(`${CARD_TAG}-editor`);
  }
  static getStubConfig(hass) {
    const [deviceId] = fountainDevices(hass);
    return deviceId ? { device_id: deviceId } : {};
  }
  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    this._map = null;
    this._last = null;
    this._render();
  }
  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    const deviceId = this._config.device_id || fountainDevices(hass)[0];
    if (deviceId !== this._deviceId || !this._map) {
      this._deviceId = deviceId;
      this._map = deviceId ? mapEntities(hass, deviceId) : {};
      this._last = null;
    }
    const watched = [hass.formatEntityState, hass.locale, ...Object.values(this._map).map((id) => hass.states[id])];
    if (this._last && watched.length === this._last.length && watched.every((s, i) => s === this._last?.[i])) return;
    this._last = watched;
    this._render();
  }
  getCardSize() {
    return 8;
  }
  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }
  get _lang() {
    return language(this._hass);
  }
  get _t() {
    return texts(TEXT, this._lang);
  }
  _st(role) {
    const id = this._map?.[role];
    return id ? this._hass?.states[id] : void 0;
  }
  on(role) {
    return this._st(role)?.state === "on";
  }
  is(role, value) {
    return this._st(role)?.state === value;
  }
  _ok(role) {
    const s = this._st(role);
    return !!s && !BAD.has(s.state);
  }
  _fmt(role, state) {
    const s = this._st(role);
    if (!s) return "";
    try {
      return this._hass?.formatEntityState?.(s, state) ?? state ?? s.state;
    } catch {
      return state ?? s.state;
    }
  }
  // The entity's name in the user's language (see the Luma card).
  _name(role) {
    const s = this._st(role);
    if (!s) return "";
    const [domain, key] = ROLES[role];
    const translated = this._hass?.localize?.(`component.${DOMAIN}.entity.${domain}.${key}.name`);
    if (translated) return translated;
    const full = s.attributes?.friendly_name || this._map?.[role] || "";
    const device = this._deviceId ? this._hass?.devices?.[this._deviceId] : void 0;
    for (const prefix of [device?.name_by_user, device?.name]) {
      if (prefix && full.startsWith(`${prefix} `)) return full.slice(prefix.length + 1);
    }
    return full;
  }
  // Known on/off of a binary sensor, null while unknown or unavailable.
  _flag(role) {
    const state = this._st(role)?.state;
    return state === "on" ? true : state === "off" ? false : null;
  }
  // ── building blocks ────────────────────────────────────────
  _tile(role, label, value, warn, unknown = false) {
    if (!this._map?.[role]) return "";
    return `<button class="tile ${warn ? "warn" : ""} ${unknown ? "unknown" : ""}" data-info="${role}">
      <span class="tlabel">${esc(label)}</span><span class="tvalue">${esc(value)}</span></button>`;
  }
  // A switch as a big button: filled while on; pressing it switches.
  _action(role, label, icon) {
    if (!this._map?.[role]) return "";
    const isOn = this.on(role);
    const usable = this._online && this._ok(role);
    const state = this._ok(role) ? isOn ? this._t.isOn : this._t.isOff : "–";
    return `<button class="action ${isOn ? "on" : ""}" data-toggle="${role}" aria-pressed="${isOn}" ${usable ? "" : "disabled"}>
      <ha-icon icon="${icon}"></ha-icon>${esc(label)} <span class="astate">${esc(state)}</span></button>`;
  }
  // Unavailable (disabled) while offline, unless kept in Home Assistant.
  _number(role, label, dis, cls = "") {
    const s = this._st(role);
    const a = s?.attributes || {};
    const value = parseFloat(s?.state ?? "");
    return `<input type="number" class="${cls}" data-number="${role}" aria-label="${label}" min="${esc(a.min ?? "")}" max="${esc(a.max ?? "")}" step="${esc(a.step ?? 1)}" value="${esc(Number.isFinite(value) ? value : "")}" ${dis}>
        <span class="runit">${esc(a.unit_of_measurement ?? "")}</span>`;
  }
  // A button's state is when it was last pressed: unknown until then. One
  // that sends to the fountain is unavailable while it is offline.
  // Calibrating needs the container off the scale, as in the app.
  _press(role) {
    const s = this._st(role);
    if (!s) return "";
    const calibrate = role === "calibrate";
    const usable = s.state !== "unavailable" && (!calibrate || this._flag("removed") === true);
    const hint = calibrate && !usable ? ` title="${esc(this._t.liftFirst)}"` : "";
    return `<button class="press" data-press="${role}" aria-label="${esc(this._name(role))}"${hint} ${usable ? "" : "disabled"}>${esc(calibrate ? this._t.calibrate : this._t.reset)}</button>`;
  }
  _row(role, kind, short) {
    const s = this._st(role);
    if (!s) return "";
    const label = esc(short && this._t[short] || this._name(role));
    const dis = this._ok(role) ? "" : "disabled";
    let control = "";
    if (kind === "toggle") {
      const isOn = s.state === "on";
      control = `<button class="switch ${isOn ? "on" : ""}" role="switch" aria-checked="${isOn}" aria-label="${label}" data-toggle="${role}" ${dis}><span></span></button>`;
    } else if (kind === "select") {
      const opts = s.attributes?.options || [];
      control = `<select data-select="${role}" aria-label="${label}" ${dis}>${opts.map((o) => `<option value="${esc(o)}" ${s.state === o ? "selected" : ""}>${esc(this._fmt(role, o))}</option>`).join("")}</select>`;
    } else if (kind === "number") {
      control = this._number(role, label, dis);
    } else if (kind === "press") {
      control = this._press(role);
    } else if (kind === "interval") {
      const reset = INTERVAL_RESET[role];
      control = `<span class="rhint">${esc(this._t.every)}</span>${this._number(role, esc(this._name(role)), dis, "days")}${reset ? this._press(reset) : ""}`;
    } else if (kind === "time") {
      control = `<input type="time" data-time="${role}" aria-label="${label}" value="${esc(BAD.has(s.state) ? "" : s.state.slice(0, 5))}" ${dis}>`;
    }
    return `<div class="row"><span class="rlabel">${label}</span>${control}</div>`;
  }
  _render() {
    if (!this.shadowRoot) {
      const root2 = this.attachShadow({ mode: "open" });
      root2.addEventListener("click", (ev) => this._onClick(ev));
      root2.addEventListener("change", (ev) => this._onChange(ev));
    }
    const root = this.shadowRoot;
    if (!this._hass || !this._config) return;
    const map = this._map ?? {};
    const t = this._t;
    if (!this._deviceId) {
      root.innerHTML = `<style>${STYLE}</style><ha-card><div class="empty">${esc(t.noDevice)}</div></ha-card>`;
      return;
    }
    const device = this._hass.devices?.[this._deviceId];
    const name = this._config.name || device?.name_by_user || device?.name || "Dockstream";
    const weight = this._st("weight");
    this._online = !!weight && weight.state !== "unavailable";
    const removed = this._flag("removed") === true;
    const pumpOn = this.on("pump");
    const waterLevel = removed ? void 0 : this._st("waterLevel")?.state;
    const tooLow = waterLevel === "too_low";
    const low = tooLow || waterLevel === "low";
    const picture = this._config.image ? `<img src="${esc(this._config.image)}" alt="">` : `<div class="drop"><ha-icon icon="${removed ? "mdi:cup-off-outline" : "mdi:water"}"></ha-icon></div>`;
    const dot = !this._online ? "off" : removed ? "warn" : tooLow ? "err" : pumpOn ? "busy" : "ok";
    const stateText = !this._online ? t.offline : removed ? t.containerOff : tooLow ? t.noWater : pumpOn ? t.flowing : t.stopped;
    const stateInfo = removed ? "removed" : tooLow ? "waterLevel" : "pump";
    const unplugged = this._flag("plugged") === false;
    const hero = `
      <div class="pic ${this._config.image ? "photo" : ""}">
        ${picture}
        <div class="chips">
          <button class="chip state" data-info="${stateInfo}"><span class="dot ${dot}"></span>${esc(stateText)}</button>
          ${this._online && unplugged ? `<button class="chip power" data-info="plugged"><ha-icon icon="mdi:battery-outline"></ha-icon>${esc(t.onBattery)}</button>` : ""}
        </div>
      </div>`;
    const seen = this._st("lastSeen");
    const sub = !this._online ? t.offline : seen && !BAD.has(seen.state) ? t.lastSeen.replace("{t}", relativeTime(seen.state, this._lang)) : t.noVisit;
    const head = `
      <div class="head">
        <div class="titles"><div class="name">${esc(name)}</div><div class="sub" data-info="lastSeen">${esc(sub)}</div></div>
      </div>`;
    const waterRole = map.waterAmount ? "waterAmount" : "weight";
    const water = this._st(waterRole);
    const grams = water && !BAD.has(water.state) ? this._fmt(waterRole) : null;
    const waterValue = removed ? t.removed : grams === null ? t.unknown : low ? `${grams} · ${tooLow ? t.tooLow : t.low}` : grams;
    const level = Number(this._st("battery")?.state);
    const charging = this.is("batteryState", "charging");
    const batteryValue = Number.isFinite(level) && this._ok("battery") ? `${Math.round(level)} %${charging ? ` · ${t.charging}` : ""}` : t.unknown;
    const due = (role) => {
      const d = this._st(role);
      if (!d || BAD.has(d.state)) return ["–", false];
      const days = Math.ceil((new Date(d.state).getTime() - Date.now()) / 864e5);
      return [days < 0 ? t.due : days === 0 ? t.today : t.inDays.replace("{n}", String(days)), days <= 7];
    };
    const [filterValue, filterWarn] = due("filter");
    const [cleaningValue, cleaningWarn] = due("cleaning");
    const tiles = `
      <div class="tiles ${map.cleaning ? "four" : ""}">
        ${this._tile(waterRole, t.water, waterValue, removed || low, !removed && grams === null)}
        ${this._tile("battery", t.battery, batteryValue, Number.isFinite(level) && level < LOW_BATTERY && !charging, batteryValue === t.unknown)}
        ${this._tile("filter", t.filter, filterValue, filterWarn)}
        ${this._tile("cleaning", t.cleaning, cleaningValue, cleaningWarn)}
      </div>`;
    const actions = `<div class="actions">${this._action("pump", t.pump, "mdi:water-pump")}${this._action("light", t.light, "mdi:lightbulb-outline")}</div>`;
    const rows = GROUPS.map(([title, groupRows]) => {
      const shown = groupRows.filter(([role, , cond]) => map[role] && (!cond || cond(this))).map(([role, kind, , short]) => this._row(role, kind, short)).join("");
      return shown ? `<div class="group">${esc(t[title])}</div>${shown}` : "";
    }).join("");
    root.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        ${hero}
        <div class="body">
          ${head}
          ${tiles}
          ${actions}
          <div class="rows">${rows}</div>
        </div>
      </ha-card>`;
  }
  async _call(domain, service, data) {
    try {
      await this._hass?.callService(domain, service, data);
    } catch {
    }
  }
  _onClick(ev) {
    const el = ev.target?.closest("[data-toggle],[data-press],[data-info]");
    if (!el || el.disabled) return;
    const d = el.dataset;
    const map = this._map ?? {};
    if (d.toggle && map[d.toggle]) {
      void this._call("switch", this.on(d.toggle) ? "turn_off" : "turn_on", { entity_id: map[d.toggle] });
    } else if (d.press && map[d.press]) {
      void this._call("button", "press", { entity_id: map[d.press] });
    } else if (d.info && map[d.info]) {
      fire(this, "hass-more-info", { entityId: map[d.info] });
    }
  }
  _onChange(ev) {
    const el = ev.target;
    const d = el?.dataset || {};
    const map = this._map ?? {};
    if (!el) return;
    if (d.select && map[d.select]) {
      void this._call("select", "select_option", { entity_id: map[d.select], option: el.value });
    } else if (d.number && map[d.number] && el.value !== "") {
      void this._call("number", "set_value", { entity_id: map[d.number], value: Number(el.value) });
    } else if (d.time && map[d.time] && el.value) {
      void this._call("time", "set_value", { entity_id: map[d.time], time: `${el.value.slice(0, 5)}:00` });
    }
  }
};
var STYLE = `
  ha-card { overflow: hidden; }
  .empty { padding: 16px; color: var(--secondary-text-color); }
  button { font: inherit; color: inherit; cursor: pointer; border: none; background: none; padding: 0; }
  button:disabled, select:disabled, input:disabled { opacity: 0.45; cursor: default; }
  .pic { position: relative; height: 72px; overflow: hidden;
    background: linear-gradient(160deg, #4fc3f7 0%, #0288d1 55%, #01579b 100%); }
  .pic.photo { height: auto; aspect-ratio: 16 / 9; }
  .pic img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
  .drop { position: absolute; right: 16px; top: 0; bottom: 0; display: flex; align-items: center;
    color: rgba(255, 255, 255, 0.85); --mdc-icon-size: 40px; }
  .chips { position: absolute; left: 12px; right: 68px; top: 0; bottom: 0; display: flex; flex-wrap: wrap; align-items: center;
    align-content: center; gap: 6px; }
  .pic.photo .chips { right: 12px; bottom: auto; top: 12px; }
  .chip { display: flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 14px;
    background: rgba(0, 0, 0, 0.45); color: #fff; font-size: 0.8em; --mdc-icon-size: 16px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .dot.ok { background: var(--success-color, #43a047); }
  .dot.busy { background: #b3e5fc; }
  .dot.warn { background: var(--warning-color, #ffa600); }
  .dot.err { background: var(--error-color, #db4437); }
  .dot.off { background: var(--disabled-color, #9e9e9e); }
  .body { padding: 14px 16px 12px; display: flex; flex-direction: column; gap: 12px; }
  .head { display: flex; align-items: center; gap: 12px; }
  .titles { flex: 1; min-width: 0; }
  .name { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; cursor: pointer; }
  .tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .tiles.four { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tile { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 10px 12px; border-radius: 10px;
    background: var(--secondary-background-color); text-align: left; }
  .tlabel { font-size: 0.75em; color: var(--secondary-text-color); }
  .tvalue { font-weight: 500; color: var(--success-color, #2e7d32); }
  .tile.warn .tvalue { color: var(--warning-color, #e65100); }
  .tile.unknown .tvalue { color: var(--secondary-text-color); }
  .actions { display: flex; gap: 8px; }
  .action { flex: 1; min-height: 44px; border-radius: 22px; border: 1px solid var(--primary-color); color: var(--primary-color); font-weight: 500;
    display: flex; align-items: center; justify-content: center; gap: 6px; --mdc-icon-size: 20px; }
  .action.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .astate { font-weight: 400; opacity: 0.85; }
  .rows { display: flex; flex-direction: column; }
  .group { margin: 16px 0 2px; font-size: 0.75em; font-weight: 500; letter-spacing: 0.04em; text-transform: uppercase;
    color: var(--secondary-text-color); }
  .group:first-child { margin-top: 4px; }
  .row { display: flex; align-items: center; gap: 12px; min-height: 46px; border-top: 1px solid var(--divider-color); }
  .group + .row { border-top: none; }
  .rlabel { flex: 1; min-width: 0; font-size: 0.95em; }
  .switch { width: 40px; height: 24px; border-radius: 12px; position: relative; flex: none; background: var(--disabled-color, #bdbdbd); }
  .switch span { position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #fff; transition: left 0.15s; }
  .switch.on { background: var(--primary-color); }
  .switch.on span { left: 19px; }
  select, input[type="time"], input[type="number"] { font: inherit; font-size: 0.9em; color: var(--primary-text-color); background: var(--secondary-background-color);
    border: none; border-radius: 8px; padding: 6px 8px; max-width: 55%; }
  input[type="number"] { width: 4.5em; text-align: right; }
  input[type="number"].days { width: 2.8em; }
  .runit { font-size: 0.9em; color: var(--secondary-text-color); margin-left: -6px; }
  .rhint { font-size: 0.9em; color: var(--secondary-text-color); margin-right: -6px; }
  .press { font-size: 0.9em; padding: 6px 12px; border-radius: 8px; color: var(--primary-color); background: var(--secondary-background-color); }
`;
var PetlibroMqttFountainCardEditor = class extends FormEditor {
  schema() {
    return [
      { name: "device_id", selector: { device: { filter: { integration: DOMAIN } } } },
      { name: "name", selector: { text: {} } },
      { name: "image", selector: { text: {} } }
    ];
  }
  label(name, lang) {
    const t = texts(TEXT, lang);
    return { device_id: t.cfgDevice, name: t.cfgName, image: t.cfgImage }[name];
  }
};
registerCard({
  tag: CARD_TAG,
  card: PetlibroMqttFountainCard,
  editor: PetlibroMqttFountainCardEditor,
  name: "PETLIBRO fountain (MQTT)",
  description: "PETLIBRO Dockstream fountain: water, battery, filter, pump, light and settings",
  version: CARD_VERSION
});
