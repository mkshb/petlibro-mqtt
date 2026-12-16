/* PETLIBRO Luma card. Shipped with the PETLIBRO MQTT (local) integration and
 * served from /petlibro_mqtt/frontend/, so no dashboard resource is needed.
 * The camera picture of the device on top, status and actions below, the
 * settings in tabs. */
import { FormEditor } from "./shared/editor";
import type { FormField, HaCameraStream, HassEntity, HomeAssistant, LovelaceCardConfig } from "./shared/ha";
import { DOMAIN, errorText, esc, fire, language, registerCard, relativeTime, texts } from "./shared/util";

const CARD_VERSION = "0.1.0";
const CARD_TAG = "petlibro-mqtt-luma-card";
const PICTURE_REFRESH_MS = 60000;
// The live view in the card stops by itself after this long.
const LIVE_MAX_MS = 5 * 60000;
// A number with at most this many steps is a dropdown, else a slider.
const MAX_DROPDOWN_STEPS = 12;

// role -> [entity domain, translation_key] of this integration
const ROLES = {
  activity: ["sensor", "activity"],
  lastClean: ["sensor", "last_clean"],
  filter: ["sensor", "filter_replacement"],
  catInside: ["binary_sensor", "cat_inside"],
  recording: ["binary_sensor", "recording"],
  binFull: ["binary_sensor", "waste_bin_full"],
  binMissing: ["binary_sensor", "waste_bin_missing"],
  lowLitter: ["binary_sensor", "low_litter"],
  autoPaused: ["binary_sensor", "auto_clean_paused"],
  weightError: ["binary_sensor", "weight_sensor_error"],
  weightAbnormal: ["binary_sensor", "weight_abnormal"],
  doorStuck: ["binary_sensor", "door_motor_stuck"],
  interrupted: ["binary_sensor", "cleaning_interrupted"],
  clean: ["button", "clean"],
  level: ["button", "level"],
  empty: ["button", "empty"],
  cancel: ["button", "cancel"],
  camera: ["camera", "camera"],
  autoClean: ["switch", "auto_clean"],
  cleanDelay: ["number", "clean_delay"],
  cleanMode: ["select", "clean_mode"],
  avoidRepeat: ["switch", "avoid_repeat_clean"],
  coverAssist: ["switch", "waste_cover_assist"],
  odorAuto: ["switch", "odor_control_auto"],
  odorMode: ["select", "odor_control_mode"],
  odorStart: ["time", "odor_control_schedule_start"],
  odorEnd: ["time", "odor_control_schedule_end"],
  odorFan: ["select", "odor_control_fan_speed"],
  odorAfterUse: ["switch", "odor_control_after_use"],
  odorAfterDuration: ["number", "odor_control_after_cleaning_duration"],
  odorManual: ["switch", "odor_control_manual"],
  odorManualFan: ["select", "odor_control_manual_fan_speed"],
  odorTimerOff: ["switch", "odor_control_timer_off"],
  odorTimerInterval: ["select", "odor_control_timer_off_interval"],
  cameraOn: ["switch", "camera"],
  nightVision: ["select", "night_vision"],
  fillLight: ["switch", "fill_light"],
  audioRec: ["switch", "audio_recording"],
  camHours: ["select", "camera_active_hours"],
  camStart: ["time", "camera_start"],
  camEnd: ["time", "camera_end"],
  petDetection: ["switch", "pet_detection"],
  recognition: ["select", "pet_recognition"],
  sleep: ["switch", "sleep_mode"],
  sleepHours: ["select", "sleep_mode_hours"],
  sleepStart: ["time", "sleep_mode_start"],
  sleepEnd: ["time", "sleep_mode_end"],
  sleepClean: ["switch", "sleep_mode_clean"],
  sleepOdor: ["switch", "sleep_mode_odor_control"],
  childLock: ["switch", "child_lock"],
  sound: ["switch", "sound"],
  volume: ["number", "volume"],
  lights: ["switch", "indicator_lights"],
};
type Role = keyof typeof ROLES;
type EntityMap = Partial<Record<Role, string>>;

// A device is a Luma when it has this entity.
const LUMA_MARKER = "button:level";
const PROBLEMS: Role[] = ["weightError", "weightAbnormal", "doorStuck", "interrupted"];
const BUSY = new Set(["cleaning", "leveling", "emptying", "paused", "stopping", "working"]);
const BAD = new Set(["unavailable", "unknown", ""]);

const EN = {
  clean: "Cleaning", odor: "Odor", camera: "Camera", device: "Device",
  doClean: "Clean", doLevel: "Level", doEmpty: "Empty all", doCancel: "Cancel",
  litter: "Litter", wasteBin: "Waste bin", filter: "Filter",
  ok: "OK", low: "Low", full: "Full", missing: "Missing", unknown: "Unknown", due: "Due", inDays: "in {n} d", today: "today",
  notWhileCat: "Not while a cat is inside.", notWithoutBin: "Nothing starts without the waste bin in place.",
  lastClean: "Last cleaned {t}", never: "Not cleaned yet", offline: "Offline", catInside: "Cat inside",
  live: "Live", stop: "Stop", sleepSettings: "Sleep mode settings", sleepOn: "Sleep mode is on", noPicture: "No camera picture", cameraOff: "Camera off",
  confirmEmpty: "Empty all litter from the drum into the waste bin?",
  noDevice: "No PETLIBRO Luma found.", failed: "Action failed",
  cfgDevice: "Device", cfgName: "Name (optional)", cfgImage: "Picture URL instead of the camera (optional)",
  gAutoClean: "Automatic cleaning", gWasteBin: "Waste bin", gOdorAuto: "Automatic odor control",
  gOdorManual: "Manual odor control", gCamera: "Operation",
  gPicture: "Picture and sound", gRecognition: "Pet recognition", gSleep: "Sleep mode", gControls: "Controls",
  enabled: "Enabled", mode: "Mode", delay: "Delay", start: "Start", end: "End", fan: "Fan speed",
  afterCleaning: "Keep running after cleaning", duration: "Duration", timedOff: "Timed shut-off", after: "Turn off after", activeHours: "Active hours", hours: "Hours",
  sensitivity: "Sensitivity", allowClean: "Allow cleaning", allowOdor: "Allow odor control",
};
type Text = Record<keyof typeof EN, string>;
type TextKey = keyof Text;
const DE: Text = {
  clean: "Reinigung", odor: "Geruch", camera: "Kamera", device: "Gerät",
  doClean: "Reinigen", doLevel: "Nivellieren", doEmpty: "Alles leeren", doCancel: "Abbrechen",
  litter: "Streu", wasteBin: "Abfallbehälter", filter: "Filter",
  ok: "OK", low: "Niedrig", full: "Voll", missing: "Fehlt", unknown: "Unbekannt", due: "Fällig", inDays: "in {n} T.", today: "heute",
  notWhileCat: "Nicht, solange eine Katze drin ist.", notWithoutBin: "Ohne eingesetzten Abfallbehälter startet nichts.",
  lastClean: "Zuletzt gereinigt {t}", never: "Noch nicht gereinigt", offline: "Offline", catInside: "Katze drin",
  live: "Live", stop: "Stopp", sleepSettings: "Schlafmodus-Einstellungen", sleepOn: "Schlafmodus ist an", noPicture: "Kein Kamerabild", cameraOff: "Kamera aus",
  confirmEmpty: "Die gesamte Streu aus der Trommel in den Abfallbehälter entleeren?",
  noDevice: "Keine PETLIBRO Luma gefunden.", failed: "Aktion fehlgeschlagen",
  cfgDevice: "Gerät", cfgName: "Name (optional)", cfgImage: "Bild-URL statt der Kamera (optional)",
  gAutoClean: "Automatische Reinigung", gWasteBin: "Abfallbehälter", gOdorAuto: "Automatische Geruchskontrolle",
  gOdorManual: "Manuelle Geruchskontrolle", gCamera: "Betrieb",
  gPicture: "Bild und Ton", gRecognition: "Haustiererkennung", gSleep: "Schlafmodus", gControls: "Bedienung",
  enabled: "Aktiv", mode: "Modus", delay: "Verzögerung", start: "Beginn", end: "Ende", fan: "Lüfter",
  afterCleaning: "Nach der Reinigung weiterlaufen", duration: "Dauer", timedOff: "Zeitgesteuerte Abschaltung", after: "Abschalten nach", activeHours: "Aktive Zeit", hours: "Zeitraum",
  sensitivity: "Empfindlichkeit", allowClean: "Reinigung zulassen", allowOdor: "Geruchskontrolle zulassen",
};
const TEXT = { en: EN as Text, de: DE };

// Each tab holds groups: [title, rows]. A row: [role, kind, condition, label].
// Kinds: toggle, select, number, time. condition: shown only when it holds.
// label: a short name from TEXT, for rows whose group title already says the rest.
interface States {
  on(role: Role): boolean;
  is(role: Role, value: string): boolean;
}
type Kind = "toggle" | "select" | "number" | "time";
type Row = [Role, Kind, ((c: States) => boolean)?, TextKey?];
type Group = [TextKey, Row[]];
type TabId = "clean" | "odor" | "camera" | "device";
const on = (role: Role) => (c: States) => c.on(role);
const TABS: Record<TabId, Group[]> = {
  clean: [
    ["gAutoClean", [
      ["autoClean", "toggle", undefined, "enabled"],
      ["cleanMode", "select", on("autoClean"), "mode"],
      ["cleanDelay", "number", on("autoClean"), "delay"],
      ["avoidRepeat", "toggle"],
    ]],
    ["gWasteBin", [
      ["coverAssist", "toggle"],
    ]],
  ],
  odor: [
    ["gOdorAuto", [
      ["odorAuto", "toggle", undefined, "enabled"],
      ["odorMode", "select", on("odorAuto"), "mode"],
      ["odorStart", "time", (c) => c.on("odorAuto") && c.is("odorMode", "schedule"), "start"],
      ["odorEnd", "time", (c) => c.on("odorAuto") && c.is("odorMode", "schedule"), "end"],
      ["odorFan", "select", on("odorAuto"), "fan"],
      ["odorAfterUse", "toggle", undefined, "afterCleaning"],
      ["odorAfterDuration", "number", on("odorAfterUse"), "duration"],
    ]],
    ["gOdorManual", [
      ["odorManual", "toggle", undefined, "enabled"],
      ["odorManualFan", "select", undefined, "fan"],
      ["odorTimerOff", "toggle", undefined, "timedOff"],
      ["odorTimerInterval", "select", on("odorTimerOff"), "after"],
    ]],
  ],
  camera: [
    ["gCamera", [
      ["cameraOn", "toggle", undefined, "enabled"],
      ["camHours", "select", undefined, "activeHours"],
      ["camStart", "time", (c) => c.is("camHours", "custom"), "start"],
      ["camEnd", "time", (c) => c.is("camHours", "custom"), "end"],
    ]],
    ["gPicture", [
      ["nightVision", "select"],
      ["fillLight", "toggle"],
      ["audioRec", "toggle"],
    ]],
    ["gRecognition", [
      ["petDetection", "toggle", undefined, "enabled"],
      ["recognition", "select", undefined, "sensitivity"],
    ]],
  ],
  device: [
    ["gSleep", [
      ["sleep", "toggle", undefined, "enabled"],
      ["sleepHours", "select", on("sleep"), "hours"],
      ["sleepStart", "time", (c) => c.on("sleep") && c.is("sleepHours", "custom"), "start"],
      ["sleepEnd", "time", (c) => c.on("sleep") && c.is("sleepHours", "custom"), "end"],
      ["sleepClean", "toggle", on("sleep"), "allowClean"],
      ["sleepOdor", "toggle", on("sleep"), "allowOdor"],
    ]],
    ["gControls", [
      ["childLock", "toggle"],
      ["lights", "toggle"],
      ["sound", "toggle"],
      ["volume", "number", on("sound")],
    ]],
  ],
};
const TAB_IDS = Object.keys(TABS) as TabId[];

interface LumaCardConfig extends LovelaceCardConfig {
  device_id?: string;
  name?: string;
  image?: string;
}

const domainOf = (entityId: string | undefined): string => String(entityId || "").split(".")[0] ?? "";

function lumaDevices(hass: HomeAssistant | undefined): string[] {
  const devices: string[] = [];
  for (const ent of Object.values(hass?.entities || {})) {
    if (!ent || ent.platform !== DOMAIN || !ent.device_id) continue;
    if (`${domainOf(ent.entity_id)}:${ent.translation_key}` === LUMA_MARKER && !devices.includes(ent.device_id)) devices.push(ent.device_id);
  }
  return devices;
}

function mapEntities(hass: HomeAssistant, deviceId: string): EntityMap {
  const byKey: Record<string, string> = {};
  for (const ent of Object.values(hass?.entities || {})) {
    if (!ent || ent.platform !== DOMAIN || ent.device_id !== deviceId || !ent.translation_key) continue;
    byKey[`${domainOf(ent.entity_id)}:${ent.translation_key}`] = ent.entity_id;
  }
  const map: EntityMap = {};
  for (const [role, [domain, key]] of Object.entries(ROLES) as [Role, string[]][]) {
    const id = byKey[`${domain}:${key}`];
    if (id) map[role] = id;
  }
  return map;
}

class PetlibroMqttLumaCard extends HTMLElement implements States {
  private _config?: LumaCardConfig;
  private _hass?: HomeAssistant;
  private _deviceId?: string;
  private _map: EntityMap | null = null;
  private _last: unknown[] | null = null;
  private _tab: TabId = "clean";
  private _online = false;
  /** A start or stop press is waiting for the device's answer. */
  private _pressing = false;
  private _skeleton = false;
  private _picAt?: number;
  private _picMode: string | null = null;
  private _live = false;
  private _stream: HaCameraStream | null = null;
  private _liveTimer?: ReturnType<typeof setTimeout>;
  private _timer?: ReturnType<typeof setInterval>;
  private readonly _onVisibility = () => {
    if (document.visibilityState !== "visible") this._stopLive();
  };

  static getConfigElement(): HTMLElement {
    return document.createElement(`${CARD_TAG}-editor`);
  }

  static getStubConfig(hass: HomeAssistant): LumaCardConfig {
    const [deviceId] = lumaDevices(hass);
    return deviceId ? { device_id: deviceId } : {};
  }

  setConfig(config: LumaCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    this._map = null;
    this._last = null;
    this._render();
  }

  set hass(hass: HomeAssistant) {
    this._hass = hass;
    if (this._stream) this._stream.hass = hass;
    if (!this._config) return;
    const deviceId = this._config.device_id || lumaDevices(hass)[0];
    if (deviceId !== this._deviceId || !this._map) {
      this._deviceId = deviceId;
      this._map = deviceId ? mapEntities(hass, deviceId) : {};
      this._last = null;
    }
    // Re-render only when a shown state changes, or the formatter (translations, language).
    const watched: unknown[] = [hass.formatEntityState, hass.locale, ...Object.values(this._map).map((id) => hass.states[id])];
    if (this._last && watched.length === this._last.length && watched.every((s, i) => s === this._last?.[i])) return;
    this._last = watched;
    this._render();
  }

  connectedCallback(): void {
    this._timer = setInterval(() => this._refreshPicture(), PICTURE_REFRESH_MS);
    document.addEventListener("visibilitychange", this._onVisibility);
  }

  disconnectedCallback(): void {
    clearInterval(this._timer);
    this._timer = undefined;
    document.removeEventListener("visibilitychange", this._onVisibility);
    this._stopLive();
  }

  getCardSize(): number {
    return 10;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  private get _lang(): string {
    return language(this._hass);
  }

  private get _t(): Text {
    return texts(TEXT, this._lang);
  }

  private _st(role: Role): HassEntity | undefined {
    const id = this._map?.[role];
    return id ? this._hass?.states[id] : undefined;
  }

  on(role: Role): boolean {
    return this._st(role)?.state === "on";
  }

  is(role: Role, value: string): boolean {
    return this._st(role)?.state === value;
  }

  private _ok(role: Role): boolean {
    const s = this._st(role);
    return !!s && !BAD.has(s.state);
  }

  private _fmt(role: Role, state?: string): string {
    const s = this._st(role);
    if (!s) return "";
    try {
      return this._hass?.formatEntityState?.(s, state) ?? state ?? s.state;
    } catch {
      return state ?? s.state;
    }
  }

  // The entity's name in the user's language, like the card's own labels: the
  // integration's translation, else the friendly name (which is in the server's
  // language) without the device name in front of it.
  private _name(role: Role): string {
    const s = this._st(role);
    if (!s) return "";
    const [domain, key] = ROLES[role];
    const translated = this._hass?.localize?.(`component.${DOMAIN}.entity.${domain}.${key}.name`);
    if (translated) return translated;
    const full = s.attributes?.friendly_name || this._map?.[role] || "";
    const device = this._deviceId ? this._hass?.devices?.[this._deviceId] : undefined;
    for (const prefix of [device?.name_by_user, device?.name]) {
      if (prefix && full.startsWith(`${prefix} `)) return full.slice(prefix.length + 1);
    }
    return full;
  }

  // ── picture ────────────────────────────────────────────────
  private _pictureUrl(): string | null {
    if (this._config?.image) return this._config.image;
    const cam = this._st("camera");
    const base = cam?.attributes?.entity_picture;
    if (!cam || cam.state === "unavailable" || !base) return null;
    if (!this._picAt) this._picAt = Date.now();
    return `${base}${base.includes("?") ? "&" : "?"}t=${this._picAt}`;
  }

  private _refreshPicture(): void {
    if (this._config?.image || this._live || document.visibilityState !== "visible") return;
    const img = this.shadowRoot?.querySelector<HTMLImageElement>(".media img");
    if (!img) return;
    this._picAt = Date.now();
    const url = this._pictureUrl();
    if (url) {
      img.src = url;
      this._picMode = `img:${url}`;
    }
  }

  // ── live view ──────────────────────────────────────────────
  // HA's own camera player. It is loaded with the picture cards; if it is not
  // there yet, creating such a card loads it.
  private async _streamElement(): Promise<HaCameraStream | null> {
    if (!customElements.get("ha-camera-stream")) {
      try {
        const helpers = await window.loadCardHelpers?.();
        helpers?.createCardElement({ type: "picture-entity", entity: this._map?.camera, camera_view: "live" });
        await Promise.race([customElements.whenDefined("ha-camera-stream"), new Promise((r) => setTimeout(r, 5000))]);
      } catch {
        /* falls back to the dialog */
      }
    }
    if (!customElements.get("ha-camera-stream")) return null;
    const el = document.createElement("ha-camera-stream") as HaCameraStream;
    el.hass = this._hass;
    el.stateObj = this._st("camera");
    el.muted = true;
    el.controls = false;
    return el;
  }

  private async _startLive(): Promise<void> {
    if (this._live) return;
    this._live = true;
    this._renderPicture();
    const el = await this._streamElement();
    if (!this._live) return;
    if (!el) {
      this._live = false;
      this._renderPicture();
      fire(this, "hass-more-info", { entityId: this._map?.camera });
      return;
    }
    this._stream = el;
    this._liveTimer = setTimeout(() => this._stopLive(), LIVE_MAX_MS);
    this._picMode = null;
    this._renderPicture();
  }

  private _stopLive(): void {
    if (!this._live) return;
    this._live = false;
    clearTimeout(this._liveTimer);
    this._stream?.remove();
    this._stream = null;
    this._picAt = Date.now();
    this._picMode = null;
    if (this.shadowRoot && this._hass) this._renderPicture();
  }

  // ── building blocks ────────────────────────────────────────
  private _tile(role: Role, label: string, value: string, warn: boolean, unknown = false): string {
    if (!this._map?.[role]) return "";
    return `<button class="tile ${warn ? "warn" : ""} ${unknown ? "unknown" : ""}" data-info="${role}">
      <span class="tlabel">${esc(label)}</span><span class="tvalue">${esc(value)}</span></button>`;
  }

  private _action(role: Role, label: string, primary = false, blocked = ""): string {
    if (!this._map?.[role]) return "";
    // A button's state is the time it was last pressed ("unknown" if never): only "unavailable" disables it.
    const usable = this._online && this._st(role)?.state !== "unavailable" && !blocked && !this._pressing;
    const title = blocked ? ` title="${esc(blocked)}"` : "";
    return `<button class="action ${primary ? "primary" : ""}" data-press="${role}"${title} ${usable ? "" : "disabled"}>${esc(label)}</button>`;
  }

  // Known on/off of a binary sensor, null while unknown or unavailable.
  private _flag(role: Role): boolean | null {
    const state = this._st(role)?.state;
    return state === "on" ? true : state === "off" ? false : null;
  }

  private _row(role: Role, kind: Kind, short?: TextKey): string {
    const s = this._st(role);
    if (!s) return "";
    const label = esc((short && this._t[short]) || this._name(role));
    const dis = this._ok(role) ? "" : "disabled";
    let control = "";
    if (kind === "toggle") {
      const isOn = s.state === "on";
      control = `<button class="switch ${isOn ? "on" : ""}" role="switch" aria-checked="${isOn}" aria-label="${label}" data-toggle="${role}" ${dis}><span></span></button>`;
    } else if (kind === "select") {
      const opts = s.attributes?.options || [];
      control = `<select data-select="${role}" aria-label="${label}" ${dis}>${opts
        .map((o) => `<option value="${esc(o)}" ${s.state === o ? "selected" : ""}>${esc(this._fmt(role, o))}</option>`)
        .join("")}</select>`;
    } else if (kind === "number") {
      const a = s.attributes || {};
      const [min, max, step] = [Number(a.min ?? 0), Number(a.max ?? 100), Number(a.step ?? 1)];
      const value = parseFloat(s.state);
      if ((max - min) / step <= MAX_DROPDOWN_STEPS) {
        // A few fixed values, like the device's minute choices: a dropdown, as for a select.
        const values: number[] = [];
        for (let v = min; v <= max + 1e-9; v += step) values.push(Math.round(v * 1000) / 1000);
        control = `<select data-number="${role}" aria-label="${label}" ${dis}>${values
          .map((v) => `<option value="${v}" ${v === value ? "selected" : ""}>${esc(this._fmt(role, String(v)))}</option>`)
          .join("")}</select>`;
      } else {
        control = `<input type="range" data-number="${role}" aria-label="${label}" min="${min}" max="${max}" step="${step}" value="${esc(Number.isFinite(value) ? value : min)}" ${dis}>
          <span class="rvalue">${esc(this._fmt(role))}</span>`;
      }
    } else if (kind === "time") {
      control = `<input type="time" data-time="${role}" aria-label="${label}" value="${esc(BAD.has(s.state) ? "" : s.state.slice(0, 5))}" ${dis}>`;
    }
    return `<div class="row"><span class="rlabel">${label}</span>${control}</div>`;
  }

  private _render(): void {
    if (!this.shadowRoot) {
      const root = this.attachShadow({ mode: "open" });
      root.addEventListener("click", (ev) => this._onClick(ev));
      root.addEventListener("change", (ev) => this._onChange(ev));
    }
    const root = this.shadowRoot!;
    if (!this._hass || !this._config) return;
    const map = this._map ?? {};
    const t = this._t;
    if (!this._deviceId) {
      this._stopLive();
      this._skeleton = false;
      root.innerHTML = `<style>${STYLE}</style><ha-card><div class="empty">${esc(t.noDevice)}</div></ha-card>`;
      return;
    }
    const device = this._hass.devices?.[this._deviceId];
    const name = this._config.name || device?.name_by_user || device?.name || "Luma";
    const activity = this._st("activity");
    this._online = !!activity && activity.state !== "unavailable";
    const busy = this._online && BUSY.has(activity?.state ?? "");

    // Title and last cleaning.
    const last = this._st("lastClean");
    const sub = !this._online ? t.offline : last && !BAD.has(last.state) ? t.lastClean.replace("{t}", relativeTime(last.state, this._lang)) : t.never;
    const sleepOn = this.on("sleep");
    const head = `
      <div class="head">
        <div class="titles"><div class="name">${esc(name)}</div><div class="sub" data-info="lastClean">${esc(sub)}</div></div>
        ${map.sleep ? `<button class="iconbtn ${sleepOn ? "on" : ""}" data-goto="gSleep" aria-label="${esc(t.sleepSettings)}" title="${esc(sleepOn ? t.sleepOn : t.sleepSettings)}"><ha-icon icon="mdi:weather-night"></ha-icon></button>` : ""}
      </div>`;

    // Tiles. Unknown is shown as unknown, never as OK.
    const litter = this._flag("lowLitter");
    const missing = this._flag("binMissing");
    const full = this._flag("binFull");
    const binKnown = (!map.binMissing || missing !== null) && (!map.binFull || full !== null);
    const binValue = missing ? t.missing : full ? t.full : binKnown ? t.ok : t.unknown;
    let filterValue = "–";
    let filterWarn = false;
    const f = this._st("filter");
    if (f && !BAD.has(f.state)) {
      const days = Math.ceil((new Date(f.state).getTime() - Date.now()) / 86400000);
      filterValue = days < 0 ? t.due : days === 0 ? t.today : t.inDays.replace("{n}", String(days));
      filterWarn = days <= 7;
    }
    const tiles = `
      <div class="tiles">
        ${this._tile("lowLitter", t.litter, litter === null ? t.unknown : litter ? t.low : t.ok, litter === true, litter === null)}
        ${this._tile(map.binMissing ? "binMissing" : "binFull", t.wasteBin, binValue, missing === true || full === true, binValue === t.unknown)}
        ${this._tile("filter", t.filter, filterValue, filterWarn)}
      </div>`;

    // The integration refuses these starts too; the card says why up front.
    // Without the bin the device itself refuses every start, leveling too.
    const blocked = busy ? "" : this.on("catInside") ? t.notWhileCat : missing ? t.notWithoutBin : "";
    const actions = busy
      ? `<div class="actions">${this._action("cancel", t.doCancel, true)}</div>`
      : `<div class="actions">${this._action("clean", t.doClean, true, blocked)}${this._action("level", t.doLevel, false, blocked)}${this._action("empty", t.doEmpty, false, blocked)}</div>
        ${blocked ? `<div class="blocked">${esc(blocked)}</div>` : ""}`;

    const tabs = TAB_IDS.filter((id) => TABS[id].some(([, rows]) => rows.some(([role]) => map[role])));
    if (!tabs.includes(this._tab) && tabs[0]) this._tab = tabs[0];
    const tabBar = `<div class="tabs" role="tablist">${tabs
      .map((id) => `<button role="tab" aria-selected="${id === this._tab}" class="${id === this._tab ? "sel" : ""}" data-tab="${id}">${esc(t[id])}</button>`)
      .join("")}</div>`;
    // A group shows when it has a row to show; its title then comes first.
    const rows = (TABS[this._tab] || [])
      .map(([title, groupRows]) => {
        const shown = groupRows
          .filter(([role, , cond]) => map[role] && (!cond || cond(this)))
          .map(([role, kind, , short]) => this._row(role, kind, short))
          .join("");
        return shown ? `<div class="group" data-group="${title}">${esc(t[title])}</div>${shown}` : "";
      })
      .join("");

    // The card's frame is built once: the picture area keeps its media.
    if (!this._skeleton) {
      root.innerHTML = `
        <style>${STYLE}</style>
        <ha-card>
          <div class="pic"><div class="noimg"></div><div class="media"></div><div class="overlay"></div></div>
          <div class="body"></div>
        </ha-card>`;
      this._skeleton = true;
      this._picMode = null;
    }
    root.querySelector(".body")!.innerHTML = `
      ${head}
      ${tiles}
      ${actions}
      ${tabBar}
      <div class="rows">${rows}</div>`;
    this._renderPicture();
  }

  // The picture area: the media (still picture or live view) is only rebuilt
  // when it changes, so a state change does not restart the live view.
  private _renderPicture(): void {
    const pic = this.shadowRoot?.querySelector(".pic");
    if (!pic || !this._map || !this._config) return;
    const map = this._map;
    const t = this._t;
    const activity = this._st("activity");
    const busy = this._online && BUSY.has(activity?.state ?? "");
    const camOff = !!map.cameraOn && this._ok("cameraOn") && !this.on("cameraOn");
    if (camOff || !this._online) this._stopLive();
    const url = camOff ? null : this._pictureUrl();
    const mode = this._live ? (this._stream ? "live" : "loading") : url ? `img:${url}` : "none";

    pic.querySelector(".noimg")!.innerHTML = `<ha-icon icon="${camOff ? "mdi:cctv-off" : "mdi:cctv"}"></ha-icon><span>${esc(camOff ? t.cameraOff : t.noPicture)}</span>`;
    if (mode !== this._picMode) {
      this._picMode = mode;
      const media = pic.querySelector(".media")!;
      if (mode === "live" && this._stream) {
        if (this._stream.parentNode !== media) media.replaceChildren(this._stream);
      } else if (mode.startsWith("img:") && url) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = url;
        img.addEventListener("error", () => img.remove(), { once: true });
        media.replaceChildren(img);
      } else if (mode === "none") {
        media.replaceChildren();
      }
    }

    const dot = !this._online ? "off" : busy ? "busy" : activity?.state === "paused" ? "warn" : "ok";
    const state = this._online ? this._fmt("activity") : t.offline;
    const canLive = map.camera && !this._config.image && this._ok("camera") && !camOff && this._online;
    // Problems and notices sit on the picture, so they never change the card's height.
    const notes = [
      ...PROBLEMS.filter((r) => this.on(r)).map((r): [Role, string, string] => [r, "alert", "mdi:alert-circle-outline"]),
      ...(this.on("autoPaused") ? [["autoPaused", "alert info", "mdi:pause-circle-outline"] as [Role, string, string]] : []),
    ].map(([r, cls, icon]) => `<button class="${cls}" data-info="${r}"><ha-icon icon="${icon}"></ha-icon>${esc(this._name(r))}</button>`).join("");
    pic.querySelector(".overlay")!.innerHTML = `
      <button class="chip state" data-info="activity"><span class="dot ${dot}"></span>${esc(state)}</button>
      ${this.on("recording") ? `<button class="chip rec" data-info="recording"><span class="recdot"></span>REC</button>` : ""}
      ${this.on("catInside") ? `<span class="chip cat"><ha-icon icon="mdi:cat"></ha-icon>${esc(t.catInside)}</span>` : ""}
      ${canLive ? `<button class="chip live ${this._live ? "on" : ""}" data-live="1" aria-pressed="${this._live}">
        <ha-icon icon="${this._live ? "mdi:stop" : "mdi:play"}"></ha-icon>${esc(this._live ? t.stop : t.live)}</button>` : ""}
      ${notes ? `<div class="notes">${notes}</div>` : ""}
      ${this._live && !this._stream ? `<span class="chip loading"><ha-circular-progress indeterminate size="tiny"></ha-circular-progress></span>` : ""}`;
  }

  // Open the tab that holds a group and bring the group into view.
  private _goto(group: string): void {
    const tab = TAB_IDS.find((id) => TABS[id].some(([title]) => title === group));
    if (!tab) return;
    this._tab = tab;
    this._render();
    this.shadowRoot?.querySelector(`[data-group="${group}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  private async _call(domain: string, service: string, data: Record<string, unknown>): Promise<void> {
    try {
      await this._hass?.callService(domain, service, data);
    } catch (err) {
      fire(this, "hass-notification", { message: `${this._t.failed}: ${errorText(err)}` });
    }
  }

  private _onClick(ev: Event): void {
    const el = (ev.target as Element | null)?.closest<HTMLElement>("[data-tab],[data-press],[data-toggle],[data-info],[data-live],[data-goto]");
    if (!el || (el as HTMLButtonElement).disabled) return;
    const d = el.dataset;
    const map = this._map ?? {};
    if (d.live) {
      if (this._live) this._stopLive();
      else void this._startLive();
      return;
    }
    if (d.tab) {
      this._tab = d.tab as TabId;
      this._render();
      return;
    }
    if (d.goto) {
      this._goto(d.goto);
      return;
    }
    if (d.press) {
      if (this._pressing) return;
      if (d.press === "empty" && !window.confirm(this._t.confirmEmpty)) return;
      // One press at a time: the buttons stay disabled until the device answered.
      this._pressing = true;
      this._render();
      void this._call("button", "press", { entity_id: map[d.press as Role] }).finally(() => {
        this._pressing = false;
        this._render();
      });
    } else if (d.toggle) {
      void this._call("switch", this.on(d.toggle as Role) ? "turn_off" : "turn_on", { entity_id: map[d.toggle as Role] });
    } else if (d.info && map[d.info as Role]) {
      fire(this, "hass-more-info", { entityId: map[d.info as Role] });
    }
  }

  private _onChange(ev: Event): void {
    const el = ev.target as HTMLInputElement | HTMLSelectElement | null;
    const d = el?.dataset || {};
    const map = this._map ?? {};
    if (!el) return;
    if (d.select && map[d.select as Role]) {
      void this._call("select", "select_option", { entity_id: map[d.select as Role], option: el.value });
    } else if (d.number && map[d.number as Role]) {
      void this._call("number", "set_value", { entity_id: map[d.number as Role], value: Number(el.value) });
    } else if (d.time && map[d.time as Role] && el.value) {
      void this._call("time", "set_value", { entity_id: map[d.time as Role], time: `${el.value.slice(0, 5)}:00` });
    }
  }
}

const STYLE = `
  ha-card { overflow: hidden; }
  .empty { padding: 16px; color: var(--secondary-text-color); }
  button { font: inherit; color: inherit; cursor: pointer; border: none; background: none; padding: 0; }
  button:disabled, select:disabled, input:disabled { opacity: 0.45; cursor: default; }
  .pic { position: relative; aspect-ratio: 16 / 9; background: #2a2f36; }
  .media { position: absolute; inset: 0; z-index: 1; }
  .media:empty { display: none; }
  .media img, .media ha-camera-stream { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
  .overlay { position: absolute; inset: 0; z-index: 2; pointer-events: none; }
  .overlay > * { pointer-events: auto; }
  .noimg { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px;
    color: #b7bec8; font-size: 0.9em; --mdc-icon-size: 40px; }
  .chip { position: absolute; z-index: 2; display: flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 14px;
    background: rgba(0, 0, 0, 0.6); color: #fff; font-size: 0.8em; --mdc-icon-size: 16px; }
  .chip.state { left: 12px; top: 12px; }
  .chip.cat { left: 12px; top: 44px; }
  .chip.live { right: 12px; top: 12px; font-weight: 500; }
  .chip.live.on { background: var(--error-color, #db4437); }
  .chip.loading { right: 12px; top: 84px; padding: 4px; }
  .chip.rec { right: 12px; top: 48px; font-weight: 500; letter-spacing: 0.05em; }
  .recdot { width: 8px; height: 8px; border-radius: 50%; background: var(--error-color, #db4437); animation: recblink 1.2s infinite; }
  @keyframes recblink { 50% { opacity: 0.25; } }
  .notes { position: absolute; left: 10px; right: 10px; bottom: 10px; display: flex; flex-direction: column; gap: 6px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .dot.ok { background: var(--success-color, #43a047); }
  .dot.busy { background: var(--info-color, #039be5); }
  .dot.warn { background: var(--warning-color, #ffa600); }
  .dot.off { background: var(--disabled-color, #9e9e9e); }
  .body { padding: 14px 16px 12px; display: flex; flex-direction: column; gap: 12px; }
  .head { display: flex; align-items: center; gap: 12px; }
  .titles { flex: 1; min-width: 0; }
  .name { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; cursor: pointer; }
  .iconbtn { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .iconbtn.on { color: var(--primary-color); }
  .alert { display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: 10px; text-align: left; font-size: 0.85em;
    color: #fff; background: var(--error-color, #db4437); --mdc-icon-size: 18px; }
  .alert.info { background: rgba(0, 0, 0, 0.6); }
  .tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .tile { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 10px 12px; border-radius: 10px;
    background: var(--secondary-background-color); text-align: left; }
  .tlabel { font-size: 0.75em; color: var(--secondary-text-color); }
  .tvalue { font-weight: 500; color: var(--success-color, #2e7d32); }
  .tile.warn .tvalue { color: var(--warning-color, #e65100); }
  .tile.unknown .tvalue { color: var(--secondary-text-color); }
  .blocked { margin-top: -4px; font-size: 0.85em; color: var(--secondary-text-color); }
  .actions { display: flex; gap: 8px; }
  .action { flex: 1; min-height: 44px; border-radius: 22px; border: 1px solid var(--primary-color); color: var(--primary-color); font-weight: 500; }
  .action.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .tabs { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 4px; padding: 4px; border-radius: 12px;
    background: var(--secondary-background-color); }
  .tabs button { min-height: 40px; border-radius: 9px; font-size: 0.85em; font-weight: 500; color: var(--secondary-text-color); }
  .tabs button.sel { background: var(--card-background-color, #fff); color: var(--primary-text-color); box-shadow: 0 1px 2px rgba(0, 0, 0, 0.15); }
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
  select, input[type="time"] { font: inherit; font-size: 0.9em; color: var(--primary-text-color); background: var(--secondary-background-color);
    border: none; border-radius: 8px; padding: 6px 8px; max-width: 55%; }
  input[type="range"] { flex: 0 1 40%; accent-color: var(--primary-color); }
  .rvalue { min-width: 3.5em; text-align: right; color: var(--secondary-text-color); font-size: 0.9em; }
`;

class PetlibroMqttLumaCardEditor extends FormEditor {
  protected schema(): FormField[] {
    return [
      { name: "device_id", selector: { device: { filter: { integration: DOMAIN } } } },
      { name: "name", selector: { text: {} } },
      { name: "image", selector: { text: {} } },
    ];
  }

  protected label(name: string, lang: string): string | undefined {
    const t = texts(TEXT, lang);
    return ({ device_id: t.cfgDevice, name: t.cfgName, image: t.cfgImage } as Record<string, string>)[name];
  }
}

registerCard({
  tag: CARD_TAG,
  card: PetlibroMqttLumaCard,
  editor: PetlibroMqttLumaCardEditor,
  name: "PETLIBRO Luma (MQTT)",
  description: "PETLIBRO Luma litter box: camera picture, status, actions and settings",
  version: CARD_VERSION,
});
