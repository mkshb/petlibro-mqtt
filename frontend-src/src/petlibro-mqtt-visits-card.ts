/* PETLIBRO visits card. Shipped with the PETLIBRO MQTT (local) integration and
 * served from /petlibro_mqtt/frontend/, so no dashboard resource is needed.
 * The recorded visits of one or all devices, one day at a time: thumbnails,
 * filters, a player inside the card. */
import type { DayCount, Recording, RecordingDevice, RecordingsResult, WithoutVisitResult } from "./shared/api";
import { FormEditor } from "./shared/editor";
import type { FormField, HomeAssistant, LovelaceCardConfig } from "./shared/ha";
import { DOMAIN, errorText, esc, fire, language, registerCard, texts } from "./shared/util";

const VISITS_VERSION = "0.1.0";
const VISITS_TAG = "petlibro-mqtt-visits-card";
const VISITS_PAGE = 12;
// Signed URLs last 12 hours; the list is read again well before.
const VISITS_RELOAD_MS = 10 * 60000;

const EN = {
  title: "Visits", video: "1 video", videos: "{n} videos", today: "Today", yesterday: "Yesterday",
  prevDay: "Previous day", nextDay: "Next day", allDevices: "All devices", all: "All", detected: "Detected", more: "Show more",
  empty: "No videos yet.", emptyOff: "Turn on “Record visits” in the device's options, or press “Record video”.",
  recording: "Recording", manual: "Recorded by hand", interrupted: "Cut off by a restart",
  leadIn: "{n} s before the visit", older: "Older", newer: "Newer", download: "Download", delete: "Delete",
  close: "Close", confirmDelete: "Delete this video?", failed: "Failed", keep: "kept {n} days",
  cat: "Cat", urination: "Urine", defecation: "Stool", softStool: "Soft stool", wateryStool: "Watery stool",
  bloodyUrine: "Blood in urine", bloodyStool: "Blood in stool", worms: "Worms",
  before: "Before", after: "After", waste: "{n} g left", wasteHint: "Tare after minus before the visit (experimental)",
  guess: "{n}?", guessHint: "The camera saw {n}, but the device gave the visit to no pet. It is not counted for {n}.",
  who: "Who was it?", nobody: "Not assigned", assignedHint: "Assigned by hand",
  cleanup: "Delete videos without a visit", cancel: "Cancel", cleanupNone: "No videos without a visit.",
  cleanupHint: "Nothing in these videos points to a visit: no weight, no time on the scale, no pet, no urine or stool. Older videos lack the time on the scale, so a short visit can be among them. Tap a video to check it; one you give to a pet is kept.",
  cleanupDelete: "Delete {n} ({size})", cleanupConfirm: "Delete {n} videos for good?", cleanupDone: "{n} videos deleted",
  cfgDevice: "Device (empty: all)", cfgTitle: "Title (optional)",
};
type Text = Record<keyof typeof EN, string>;
const DE: Text = {
  title: "Besuche", video: "1 Video", videos: "{n} Videos", today: "Heute", yesterday: "Gestern",
  prevDay: "Vorheriger Tag", nextDay: "Nächster Tag", allDevices: "Alle Geräte", all: "Alle", detected: "Erkannt", more: "Mehr anzeigen",
  empty: "Noch keine Videos.", emptyOff: "Schalte „Besuche aufnehmen“ in den Optionen des Geräts ein oder drücke „Video aufnehmen“.",
  recording: "Aufnahme läuft", manual: "Von Hand aufgenommen", interrupted: "Durch einen Neustart abgebrochen",
  leadIn: "{n} s vor dem Besuch", older: "Älter", newer: "Neuer", download: "Herunterladen", delete: "Löschen",
  close: "Schließen", confirmDelete: "Dieses Video löschen?", failed: "Fehlgeschlagen", keep: "{n} Tage aufbewahrt",
  cat: "Katze", urination: "Urin", defecation: "Kot", softStool: "Weicher Kot", wateryStool: "Wässriger Kot",
  bloodyUrine: "Blut im Urin", bloodyStool: "Blut im Kot", worms: "Würmer",
  before: "Vorher", after: "Nachher", waste: "{n} g hinterlassen", wasteHint: "Tara nach minus vor dem Besuch (experimentell)",
  guess: "{n}?", guessHint: "Die Kamera hat {n} gesehen, das Gerät hat den Besuch aber keinem Haustier zugeordnet. Er zählt nicht für {n}.",
  who: "Wer war das?", nobody: "Nicht zugeordnet", assignedHint: "Von Hand zugeordnet",
  cleanup: "Videos ohne Besuch löschen", cancel: "Abbrechen", cleanupNone: "Keine Videos ohne Besuch.",
  cleanupHint: "In diesen Videos deutet nichts auf einen Besuch hin: kein Gewicht, keine Zeit auf der Waage, kein Haustier, kein Urin oder Kot. Bei älteren Videos fehlt die Zeit auf der Waage, ein kurzer Besuch kann also dabei sein. Tippe auf ein Video, um es zu prüfen; ordnest du es einem Haustier zu, bleibt es erhalten.",
  cleanupDelete: "{n} löschen ({size})", cleanupConfirm: "{n} Videos endgültig löschen?", cleanupDone: "{n} Videos gelöscht",
  cfgDevice: "Gerät (leer: alle)", cfgTitle: "Titel (optional)",
};
const VISITS_TEXT = { en: EN as Text, de: DE };

// Detection types of the device (seen: cat, urination, soft_stool) and the
// app's findings; unknown ones are matched by their stem.
const DETECTIONS: Record<string, [string, string]> = {
  cat: ["cat", "mdi:cat"],
  urination: ["urination", "mdi:water"],
  soft_stool: ["softStool", "mdi:emoticon-poop"],
  watery_poop: ["wateryStool", "mdi:emoticon-poop"],
  bloody_pee: ["bloodyUrine", "mdi:alert-circle"],
  bloody_poop: ["bloodyStool", "mdi:alert-circle"],
  worms_in_poop: ["worms", "mdi:alert-circle"],
};

/** Text key (or raw name) and icon of a detection type. */
function detectionInfo(raw: string): [string, string] {
  const name = String(raw).toLowerCase();
  const known = DETECTIONS[name];
  if (known) return known;
  if (/urin|pee/.test(name)) return ["urination", "mdi:water"];
  if (/stool|poop|fec/.test(name)) return [name.includes("_") ? name : "defecation", "mdi:emoticon-poop"];
  return [name, "mdi:paw"];
}

interface VisitsCardConfig extends LovelaceCardConfig {
  device_id?: string;
  title?: string;
}

class PetlibroMqttVisitsCard extends HTMLElement {
  private _config?: VisitsCardConfig;
  private _hass?: HomeAssistant;
  /** The visits of the shown day; null while loading. */
  private _items: Recording[] | null = null;
  private _devices: RecordingDevice[] = [];
  /** The devices for the device filter (all of them, also while one is chosen). */
  private _deviceOptions: RecordingDevice[] = [];
  private _days: DayCount[] = [];
  /** The day chosen; null: the newest day with visits, also when a new one starts. */
  private _day: string | null = null;
  private _shownDay: string | null = null;
  private _seq = 0;
  private _shown = VISITS_PAGE;
  private _filter = { kind: "all", device: "" };
  private _open: string | null = null;
  /** Videos without a visit, shown before they are deleted; null: not asked. */
  private _cleanup: WithoutVisitResult | null = null;
  private _deleting = false;
  /** The info block under the playing video, as rendered. */
  private _shownInfo = "";
  private _watchKey: string | null = null;
  private _error: string | null = null;
  private _timer?: ReturnType<typeof setInterval>;

  static getConfigElement(): HTMLElement {
    return document.createElement(`${VISITS_TAG}-editor`);
  }

  static getStubConfig(): VisitsCardConfig {
    return {};
  }

  setConfig(config: VisitsCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    this._items = null;
    this._devices = [];
    this._deviceOptions = [];
    this._days = [];
    this._day = null;
    this._shownDay = null;
    this._shown = VISITS_PAGE;
    this._filter = { kind: "all", device: "" };
    this._open = null;
    this._cleanup = null;
    this._watchKey = null;
    if (!this.shadowRoot) {
      // Listeners once: setConfig runs again with every change in the editor.
      const root = this.attachShadow({ mode: "open" });
      root.addEventListener("click", (ev) => this._onClick(ev));
      root.addEventListener("change", (ev) => this._onChange(ev));
    }
    this._render();
    void this._load();
  }

  set hass(hass: HomeAssistant) {
    const first = !this._hass;
    this._hass = hass;
    // Read the list again when a recording starts or ends anywhere shown.
    const key = this._watched().map((id) => `${id}=${hass.states[id]?.state}`).join("|");
    if (key !== this._watchKey) {
      const changed = this._watchKey !== null;
      this._watchKey = key;
      if (changed) void this._load();
      else this._render();
    }
    if (first) void this._load();
  }

  connectedCallback(): void {
    this._timer = setInterval(() => void this._load(), VISITS_RELOAD_MS);
  }

  disconnectedCallback(): void {
    clearInterval(this._timer);
    this._timer = undefined;
  }

  getCardSize(): number {
    return 8;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  private get _lang(): string {
    return language(this._hass);
  }

  private get _t(): Text {
    return texts(VISITS_TEXT, this._lang);
  }

  private get _tz(): string | undefined {
    return this._hass?.locale?.time_zone === "server" ? this._hass?.config?.time_zone : undefined;
  }

  // The recorder entities (recording now, last recording) of the shown devices.
  private _watched(): string[] {
    const ids: string[] = [];
    for (const ent of Object.values(this._hass?.entities || {})) {
      if (!ent || ent.platform !== DOMAIN) continue;
      if (!["recording", "last_recording"].includes(ent.translation_key ?? "")) continue;
      if (this._config?.device_id && ent.device_id !== this._config.device_id) continue;
      ids.push(ent.entity_id);
    }
    return ids.sort();
  }

  private get _recordingNow(): boolean {
    return this._watched().some((id) => id.startsWith("binary_sensor.") && this._hass?.states[id]?.state === "on");
  }

  // The visits of one day (the chosen one, else the newest) and the list of days.
  private async _load(): Promise<void> {
    if (!this._hass) return;
    const seq = ++this._seq; // a newer request wins
    const msg: Record<string, unknown> = { type: `${DOMAIN}/recordings`, day: this._day || "latest" };
    const device = this._config?.device_id || this._filter.device;
    if (device) msg.device_id = device;
    let result: RecordingsResult;
    try {
      result = await this._hass.callWS<RecordingsResult>(msg);
    } catch (err) {
      if (seq !== this._seq) return;
      this._error = errorText(err);
      this._items = this._items || [];
      this._render();
      return;
    }
    if (seq !== this._seq) return;
    const days = result.days || [];
    if (this._day && !days.some((d) => d.day === this._day)) {
      // The chosen day is gone (deleted or cleaned up): back to the newest.
      this._day = null;
      void this._load();
      return;
    }
    this._items = result.recordings || [];
    this._days = days;
    this._shownDay = result.day || null;
    this._devices = result.devices || [];
    if (!this._filter.device) this._deviceOptions = this._devices;
    this._error = null;
    if (this._open && !this._openItem()) this._open = null;
    this._render();
  }

  private _goto(day: string): void {
    if (!day || day === this._shownDay) return;
    this._day = day === this._days[0]?.day ? null : day;
    this._shownDay = day;
    this._items = null;
    this._open = null;
    this._shown = VISITS_PAGE;
    this._filter.kind = "all";
    this._render();
    void this._load();
  }

  // ── formatting ─────────────────────────────────────────────
  private _time(item: Recording): string {
    const d = new Date(item.start ?? "");
    return Number.isFinite(d.getTime()) ? d.toLocaleTimeString(this._lang, { hour: "2-digit", minute: "2-digit", timeZone: this._tz }) : "";
  }

  private _dayLabel(day: string): string {
    const t = this._t;
    const fmt = (d: Date) => d.toLocaleDateString("sv-SE", { timeZone: this._tz });
    const now = new Date();
    if (day === fmt(now)) return t.today;
    if (day === fmt(new Date(now.getTime() - 86400000))) return t.yesterday;
    const d = new Date(`${day}T12:00:00`);
    return Number.isFinite(d.getTime())
      ? d.toLocaleDateString(this._lang, { weekday: "short", day: "numeric", month: "short" })
      : day;
  }

  private _duration(seconds: number | null | undefined): string {
    if (typeof seconds !== "number") return "";
    const s = Math.round(seconds);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  private _size(bytes: number): string {
    if (!bytes) return "0 MB";
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
  }

  private _detections(item: Recording): { label: string; icon: string }[] {
    const seen = new Map<string, { label: string; icon: string }>();
    const named = this._pets(item).length > 0 || this._guesses(item).length > 0;
    for (const raw of item.detections || []) {
      const [key, icon] = detectionInfo(raw);
      // "Cat" says nothing more once the device named the cat.
      if (key === "cat" && named) continue;
      const label = (this._t as Record<string, string>)[key] || key.replace(/_/g, " ");
      if (!seen.has(key)) seen.set(key, { label, icon });
    }
    return [...seen.values()];
  }

  private _pets(item: Recording): string[] {
    return (item.pets || []).map((p) => p?.name).filter(Boolean);
  }

  // The camera's matches when the device gave the visit to no pet: a guess.
  private _guesses(item: Recording): string[] {
    if (item.assigned || this._pets(item).length) return [];
    return (item.camera_pets || []).map((p) => p?.name).filter(Boolean);
  }

  private _guessHint(names: string[]): string {
    return this._t.guessHint.replaceAll("{n}", names.join(", "));
  }

  // ── filtering ──────────────────────────────────────────────
  private _filtered(): Recording[] {
    if (this._cleanup) return this._cleanup.recordings;
    const { kind } = this._filter;
    return (this._items || []).filter((item) => {
      if (kind === "detected") return (item.detections || []).length > 0;
      if (kind.startsWith("pet:")) return this._pets(item).includes(kind.slice(4));
      return true;
    });
  }

  // ── rendering ──────────────────────────────────────────────
  private _render(): void {
    const root = this.shadowRoot;
    if (!root || !this._config) return;
    const t = this._t;
    const items = this._items;
    const recording = this._hass ? this._recordingNow : false;
    const count = this._devices.reduce((sum, d) => sum + (d.count || 0), 0);
    const usage = this._devices.reduce((sum, d) => sum + (d.usage || 0), 0);
    const keep = this._devices.length === 1 ? this._devices[0]?.keep_days : null;
    const sub = items
      ? [count === 1 ? t.video : t.videos.replace("{n}", String(count)), this._size(usage), keep ? t.keep.replace("{n}", String(keep)) : null]
          .filter(Boolean)
          .join(" · ")
      : "";
    const header = `
      <div class="head">
        <div class="titles"><div class="name">${esc(this._config.title || t.title)}</div><div class="sub">${esc(sub)}</div></div>
        ${recording ? `<span class="rec"><span class="recdot"></span>${esc(t.recording)}</span>` : ""}
      </div>`;

    const spinner = `<div class="loading"><ha-circular-progress indeterminate size="small"></ha-circular-progress></div>`;
    let body: string;
    if (!items && !this._days.length) {
      body = spinner;
    } else if (!items) {
      body = this._filters() + spinner;
    } else if (this._open) {
      body = this._player();
    } else if (this._cleanup) {
      body = this._preview(this._cleanup);
    } else if (!this._days.length) {
      const off = this._devices.length && this._devices.every((d) => !d.enabled);
      body = `<div class="empty"><ha-icon icon="mdi:filmstrip-box-multiple"></ha-icon><div>${esc(t.empty)}</div>${off || !this._devices.length ? `<div class="hint">${esc(t.emptyOff)}</div>` : ""}</div>`;
    } else {
      body = this._filters() + this._grid();
      if (this._hass?.user?.is_admin) body += `<button class="tidy" data-cleanup="show"><ha-icon icon="mdi:broom"></ha-icon>${esc(t.cleanup)}</button>`;
    }
    const error = this._error ? `<div class="error">${esc(t.failed)}: ${esc(this._error)}</div>` : "";
    if (!root.querySelector("ha-card")) {
      root.innerHTML = `<style>${VISITS_STYLE}</style><ha-card><div class="top"></div><div class="body"></div></ha-card>`;
    }
    root.querySelector(".top")!.innerHTML = header + error;
    // A playing video stays when the list is read again.
    const bodyEl = root.querySelector<HTMLElement>(".body")!;
    const playing = bodyEl.querySelector("video")?.dataset.id;
    if (this._open && playing === this._open) {
      const item = this._openItem();
      const info = item ? this._info(item) : "";
      // Only when it changed: an open list of pets would close.
      if (item && info !== this._shownInfo) bodyEl.querySelector(".info")!.innerHTML = this._shownInfo = info;
      return;
    }
    const open = this._open ? this._openItem() : undefined;
    this._shownInfo = open ? this._info(open) : "";
    bodyEl.innerHTML = body;
  }

  private _filters(): string {
    const t = this._t;
    const items = this._items || [];
    const days = this._days;
    const index = days.findIndex((d) => d.day === this._shownDay);
    const older = index >= 0 ? days[index + 1] : undefined;
    const newer = index > 0 ? days[index - 1] : undefined;
    const pets = [...new Set(items.flatMap((i) => this._pets(i)))];
    const chip = (kind: string, label: string) =>
      `<button class="chip ${this._filter.kind === kind ? "sel" : ""}" data-kind="${esc(kind)}">${esc(label)}</button>`;
    const hasDetections = items.some((i) => (i.detections || []).length);
    const devices = this._deviceOptions;
    return `
      <div class="filters">
        <div class="daynav">
          <button class="nav" data-goto="${esc(older?.day || "")}" ${older ? "" : "disabled"} title="${esc(t.prevDay)}" aria-label="${esc(t.prevDay)}"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
          <select data-day aria-label="${esc(t.title)}">
            ${days.map((d) => `<option value="${esc(d.day)}" ${d.day === this._shownDay ? "selected" : ""}>${esc(`${this._dayLabel(d.day)} · ${d.count}`)}</option>`).join("")}
          </select>
          <button class="nav" data-goto="${esc(newer?.day || "")}" ${newer ? "" : "disabled"} title="${esc(t.nextDay)}" aria-label="${esc(t.nextDay)}"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
        </div>
        ${!this._config?.device_id && devices.length > 1 ? `
        <select data-device aria-label="${esc(t.allDevices)}">
          <option value="">${esc(t.allDevices)}</option>
          ${devices.map((d) => `<option value="${esc(d.device_id)}" ${d.device_id === this._filter.device ? "selected" : ""}>${esc(d.device)}</option>`).join("")}
        </select>` : ""}
        ${hasDetections || pets.length ? chip("all", t.all) : ""}
        ${hasDetections ? chip("detected", t.detected) : ""}
        ${pets.map((p) => chip(`pet:${p}`, p)).join("")}
      </div>`;
  }

  // The videos without a visit, and the button that deletes exactly these.
  private _preview(found: WithoutVisitResult): string {
    const t = this._t;
    const n = found.recordings.length;
    return `
      <div class="preview">
        <div class="when">${esc(t.cleanup)}</div>
        <div class="hint">${esc(n ? t.cleanupHint : t.cleanupNone)}</div>
        <div class="controls">
          <button class="btn" data-cleanup="cancel"><ha-icon icon="mdi:chevron-left"></ha-icon>${esc(t.cancel)}</button>
          <span class="spacer"></span>
          ${n ? `<button class="btn danger" data-cleanup="delete" ${this._deleting ? "disabled" : ""}><ha-icon icon="mdi:delete-outline"></ha-icon>${esc(t.cleanupDelete.replace("{n}", String(n)).replace("{size}", this._size(found.size)))}</button>` : ""}
        </div>
      </div>${n ? this._grid() : ""}`;
  }

  private _grid(): string {
    const t = this._t;
    const items = this._filtered();
    const shown = items.slice(0, this._shown);
    const multi = this._deviceOptions.length > 1;
    let html = `<div class="grid">`;
    for (const item of shown) {
      const marks = this._detections(item).map((d) => `<ha-icon icon="${d.icon}" title="${esc(d.label)}"></ha-icon>`);
      if (item.trigger === "manual") marks.push(`<ha-icon icon="mdi:gesture-tap" title="${esc(t.manual)}"></ha-icon>`);
      if (item.trigger === "interrupted") marks.push(`<ha-icon icon="mdi:alert-outline" title="${esc(t.interrupted)}"></ha-icon>`);
      const pets = this._pets(item);
      const guesses = this._guesses(item);
      html += `
        <button class="tile" data-open="${esc(item.id)}" aria-label="${esc(`${this._dayLabel(item.day)} ${this._time(item)}`)}">
          ${item.thumbnail ? `<img loading="lazy" alt="" src="${esc(item.thumbnail)}">` : `<ha-icon class="nothumb" icon="mdi:filmstrip"></ha-icon>`}
          ${marks.length ? `<span class="marks">${marks.join("")}</span>` : ""}
          ${pets.length ? `<span class="pet">${esc(pets.join(", "))}</span>` : ""}
          ${guesses.length ? `<span class="pet guess" title="${esc(this._guessHint(guesses))}">${esc(t.guess.replace("{n}", guesses.join(", ")))}</span>` : ""}
          <span class="meta"><span class="where">${this._cleanup ? `${esc(this._dayLabel(item.day))}, ` : ""}${esc(this._time(item))}${multi ? ` · ${esc(item.device || "")}` : ""}</span><span>${esc(this._duration(item.duration))}</span></span>
        </button>`;
    }
    html += "</div>";
    if (items.length > shown.length) html += `<button class="more" data-more="1">${esc(t.more)}</button>`;
    return html;
  }

  private _openItem(): Recording | undefined {
    return (this._cleanup?.recordings || this._items || []).find((i) => i.id === this._open);
  }

  // Which pet it was, for administrators: the pets the device knows, or none.
  private _assign(item: Recording): string {
    const t = this._t;
    const pets = this._devices.find((d) => d.device_id === item.device_id)?.pets || [];
    if (!this._hass?.user?.is_admin || !pets.length) return "";
    const current = item.pets?.length === 1 ? item.pets[0]?.id : undefined;
    const several = (item.pets?.length ?? 0) > 1;
    return `
          <label class="who"><ha-icon icon="mdi:cat"></ha-icon><span>${esc(t.who)}</span>
            <select data-assign="${esc(item.id)}">
              ${several ? `<option value="-" selected disabled>${esc(this._pets(item).join(", "))}</option>` : ""}
              <option value="" ${item.pets?.length ? "" : "selected"}>${esc(t.nobody)}</option>
              ${pets.map((p) => `<option value="${p.id}" ${p.id === current ? "selected" : ""}>${esc(p.name)}</option>`).join("")}
            </select>
          </label>`;
  }

  // Time, tags and the pet of the open visit; changes while the video plays.
  private _info(item: Recording): string {
    const t = this._t;
    const tags = [
      ...this._detections(item).map((d) => `<span class="tag"><ha-icon icon="${d.icon}"></ha-icon>${esc(d.label)}</span>`),
      ...this._pets(item).map((p) => `<span class="tag" ${item.assigned ? `title="${esc(t.assignedHint)}"` : ""}><ha-icon icon="mdi:cat"></ha-icon>${esc(p)}</span>`),
      ...this._guesses(item).map((p) => `<span class="tag guess" title="${esc(this._guessHint([p]))}"><ha-icon icon="mdi:cat"></ha-icon>${esc(t.guess.replace("{n}", p))}</span>`),
    ];
    if (typeof item.weight === "number") {
      const weight = item.weight >= 1000
        ? `${(item.weight / 1000).toLocaleString(this._lang, { maximumFractionDigits: 2 })} kg`
        : `${item.weight} g`;
      tags.push(`<span class="tag"><ha-icon icon="mdi:scale"></ha-icon>${esc(weight)}</span>`);
    }
    if (typeof item.waste === "number" && item.waste >= 1) {
      tags.push(`<span class="tag" title="${esc(t.wasteHint)}"><ha-icon icon="mdi:weight-gram"></ha-icon>${esc(t.waste.replace("{n}", String(Math.round(item.waste))))}</span>`);
    }
    if (item.trigger === "manual") tags.push(`<span class="tag"><ha-icon icon="mdi:gesture-tap"></ha-icon>${esc(t.manual)}</span>`);
    if (item.trigger === "interrupted") tags.push(`<span class="tag"><ha-icon icon="mdi:alert-outline"></ha-icon>${esc(t.interrupted)}</span>`);
    if ((item.lead_in ?? 0) >= 1) tags.push(`<span class="tag"><ha-icon icon="mdi:history"></ha-icon>${esc(t.leadIn.replace("{n}", String(Math.round(item.lead_in ?? 0))))}</span>`);
    return `
          <div class="when">${esc(this._dayLabel(item.day))}, ${esc(this._time(item))} · ${esc(this._duration(item.duration))}${this._devices.length > 1 ? ` · ${esc(item.device || "")}` : ""}</div>
          ${tags.length ? `<div class="tags">${tags.join("")}</div>` : ""}${this._assign(item)}`;
  }

  private _player(): string {
    const t = this._t;
    const items = this._filtered();
    const index = items.findIndex((i) => i.id === this._open);
    const item = items[index] || this._openItem();
    if (!item) return "";
    const newer = index > 0 ? items[index - 1] : null;
    const older = index >= 0 && index < items.length - 1 ? items[index + 1] : null;
    const admin = !!this._hass?.user?.is_admin;
    const shots = ([["before", t.before], ["after", t.after]] as const)
      .map(([key, label]) => [item[key], label] as const)
      .filter(([url]) => url)
      .map(([url, label]) => `
            <a class="shot" href="${esc(url)}" target="_blank" rel="noopener"><img loading="lazy" alt="${esc(label)}" src="${esc(url)}"><span>${esc(label)}</span></a>`)
      .join("");
    return `
      <div class="player">
        <video data-id="${esc(item.id)}" controls autoplay playsinline muted preload="metadata" ${item.thumbnail ? `poster="${esc(item.thumbnail)}"` : ""} src="${esc(item.video)}"></video>
        <div class="info">${this._info(item)}</div>
        ${shots ? `<div class="shots">${shots}
        </div>` : ""}
        <div class="controls">
          <button class="btn" data-open="${esc(newer?.id || "")}" ${newer ? "" : "disabled"}><ha-icon icon="mdi:chevron-left"></ha-icon>${esc(t.newer)}</button>
          <button class="btn" data-open="${esc(older?.id || "")}" ${older ? "" : "disabled"}>${esc(t.older)}<ha-icon icon="mdi:chevron-right"></ha-icon></button>
          <span class="spacer"></span>
          <a class="icon" href="${esc(item.video)}" download title="${esc(t.download)}" aria-label="${esc(t.download)}"><ha-icon icon="mdi:download"></ha-icon></a>
          ${admin ? `<button class="icon" data-delete="${esc(item.id)}" title="${esc(t.delete)}" aria-label="${esc(t.delete)}"><ha-icon icon="mdi:delete-outline"></ha-icon></button>` : ""}
          <button class="icon" data-close="1" title="${esc(t.close)}" aria-label="${esc(t.close)}"><ha-icon icon="mdi:close"></ha-icon></button>
        </div>
      </div>`;
  }

  // ── events ─────────────────────────────────────────────────
  private _onClick(ev: Event): void {
    const el = (ev.target as Element | null)?.closest<HTMLElement>("[data-open],[data-close],[data-more],[data-kind],[data-delete],[data-goto],[data-cleanup]");
    if (!el || (el as HTMLButtonElement).disabled) return;
    const d = el.dataset;
    if (d.cleanup) {
      if (d.cleanup === "delete") void this._deleteWithoutVisit();
      else if (d.cleanup === "show") void this._showCleanup();
      else {
        this._cleanup = null;
        this._shown = VISITS_PAGE;
        this._render();
      }
      return;
    }
    if (d.goto !== undefined) {
      this._goto(d.goto);
      return;
    }
    if (d.open !== undefined) {
      if (d.open) {
        this._open = d.open;
        this._render();
      }
      return;
    }
    if (d.close) {
      this._open = null;
      this._render();
      return;
    }
    if (d.more) {
      this._shown += VISITS_PAGE;
      this._render();
      return;
    }
    if (d.kind) {
      this._filter.kind = d.kind;
      this._shown = VISITS_PAGE;
      this._render();
      return;
    }
    if (d.delete) void this._delete(d.delete);
  }

  private _onChange(ev: Event): void {
    const el = ev.target as HTMLSelectElement | null;
    if (el?.dataset?.device !== undefined) {
      this._filter.device = el.value;
      this._filter.kind = "all";
      this._day = null;
      this._items = null;
      this._open = null;
      this._shown = VISITS_PAGE;
      this._render();
      void this._load();
    } else if (el?.dataset?.day !== undefined) {
      this._goto(el.value);
    } else if (el?.dataset?.assign) {
      void this._setPet(el.dataset.assign, el.value ? Number(el.value) : null);
    }
  }

  private async _setPet(id: string, petId: number | null): Promise<void> {
    try {
      await this._hass?.callWS({ type: `${DOMAIN}/recordings/assign`, recording: id, pet_id: petId });
    } catch (err) {
      this._shownInfo = ""; // show the old choice again
      fire(this, "hass-notification", { message: `${this._t.failed}: ${errorText(err)}` });
    }
    await this._reload();
  }

  // The list, and the preview of the clean-up while it is shown.
  private async _reload(): Promise<void> {
    if (this._cleanup) await this._loadCleanup();
    await this._load();
  }

  private async _loadCleanup(): Promise<void> {
    const msg: Record<string, unknown> = { type: `${DOMAIN}/recordings/without_visit` };
    const device = this._config?.device_id || this._filter.device;
    if (device) msg.device_id = device;
    try {
      this._cleanup = (await this._hass?.callWS<WithoutVisitResult>(msg)) ?? null;
    } catch (err) {
      fire(this, "hass-notification", { message: `${this._t.failed}: ${errorText(err)}` });
    }
  }

  private async _showCleanup(): Promise<void> {
    await this._loadCleanup();
    this._shown = VISITS_PAGE;
    this._render();
  }

  private async _deleteWithoutVisit(): Promise<void> {
    const found = this._cleanup;
    if (!found || this._deleting) return;
    const t = this._t;
    if (!window.confirm(t.cleanupConfirm.replace("{n}", String(found.recordings.length)))) return;
    this._deleting = true;
    this._render();
    try {
      const result = await this._hass?.callWS<{ deleted: number }>({
        type: `${DOMAIN}/recordings/delete_without_visit`,
        recordings: found.recordings.map((i) => i.id),
      });
      this._cleanup = null;
      this._shown = VISITS_PAGE;
      fire(this, "hass-notification", { message: t.cleanupDone.replace("{n}", String(result?.deleted ?? 0)) });
    } catch (err) {
      fire(this, "hass-notification", { message: `${t.failed}: ${errorText(err)}` });
      await this._loadCleanup(); // some may be gone already
    }
    this._deleting = false;
    await this._load();
  }

  private async _delete(id: string): Promise<void> {
    if (!window.confirm(this._t.confirmDelete)) return;
    const items = this._filtered();
    const index = items.findIndex((i) => i.id === id);
    const next = items[index + 1] || items[index - 1];
    try {
      await this._hass?.callWS({ type: `${DOMAIN}/recordings/delete`, recording: id });
      this._open = next ? next.id : null;
      await this._reload();
    } catch (err) {
      fire(this, "hass-notification", { message: `${this._t.failed}: ${errorText(err)}` });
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
  .tidy { align-self: flex-start; display: flex; align-items: center; gap: 6px; font-size: 0.85em; color: var(--secondary-text-color);
    --mdc-icon-size: 18px; }
  .preview { display: flex; flex-direction: column; gap: 8px; }
  .preview .hint { max-width: none; color: var(--secondary-text-color); }
  .btn.danger { padding: 6px 12px; gap: 6px; color: #fff; background: var(--error-color, #db4437); }
  .player { display: flex; flex-direction: column; gap: 10px; }
  video { width: 100%; aspect-ratio: 16 / 9; border-radius: 10px; background: #000; display: block; }
  .when { font-weight: 500; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
  .tag { display: flex; align-items: center; gap: 4px; padding: 3px 10px; border-radius: 12px; font-size: 0.8em;
    background: var(--secondary-background-color); color: var(--secondary-text-color); --mdc-icon-size: 16px; }
  .who { display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 0.9em; --mdc-icon-size: 18px; }
  .who select { font-size: 1em; }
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

class PetlibroMqttVisitsCardEditor extends FormEditor {
  protected schema(): FormField[] {
    return [
      { name: "device_id", selector: { device: { filter: { integration: DOMAIN } } } },
      { name: "title", selector: { text: {} } },
    ];
  }

  protected label(name: string, lang: string): string | undefined {
    const t = texts(VISITS_TEXT, lang);
    return ({ device_id: t.cfgDevice, title: t.cfgTitle } as Record<string, string>)[name];
  }
}

registerCard({
  tag: VISITS_TAG,
  card: PetlibroMqttVisitsCard,
  editor: PetlibroMqttVisitsCardEditor,
  name: "PETLIBRO visits (MQTT)",
  description: "Recorded visits of PETLIBRO devices, one day at a time: thumbnails, filters and a player",
  version: VISITS_VERSION,
});
