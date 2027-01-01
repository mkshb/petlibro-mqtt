/* PETLIBRO fountain card (Dockstream 2 Cordless). Shipped with the PETLIBRO
 * MQTT (local) integration and served from /petlibro_mqtt/frontend/, so no
 * dashboard resource is needed. Water, battery and filter on top, pump and
 * light below, the settings in groups. Built like the Luma card. */
import { FormEditor } from "./shared/editor";
import type { FormField, HassEntity, HomeAssistant, LovelaceCardConfig } from "./shared/ha";
import { DOMAIN, esc, fire, language, registerCard, relativeTime, texts } from "./shared/util";

const CARD_VERSION = "0.2.0";
const CARD_TAG = "petlibro-mqtt-fountain-card";

// role -> [entity domain, translation_key] of this integration
const ROLES = {
  weight: ["sensor", "water_weight"],
  waterAmount: ["sensor", "water_amount"],
  waterLevel: ["sensor", "water_level"],
  usedToday: ["sensor", "water_used_today"],
  drunkToday: ["sensor", "water_drunk_today"],
  evaporatedToday: ["sensor", "water_evaporated_today"],
  drinksToday: ["sensor", "drinks_today"],
  lastDrink: ["sensor", "last_drink"],
  daysLeft: ["sensor", "water_days_left"],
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
  calibrate: ["button", "calibrate_scale"],
  pumpMode: ["select", "pump_mode"],
  lightMode: ["select", "light_mode"],
  lightStart: ["time", "light_start"],
  lightEnd: ["time", "light_end"],
};
type Role = keyof typeof ROLES;
type EntityMap = Partial<Record<Role, string>>;

// A device is a fountain when it has this entity.
const FOUNTAIN_MARKER = "sensor:water_weight";
const BAD = new Set(["unavailable", "unknown", ""]);
// Battery below this is shown as a warning.
const LOW_BATTERY = 20;
// The ranges of the statistics, in days, today included.
const RANGES = [7, 30] as const;
// The parts of a day add up to its total only within the scale's steps.
const ROUNDING_G = 5;
const HOUR_MS = 3600e3;
// Home Assistant sums up an hour a few minutes after it ended.
const STATISTICS_DELAY_MS = 10 * 60e3;

/** A row of `recorder/statistics_during_period`. */
interface StatisticsRow {
  start: number;
  change?: number | null;
}
type Statistics = Record<string, StatisticsRow[]>;
/** Grams of a day. Before the integration told them apart only the total is
 * known (drunk null). */
interface DayUse {
  day: string;
  used: number;
  drunk: number | null;
  evaporated: number;
}
interface UseStatistics {
  days: DayUse[];
  hours: number[]; // grams drunk per hour of the day, all days together
}

const EN = {
  water: "Water", battery: "Battery", filter: "Filter",
  ok: "OK", unknown: "Unknown", due: "Due", inDays: "in {n} d", today: "today", removed: "Removed", charging: "Charging",
  lastSeen: "Last visit {t}", noVisit: "No visit seen yet", offline: "Offline", usedToday: "{n} used today",
  pump: "Pump", light: "Light", isOn: "on", isOff: "off",
  flowing: "Flowing", stopped: "Pump off", containerOff: "Water container removed", onBattery: "On battery",
  noDevice: "No PETLIBRO fountain found.",
  cfgDevice: "Device", cfgName: "Name (optional)", cfgImage: "Picture URL (optional)",
  gPump: "Pump", gLight: "Light", gDevice: "Device",
  mode: "Mode", enabled: "Enabled", hours: "Hours", start: "Start", end: "End",
  filterChange: "Filter change", every: "every", calibrate: "Calibrate", liftFirst: "Lift the water container off the scale first",
  statistics: "Water use", nDays: "{n} days", drunk: "Drunk", rest: "Evaporated", undivided: "Other use",
  drunkToday: "{n} drunk today", drinks: "{n} drinks", oneDrink: "1 drink", lastDrink: "Last drink {t}", lasts: "Pump runs for about {n} more days",
  perDay: "about {n} g drunk a day", byHour: "Drunk by time of day", oClock: "{a}:00 to {b}:00",
  low: "low", tooLow: "too low", noWater: "Too little water, pump off", reset: "Reset",
};
type Text = Record<keyof typeof EN, string>;
type TextKey = keyof Text;
const DE: Text = {
  water: "Wasser", battery: "Akku", filter: "Filter",
  ok: "OK", unknown: "Unbekannt", due: "Fällig", inDays: "in {n} T.", today: "heute", removed: "Abgenommen", charging: "Lädt",
  lastSeen: "Zuletzt besucht {t}", noVisit: "Noch kein Besuch gesehen", offline: "Offline", usedToday: "heute {n} verbraucht",
  pump: "Pumpe", light: "Licht", isOn: "an", isOff: "aus",
  flowing: "Wasser fließt", stopped: "Pumpe aus", containerOff: "Wasserbehälter abgenommen", onBattery: "Akkubetrieb",
  noDevice: "Kein PETLIBRO-Brunnen gefunden.",
  cfgDevice: "Gerät", cfgName: "Name (optional)", cfgImage: "Bild-URL (optional)",
  gPump: "Pumpe", gLight: "Licht", gDevice: "Gerät",
  mode: "Modus", enabled: "Aktiv", hours: "Zeitraum", start: "Beginn", end: "Ende",
  filterChange: "Filterwechsel", every: "alle", calibrate: "Kalibrieren", liftFirst: "Erst den Wasserbehälter von der Waage nehmen",
  statistics: "Wasserverbrauch", nDays: "{n} Tage", drunk: "Getrunken", rest: "Verdunstet", undivided: "Sonstiger Verbrauch",
  drunkToday: "heute {n} getrunken", drinks: "{n} Trinkvorgänge", oneDrink: "1 Trinkvorgang", lastDrink: "Zuletzt getrunken {t}", lasts: "Pumpe läuft noch etwa {n} Tage",
  perDay: "etwa {n} g am Tag getrunken", byHour: "Getrunken nach Uhrzeit", oClock: "{a} bis {b} Uhr",
  low: "wenig", tooLow: "zu wenig", noWater: "Zu wenig Wasser, Pumpe aus", reset: "Zurücksetzen",
};
const TEXT = { en: EN as Text, de: DE };

// Settings in groups: [title, rows]. A row: [role, kind, condition, label].
// interval: the number of days and, in the same row, its reset button.
type Kind = "toggle" | "select" | "number" | "time" | "press" | "interval";
interface States {
  on(role: Role): boolean;
  is(role: Role, value: string): boolean;
}
type Row = [Role, Kind, ((c: States) => boolean)?, TextKey?];
type Group = [TextKey, Row[]];
const scheduled = (c: States) => c.is("lightMode", "schedule");
// The reset button shown next to an interval.
const INTERVAL_RESET: Partial<Record<Role, Role>> = { filterInterval: "filterReset" };
const GROUPS: Group[] = [
  ["gPump", [
    ["pumpMode", "select", undefined, "mode"],
  ]],
  ["gLight", [
    ["lightMode", "select", undefined, "hours"],
    ["lightStart", "time", scheduled, "start"],
    ["lightEnd", "time", scheduled, "end"],
  ]],
  ["gDevice", [
    ["lowWater", "number"],
    ["filterLight", "toggle"],
    ["filterInterval", "interval", undefined, "filterChange"],
    ["calibrate", "press"],
  ]],
];

interface FountainCardConfig extends LovelaceCardConfig {
  device_id?: string;
  name?: string;
  image?: string;
}

const domainOf = (entityId: string | undefined): string => String(entityId || "").split(".")[0] ?? "";

function fountainDevices(hass: HomeAssistant | undefined): string[] {
  const devices: string[] = [];
  for (const ent of Object.values(hass?.entities || {})) {
    if (!ent || ent.platform !== DOMAIN || !ent.device_id) continue;
    if (`${domainOf(ent.entity_id)}:${ent.translation_key}` === FOUNTAIN_MARKER && !devices.includes(ent.device_id)) devices.push(ent.device_id);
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

class PetlibroMqttFountainCard extends HTMLElement implements States {
  private _config?: FountainCardConfig;
  private _hass?: HomeAssistant;
  private _deviceId?: string;
  private _map: EntityMap | null = null;
  private _last: unknown[] | null = null;
  private _online = false;
  private _range: number = RANGES[0];
  private _stats: UseStatistics | null = null;
  // What the statistics shown were loaded for: entity, range and hour.
  private _statsKey = "";
  // The bar whose values are shown, e.g. "day:2026-12-30" or "hour:7".
  private _picked = "";

  static getConfigElement(): HTMLElement {
    return document.createElement(`${CARD_TAG}-editor`);
  }

  static getStubConfig(hass: HomeAssistant): FountainCardConfig {
    const [deviceId] = fountainDevices(hass);
    return deviceId ? { device_id: deviceId } : {};
  }

  setConfig(config: FountainCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    this._map = null;
    this._last = null;
    this._render();
  }

  set hass(hass: HomeAssistant) {
    this._hass = hass;
    if (!this._config) return;
    const deviceId = this._config.device_id || fountainDevices(hass)[0];
    if (deviceId !== this._deviceId || !this._map) {
      this._deviceId = deviceId;
      this._map = deviceId ? mapEntities(hass, deviceId) : {};
      this._last = null;
      this._stats = null;
      this._statsKey = "";
    }
    void this._loadStatistics();
    // Re-render only when a shown state changes, or the formatter (translations, language).
    const watched: unknown[] = [hass.formatEntityState, hass.locale, ...Object.values(this._map).map((id) => hass.states[id])];
    if (this._last && watched.length === this._last.length && watched.every((s, i) => s === this._last?.[i])) return;
    this._last = watched;
    this._render();
  }

  // ── statistics ─────────────────────────────────────────────
  // From Home Assistant's long-term statistics, so nothing is stored twice
  // and the days before an update count too. Loaded again every hour.
  private async _loadStatistics(): Promise<void> {
    const hass = this._hass;
    const used = this._map?.usedToday;
    const drunk = this._map?.drunkToday;
    const evaporated = this._map?.evaporatedToday;
    if (!hass || !used || !drunk || !evaporated) return;
    const hour = Math.floor((Date.now() - STATISTICS_DELAY_MS) / HOUR_MS);
    const key = [used, drunk, this._range, hour].join("|");
    if (key === this._statsKey) return;
    this._statsKey = key;
    // A day more than shown: days start at local midnight.
    const query = (ids: string[], period: string) =>
      hass.callWS<Statistics>({
        type: "recorder/statistics_during_period",
        start_time: new Date(Date.now() - (this._range + 1) * 24 * HOUR_MS).toISOString(),
        statistic_ids: ids,
        period,
        types: ["change"],
        units: { mass: "g" },
      });
    try {
      const [byDay, byHour] = await Promise.all([query([used, drunk, evaporated], "day"), query([drunk], "hour")]);
      if (key !== this._statsKey) return; // another range was chosen meanwhile
      this._stats = this._useStatistics(byDay[used] ?? [], byDay[drunk] ?? [], byDay[evaporated] ?? [], byHour[drunk] ?? []);
    } catch {
      // No recorder, or no statistics yet: the card does without.
      if (key !== this._statsKey) return;
      this._stats = null;
    }
    this._render();
  }

  // The day (YYYY-MM-DD) in Home Assistant's time zone.
  private _dayOf(ms: number): string {
    return new Date(ms).toLocaleDateString("sv-SE", { timeZone: this._hass?.config?.time_zone });
  }

  private _useStatistics(used: StatisticsRow[], drunk: StatisticsRow[], evaporated: StatisticsRow[], hours: StatisticsRow[]): UseStatistics {
    const grams = (rows: StatisticsRow[]) => new Map(rows.map((r) => [this._dayOf(r.start), Math.max(r.change ?? 0, 0)]));
    const usedBy = grams(used);
    const drunkBy = grams(drunk);
    const evaporatedBy = grams(evaporated);
    const today = new Date(`${this._dayOf(Date.now())}T12:00:00Z`).getTime();
    const days: DayUse[] = [];
    for (let back = this._range - 1; back >= 0; back--) {
      const day = new Date(today - back * 24 * HOUR_MS).toISOString().slice(0, 10);
      days.push({ day, used: usedBy.get(day) ?? 0, drunk: drunkBy.get(day) ?? null, evaporated: evaporatedBy.get(day) ?? 0 });
    }
    const perHour: number[] = new Array(24).fill(0);
    const first = days[0]!.day;
    const hourOf = new Intl.DateTimeFormat("en-GB", { hour: "numeric", hourCycle: "h23", timeZone: this._hass?.config?.time_zone });
    for (const row of hours) {
      if (this._dayOf(row.start) < first) continue;
      const hour = Number(hourOf.format(row.start));
      perHour[hour] = (perHour[hour] ?? 0) + Math.max(row.change ?? 0, 0);
    }
    return { days, hours: perHour };
  }

  // Today's bar follows the sensors: the statistics are an hour behind.
  private _days(): DayUse[] {
    const live = (role: Role): number | null => {
      const s = this._st(role);
      return s && !BAD.has(s.state) && s.attributes?.unit_of_measurement === "g" ? Number(s.state) : null;
    };
    const today = this._dayOf(Date.now());
    return (this._stats?.days ?? []).map((d) =>
      d.day === today ? { ...d, used: live("usedToday") ?? d.used, drunk: live("drunkToday") ?? d.drunk, evaporated: live("evaporatedToday") ?? d.evaporated } : d,
    );
  }

  private _date(day: string, options: Intl.DateTimeFormatOptions): string {
    return new Date(`${day}T12:00:00Z`).toLocaleDateString(this._lang, { ...options, timeZone: "UTC" });
  }

  private _statistics(): string {
    if (!this._stats) return "";
    const t = this._t;
    const days = this._days();
    const g = (value: number) => `${Math.round(value)} g`;
    const other = (d: DayUse) => {
      const left = d.used - (d.drunk ?? 0) - d.evaporated;
      return left >= ROUNDING_G || d.drunk === null ? Math.max(left, 0) : 0;
    };
    const total = (d: DayUse) => (d.drunk ?? 0) + d.evaporated + other(d);
    const top = Math.max(...days.map(total), 1);
    const percent = (value: number, max: number) => `${((value / max) * 100).toFixed(1)}%`;
    const bar = (key: string, text: string, parts: [string, number][], max: number) => {
      const label = esc(text);
      const fills = parts.filter(([, v]) => v > 0).map(([cls, v]) => `<i class="${cls}" style="height:${percent(v, max)}"></i>`);
      return `<button class="bar ${this._picked === key ? "picked" : ""}" data-bar="${key}" data-text="${label}" aria-label="${label}">${fills.join("")}</button>`;
    };
    const dayText = (d: DayUse) => {
      const date = this._date(d.day, { weekday: "short", day: "numeric", month: "short" });
      const values = d.drunk === null ? [] : [`${t.drunk} ${g(d.drunk)}`, `${t.rest} ${g(d.evaporated)}`];
      if (d.drunk === null || other(d) > 0) values.push(`${t.undivided} ${g(other(d))}`);
      return `${date}: ${values.join(", ")}`;
    };
    const dayBars = days.map((d) =>
      bar(`day:${d.day}`, dayText(d), [["undivided", other(d)], ["rest", d.evaporated], ["drunk", d.drunk ?? 0]], top),
    );
    const dayTicks = days.map((d, i) =>
      `<span>${this._range <= 7 ? esc(this._date(d.day, { weekday: "short" })) : (days.length - 1 - i) % 7 === 0 ? esc(this._date(d.day, { day: "numeric", month: "numeric" })) : ""}</span>`,
    );
    const divided = days.some((d) => d.drunk !== null);
    const legend = [
      ...(divided ? [["drunk", t.drunk], ["rest", t.rest]] : []),
      ...(days.some((d) => other(d) > 0) ? [["undivided", t.undivided]] : []),
    ].map(([cls, label]) => `<span class="key"><i class="${cls}"></i>${esc(label)}</span>`);

    // Averages over the full days the sensor knew.
    const full = days.slice(0, -1).filter((d) => d.drunk !== null).slice(1);
    const average = full.length ? full.reduce((sum, d) => sum + (d.drunk ?? 0), 0) / full.length : null;
    const facts = [];
    const last = this._st("lastDrink");
    if (last && !BAD.has(last.state)) facts.push(t.lastDrink.replace("{t}", relativeTime(last.state, this._lang)));
    if (average !== null) facts.push(t.perDay.replace("{n}", String(Math.round(average))));
    const left = Number(this._st("daysLeft")?.state);
    if (this._ok("daysLeft") && Number.isFinite(left)) facts.push(t.lasts.replace("{n}", left.toLocaleString(this._lang, { maximumFractionDigits: 1 })));

    const hours = this._stats.hours;
    const most = Math.max(...hours);
    const hourBars = hours.map((v, h) => bar(`hour:${h}`, `${t.oClock.replace("{a}", String(h)).replace("{b}", String(h + 1))}: ${g(v)}`, [["drunk", v]], most));
    const hourTicks = hours.map((_, h) => `<span>${h % 6 === 0 ? h : ""}</span>`);
    const picked = (kind: string, bars: string[]) => {
      const shown = this._picked.startsWith(kind) ? bars.find((b) => b.includes(`data-bar="${this._picked}"`)) : undefined;
      return shown?.match(/data-text="([^"]*)"/)?.[1] ?? "";
    };
    return `
      <div class="stats ${this._hass?.themes?.darkMode ? "dark" : ""}">
        <div class="shead"><span class="group">${esc(t.statistics)}</span>
          <span class="ranges">${RANGES.map((n) => `<button data-range="${n}" class="${n === this._range ? "on" : ""}" aria-pressed="${n === this._range}">${esc(t.nDays.replace("{n}", String(n)))}</button>`).join("")}</span></div>
        ${facts.length ? `<div class="facts">${facts.map((f) => `<span>${esc(f)}</span>`).join("")}</div>` : ""}
        <div class="max">${g(top)}</div>
        <div class="plot days">${dayBars.join("")}</div>
        <div class="ticks">${dayTicks.join("")}</div>
        <div class="legend">${legend.join("")}</div>
        <div class="readout" data-readout="day" aria-live="polite">${picked("day:", dayBars)}</div>
        ${most > 0 ? `
        <div class="shead"><span class="sub2">${esc(t.byHour)}</span></div>
        <div class="max">${g(most)}</div>
        <div class="plot hours">${hourBars.join("")}</div>
        <div class="ticks">${hourTicks.join("")}</div>
        <div class="readout" data-readout="hour" aria-live="polite">${picked("hour:", hourBars)}</div>` : ""}
      </div>`;
  }

  // Show a bar's values below its chart, without drawing the card again.
  private _pick(el: HTMLElement): void {
    const key = el.dataset.bar ?? "";
    if (key === this._picked) return;
    this._picked = key;
    const root = this.shadowRoot!;
    for (const other of root.querySelectorAll(".bar.picked")) other.classList.remove("picked");
    el.classList.add("picked");
    for (const readout of root.querySelectorAll<HTMLElement>("[data-readout]")) {
      readout.textContent = key.startsWith(`${readout.dataset.readout}:`) ? (el.dataset.text ?? "") : "";
    }
  }

  getCardSize(): number {
    return 12;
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

  // The entity's name in the user's language (see the Luma card).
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

  // Known on/off of a binary sensor, null while unknown or unavailable.
  private _flag(role: Role): boolean | null {
    const state = this._st(role)?.state;
    return state === "on" ? true : state === "off" ? false : null;
  }

  // ── building blocks ────────────────────────────────────────
  private _tile(role: Role, label: string, value: string, warn: boolean, unknown = false): string {
    if (!this._map?.[role]) return "";
    return `<button class="tile ${warn ? "warn" : ""} ${unknown ? "unknown" : ""}" data-info="${role}">
      <span class="tlabel">${esc(label)}</span><span class="tvalue">${esc(value)}</span></button>`;
  }

  // A switch as a big button: filled while on; pressing it switches.
  private _action(role: Role, label: string, icon: string): string {
    if (!this._map?.[role]) return "";
    const isOn = this.on(role);
    const usable = this._online && this._ok(role);
    const state = this._ok(role) ? (isOn ? this._t.isOn : this._t.isOff) : "–";
    return `<button class="action ${isOn ? "on" : ""}" data-toggle="${role}" aria-pressed="${isOn}" ${usable ? "" : "disabled"}>
      <ha-icon icon="${icon}"></ha-icon>${esc(label)} <span class="astate">${esc(state)}</span></button>`;
  }

  // Unavailable (disabled) while offline, unless kept in Home Assistant.
  private _number(role: Role, label: string, dis: string, cls = ""): string {
    const s = this._st(role);
    const a = s?.attributes || {};
    const value = parseFloat(s?.state ?? "");
    return `<input type="number" class="${cls}" data-number="${role}" aria-label="${label}" min="${esc(a.min ?? "")}" max="${esc(a.max ?? "")}" step="${esc(a.step ?? 1)}" value="${esc(Number.isFinite(value) ? value : "")}" ${dis}>
        <span class="runit">${esc(a.unit_of_measurement ?? "")}</span>`;
  }

  // A button's state is when it was last pressed: unknown until then. One
  // that sends to the fountain is unavailable while it is offline.
  // Calibrating needs the container off the scale, as in the app.
  private _press(role: Role): string {
    const s = this._st(role);
    if (!s) return "";
    const calibrate = role === "calibrate";
    const usable = s.state !== "unavailable" && (!calibrate || this._flag("removed") === true);
    const hint = calibrate && !usable ? ` title="${esc(this._t.liftFirst)}"` : "";
    return `<button class="press" data-press="${role}" aria-label="${esc(this._name(role))}"${hint} ${usable ? "" : "disabled"}>${esc(calibrate ? this._t.calibrate : this._t.reset)}</button>`;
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

  private _render(): void {
    if (!this.shadowRoot) {
      const root = this.attachShadow({ mode: "open" });
      root.addEventListener("click", (ev) => this._onClick(ev));
      root.addEventListener("change", (ev) => this._onChange(ev));
      for (const type of ["pointerover", "focusin"]) {
        root.addEventListener(type, (ev) => {
          const bar = (ev.target as Element | null)?.closest<HTMLElement>("[data-bar]");
          if (bar) this._pick(bar);
        });
      }
    }
    const root = this.shadowRoot!;
    if (!this._hass || !this._config) return;
    const map = this._map ?? {};
    const t = this._t;
    if (!this._deviceId) {
      root.innerHTML = `<style>${STYLE}</style><ha-card><div class="empty">${esc(t.noDevice)}</div></ha-card>`;
      return;
    }
    const device = this._hass.devices?.[this._deviceId];
    const name = this._config.name || device?.name_by_user || device?.name || "Dockstream";
    // The weight is a live value: unavailable while the fountain is offline.
    const weight = this._st("weight");
    this._online = !!weight && weight.state !== "unavailable";
    const removed = this._flag("removed") === true;
    const pumpOn = this.on("pump");
    // The fountain's own water state (its light): low, or too low with the
    // pump stopped.
    const waterLevel = removed ? undefined : this._st("waterLevel")?.state;
    const tooLow = waterLevel === "too_low";
    const low = tooLow || waterLevel === "low";

    // Picture: an own picture if configured, else the water drop.
    const picture = this._config.image
      ? `<img src="${esc(this._config.image)}" alt="">`
      : `<div class="drop"><ha-icon icon="${removed ? "mdi:cup-off-outline" : "mdi:water"}"></ha-icon></div>`;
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

    // Title and last visit.
    const seen = this._st("lastSeen");
    const sub = !this._online ? t.offline : seen && !BAD.has(seen.state) ? t.lastSeen.replace("{t}", relativeTime(seen.state, this._lang)) : t.noVisit;
    // Water used today (drinking and evaporation), once there is any.
    // What was drunk, once the integration tells that apart.
    const used = Number(this._st("usedToday")?.state);
    const drinks = Number(this._st("drinksToday")?.state);
    let usedText = "";
    if (this._online && map.drunkToday && drinks > 0) {
      usedText = ` · ${t.drunkToday.replace("{n}", this._fmt("drunkToday"))} (${drinks === 1 ? t.oneDrink : t.drinks.replace("{n}", String(drinks))})`;
    } else if (this._online && !map.drunkToday && Number.isFinite(used) && used > 0) {
      usedText = ` · ${t.usedToday.replace("{n}", this._fmt("usedToday"))}`;
    }
    const head = `
      <div class="head">
        <div class="titles"><div class="name">${esc(name)}</div><div class="sub" data-info="lastSeen">${esc(sub + usedText)}</div></div>
      </div>`;

    // Tiles. Unknown is shown as unknown, never as OK.
    // Water without the container where the integration knows it, else the scale.
    const waterRole: Role = map.waterAmount ? "waterAmount" : "weight";
    const water = this._st(waterRole);
    const grams = water && !BAD.has(water.state) ? this._fmt(waterRole) : null;
    const waterValue = removed ? t.removed : grams === null ? t.unknown : low ? `${grams} · ${tooLow ? t.tooLow : t.low}` : grams;
    const level = Number(this._st("battery")?.state);
    const charging = this.is("batteryState", "charging");
    const batteryValue = Number.isFinite(level) && this._ok("battery") ? `${Math.round(level)} %${charging ? ` · ${t.charging}` : ""}` : t.unknown;
    // A due date as "in 5 d", "today", "Due"; a warning from a week before.
    const due = (role: Role): [string, boolean] => {
      const d = this._st(role);
      if (!d || BAD.has(d.state)) return ["–", false];
      const days = Math.ceil((new Date(d.state).getTime() - Date.now()) / 86400000);
      return [days < 0 ? t.due : days === 0 ? t.today : t.inDays.replace("{n}", String(days)), days <= 7];
    };
    const [filterValue, filterWarn] = due("filter");
    const tiles = `
      <div class="tiles">
        ${this._tile(waterRole, t.water, waterValue, removed || low, !removed && grams === null)}
        ${this._tile("battery", t.battery, batteryValue, Number.isFinite(level) && level < LOW_BATTERY && !charging, batteryValue === t.unknown)}
        ${this._tile("filter", t.filter, filterValue, filterWarn)}
      </div>`;

    const actions = `<div class="actions">${this._action("pump", t.pump, "mdi:water-pump")}${this._action("light", t.light, "mdi:lightbulb-outline")}</div>`;

    // A group shows when it has a row to show; its title then comes first.
    const rows = GROUPS.map(([title, groupRows]) => {
      const shown = groupRows
        .filter(([role, , cond]) => map[role] && (!cond || cond(this)))
        .map(([role, kind, , short]) => this._row(role, kind, short))
        .join("");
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
          ${this._statistics()}
          <div class="rows">${rows}</div>
        </div>
      </ha-card>`;
  }

  private async _call(domain: string, service: string, data: Record<string, unknown>): Promise<void> {
    try {
      await this._hass?.callService(domain, service, data);
    } catch {
      // Home Assistant already showed the error, in the user's language.
    }
  }

  private _onClick(ev: Event): void {
    const el = (ev.target as Element | null)?.closest<HTMLElement>("[data-toggle],[data-press],[data-info],[data-range],[data-bar]");
    if (!el || (el as HTMLButtonElement).disabled) return;
    const d = el.dataset;
    const map = this._map ?? {};
    if (d.bar) {
      this._pick(el);
      return;
    }
    if (d.range) {
      this._range = Number(d.range);
      this._picked = "";
      void this._loadStatistics();
      return;
    }
    if (d.toggle && map[d.toggle as Role]) {
      void this._call("switch", this.on(d.toggle as Role) ? "turn_off" : "turn_on", { entity_id: map[d.toggle as Role] });
    } else if (d.press && map[d.press as Role]) {
      void this._call("button", "press", { entity_id: map[d.press as Role] });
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
    } else if (d.number && map[d.number as Role] && el.value !== "") {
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
  .stats { --drunk: #257de0; --rest: #00b894; --undivided: var(--disabled-color, #9e9e9e); display: flex; flex-direction: column; }
  .stats.dark { --drunk: #338ced; --rest: #00a888; }
  .shead { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .shead .group { margin: 0; }
  .sub2 { margin-top: 8px; font-size: 0.85em; color: var(--secondary-text-color); }
  .ranges { display: flex; gap: 4px; }
  .ranges button { font-size: 0.8em; padding: 4px 10px; border-radius: 12px; color: var(--secondary-text-color); }
  .ranges button.on { background: var(--secondary-background-color); color: var(--primary-text-color); font-weight: 500; }
  .facts { display: flex; flex-wrap: wrap; gap: 2px 14px; margin-top: 6px; font-size: 0.9em; }
  .max { margin-top: 6px; font-size: 0.7em; color: var(--secondary-text-color); border-bottom: 1px solid var(--divider-color); }
  .plot { display: flex; align-items: stretch; height: 84px; border-bottom: 1px solid var(--divider-color); }
  .plot.hours { height: 48px; }
  .bar { flex: 1; min-width: 0; padding: 0 1px; display: flex; flex-direction: column; justify-content: flex-end; align-items: center; }
  .bar i { display: block; width: 100%; max-width: 24px; flex: none; box-sizing: border-box; background-clip: padding-box; }
  .bar i:first-child { border-radius: 4px 4px 0 0; }
  .bar i + i { border-top: 2px solid transparent; }
  .bar.picked, .bar:focus-visible { background: var(--secondary-background-color); outline: none; }
  i.drunk { background-color: var(--drunk); }
  i.rest { background-color: var(--rest); }
  i.undivided { background-color: var(--undivided); }
  .ticks { display: flex; font-size: 0.7em; color: var(--secondary-text-color); }
  .ticks span { flex: 1; min-width: 0; text-align: center; white-space: nowrap; display: flex; justify-content: center; overflow: visible; }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 6px; font-size: 0.8em; color: var(--secondary-text-color); }
  .key { display: flex; align-items: center; gap: 6px; }
  .key i { width: 10px; height: 10px; border-radius: 2px; }
  .readout { min-height: 1.4em; margin-top: 4px; font-size: 0.85em; }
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

class PetlibroMqttFountainCardEditor extends FormEditor {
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
  card: PetlibroMqttFountainCard,
  editor: PetlibroMqttFountainCardEditor,
  name: "PETLIBRO fountain (MQTT)",
  description: "PETLIBRO Dockstream fountain: water, battery, filter, pump, light and settings",
  version: CARD_VERSION,
});
