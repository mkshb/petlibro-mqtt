/* PETLIBRO pet card. Shipped with the PETLIBRO MQTT (local) integration and
 * served from /petlibro_mqtt/frontend/, so no dashboard resource is needed.
 * One pet: picture, today's visits, weight, last visit, history from Home
 * Assistant's long-term statistics. */
import type { Recording, RecordingsResult } from "./shared/api";
import { FormEditor } from "./shared/editor";
import type { FormField, HassEntity, HomeAssistant, LovelaceCardConfig } from "./shared/ha";
import { DOMAIN, esc, language, registerCard, relativeTime, texts } from "./shared/util";

const PET_VERSION = "0.1.0";
const PET_TAG = "petlibro-mqtt-pet-card";
const PET_RELOAD_MS = 10 * 60000;

const EN = {
  visits: "Visits", urine: "Urine", stool: "Stool", today: "Today",
  weight: "Weight", left: "Left at last visit",
  lastVisit: "Last visit {t}", noVisit: "No visit yet", via: "on {d}",
  visits7: "Visits, last 7 days", weight30: "Weight, last 30 days", noHistory: "Collecting history …",
  noPet: "No pet found. Pets appear once the device knows them (cloud relay on once).",
  play: "Play the last visit", trendUp: "heavier than the 7-day average", trendDown: "lighter than the 7-day average",
  cfgPet: "Pet", cfgName: "Name (optional)", cfgMedia: "Picture from Media (optional)", cfgImageEntity: "Picture from an entity (optional, e.g. image.…_avatar)", cfgImage: "Picture URL (optional)",
};
type Text = Record<keyof typeof EN, string>;
const DE: Text = {
  visits: "Besuche", urine: "Urin", stool: "Kot", today: "Heute",
  weight: "Gewicht", left: "Beim letzten Besuch hinterlassen",
  lastVisit: "Zuletzt {t}", noVisit: "Noch kein Besuch", via: "an {d}",
  visits7: "Besuche, letzte 7 Tage", weight30: "Gewicht, letzte 30 Tage", noHistory: "Verlauf wird gesammelt …",
  noPet: "Kein Haustier gefunden. Haustiere erscheinen, sobald das Gerät sie kennt (Cloud-Brücke einmal an).",
  play: "Letzten Besuch abspielen", trendUp: "schwerer als im 7-Tage-Mittel", trendDown: "leichter als im 7-Tage-Mittel",
  cfgPet: "Haustier", cfgName: "Name (optional)", cfgMedia: "Bild aus Medien (optional)", cfgImageEntity: "Bild aus einer Entität (optional, z. B. image.…_avatar)", cfgImage: "Bild-URL (optional)",
};
const PET_TEXT = { en: EN as Text, de: DE };

interface PetCardConfig extends LovelaceCardConfig {
  device_id?: string;
  name?: string;
  media?: { media_content_id?: string; media_content_type?: string };
  image_entity?: string;
  image?: string;
}

interface PetDevice {
  /** Device registry ID. */
  id: string;
  /** The pet's ID at PETLIBRO. */
  petId: number;
  name: string;
}

/** A point of Home Assistant's long-term statistics, per day. */
interface StatPoint {
  start: number | string;
  change?: number | null;
  mean?: number | null;
}

interface History {
  visits: { start: number | string; value: number }[];
  weight: { start: number | string; value: number }[];
}

// Pet devices of the integration: identifier (petlibro_mqtt, pet_<id>).
function petDevices(hass: HomeAssistant | undefined): PetDevice[] {
  const pets: PetDevice[] = [];
  for (const device of Object.values(hass?.devices || {})) {
    const ident = (device.identifiers || []).find(([d, i]) => d === DOMAIN && String(i).startsWith("pet_"));
    if (ident) pets.push({ id: device.id, petId: Number(String(ident[1]).slice(4)), name: device.name_by_user || device.name || "" });
  }
  return pets.sort((a, b) => String(a.name).localeCompare(String(b.name)));
}

class PetlibroMqttPetCard extends HTMLElement {
  private _config?: PetCardConfig;
  private _hass?: HomeAssistant;
  private _key: string | null = null;
  private _lastVisitState?: string;
  private _history: History | null = null;
  /** The pet's last recorded visit: undefined until read, null if none. */
  private _clip: Recording | null | undefined = undefined;
  private _portrait: string | null = null;
  private _playing = false;
  private _loading = false;
  private _mediaUrl: string | null = null;
  private _mediaFor: string | null = null;
  private _timer?: ReturnType<typeof setInterval>;

  static getConfigElement(): HTMLElement {
    return document.createElement(`${PET_TAG}-editor`);
  }

  static getStubConfig(hass: HomeAssistant): PetCardConfig {
    const [pet] = petDevices(hass);
    return pet ? { device_id: pet.id } : {};
  }

  setConfig(config: PetCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    this._config = { ...config };
    if (this._mediaFor !== config.media?.media_content_id) {
      this._mediaUrl = null;
      this._mediaFor = null;
    }
    this._history = null;
    this._clip = undefined;
    this._playing = false;
    this._key = null;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" }).addEventListener("click", (ev) => this._onClick(ev));
    }
    this._render();
  }

  set hass(hass: HomeAssistant) {
    const first = !this._hass;
    this._hass = hass;
    const pet = this._pet;
    const ids = pet ? this._entityIds(pet.id) : [];
    const key = [pet?.id, hass.locale?.language, ...ids.map((id) => `${id}=${hass.states[id]?.state}`)].join("|");
    if (key === this._key) return;
    const visitChanged = this._key !== null && this._lastVisitState !== this._st("pet_summary_last_visit")?.state;
    this._key = key;
    this._lastVisitState = this._st("pet_summary_last_visit")?.state;
    if (first || visitChanged) void this._load();
    this._render();
  }

  connectedCallback(): void {
    this._timer = setInterval(() => void this._load(), PET_RELOAD_MS);
  }

  disconnectedCallback(): void {
    clearInterval(this._timer);
    this._timer = undefined;
  }

  getCardSize(): number {
    return 7;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 6 };
  }

  private get _lang(): string {
    return language(this._hass);
  }

  private get _t(): Text {
    return texts(PET_TEXT, this._lang);
  }

  private get _pet(): PetDevice | undefined {
    const pets = petDevices(this._hass);
    return pets.find((p) => p.id === this._config?.device_id) || (!this._config?.device_id ? pets[0] : undefined);
  }

  private _entityIds(deviceId: string): string[] {
    return Object.values(this._hass?.entities || {})
      .filter((e) => e && e.platform === DOMAIN && e.device_id === deviceId)
      .map((e) => e.entity_id);
  }

  // Entities of the pet by translation key. Per-device sensors exist once per
  // litter box; `source` picks the one of that device.
  private _byKey(key: string): string[] {
    const pet = this._pet;
    if (!pet || !this._hass) return [];
    return Object.values(this._hass.entities)
      .filter((e) => e && e.platform === DOMAIN && e.device_id === pet.id && e.translation_key === key)
      .map((e) => e.entity_id);
  }

  private _st(key: string, source?: string): HassEntity | undefined {
    const ids = this._byKey(key);
    const id = source ? ids.find((i) => this._source(i) === source) : ids[0];
    return id ? this._hass?.states[id] : undefined;
  }

  // The litter box a per-device sensor belongs to: its device ID, which the
  // integration gives as an attribute. Names are only a fallback (older
  // versions): users rename devices and entities, and two can be alike.
  private _source(entityId: string): string {
    const state = this._hass?.states[entityId];
    const device = state?.attributes?.source_device_id;
    if (typeof device === "string" && device) return device;
    const match = (state?.attributes?.friendly_name || "").match(/\(([^()]+)\)\s*$/);
    return match?.[1] ?? "";
  }

  // The name to show for a source: the device's name, as the user set it.
  private _sourceName(source: string): string {
    const device = this._hass?.devices?.[source];
    return device ? device.name_by_user || device.name || source : source;
  }

  // The litter box of the latest visit; its sensors give weight and duration.
  private get _latestSource(): { time: number; source: string; id: string } | null {
    let best: { time: number; source: string; id: string } | null = null;
    for (const id of this._byKey("pet_last_visit")) {
      const s = this._hass?.states[id];
      const time = Date.parse(s?.state ?? "");
      if (Number.isFinite(time) && (!best || time > best.time)) best = { time, source: this._source(id), id };
    }
    return best;
  }

  private _num(state: HassEntity | undefined): number | null {
    const n = Number(state?.state);
    return state && Number.isFinite(n) ? n : null;
  }

  private async _load(): Promise<void> {
    const pet = this._pet;
    if (!this._hass || !pet || this._loading) return;
    this._loading = true;
    try {
      const [recordings, history] = await Promise.all([
        this._hass
          .callWS<RecordingsResult>({ type: `${DOMAIN}/recordings`, pet_id: pet.petId, limit: 50 })
          .catch(() => null),
        this._loadHistory(),
        this._resolveMedia(),
      ]);
      const mine = (recordings?.recordings || []).filter((r) => (r.pets || []).some((p) => p.id === pet.petId));
      this._clip = mine[0] || null;
      this._portrait = mine.find((r) => r.portrait)?.portrait || null;
      this._history = history;
    } finally {
      this._loading = false;
    }
    this._render();
  }

  // A picture chosen from Media: a signed URL, valid for a day; read again
  // with every reload of the card.
  private async _resolveMedia(): Promise<void> {
    const id = this._config?.media?.media_content_id;
    if (!id || !this._hass) {
      this._mediaUrl = null;
      return;
    }
    this._mediaFor = id; // also when it fails: no retry on every render
    try {
      const media = await this._hass.callWS<{ url: string }>({ type: "media_source/resolve_media", media_content_id: id, expires: 86400 });
      this._mediaUrl = media.url;
      this._mediaFor = id;
    } catch {
      this._mediaUrl = null;
    }
  }

  private async _loadHistory(): Promise<History> {
    const visits = this._byKey("pet_summary_visits_today")[0];
    const latest = this._latestSource;
    const weight = latest?.source ? this._byKey("pet_weight").find((i) => this._source(i) === latest.source) : this._byKey("pet_weight")[0];
    const now = new Date();
    const since = (days: number) => new Date(now.getTime() - days * 86400000).toISOString();
    const ask = (ids: string[], days: number, types: string[]): Promise<Record<string, StatPoint[]>> =>
      ids.length && this._hass
        ? this._hass
            .callWS<Record<string, StatPoint[]>>({ type: "recorder/statistics_during_period", start_time: since(days), statistic_ids: ids, period: "day", types })
            .catch(() => ({}))
        : Promise.resolve({});
    const [v, w] = await Promise.all([ask(visits ? [visits] : [], 7, ["change"]), ask(weight ? [weight] : [], 30, ["mean"])]);
    return {
      visits: ((visits && v[visits]) || []).map((p) => ({ start: p.start, value: Math.max(0, Math.round(p.change || 0)) })),
      weight: ((weight && w[weight]) || [])
        .filter((p): p is StatPoint & { mean: number } => typeof p.mean === "number")
        .map((p) => ({ start: p.start, value: p.mean })),
    };
  }

  // ── formatting ─────────────────────────────────────────────
  private _kg(kg: number): string {
    return `${kg.toLocaleString(this._lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kg`;
  }

  private _picture(): string | null {
    const c = this._config;
    if (!c) return null;
    if (c.image_entity) {
      const picture = this._hass?.states[c.image_entity]?.attributes?.entity_picture;
      if (picture) return picture;
    }
    if (c.media?.media_content_id) {
      if (this._mediaUrl) return this._mediaUrl;
      if (this._mediaFor !== c.media.media_content_id && this._hass) void this._resolveMedia().then(() => this._render());
    }
    if (c.image) return c.image;
    return this._portrait || null;
  }

  // ── rendering ──────────────────────────────────────────────
  private _render(): void {
    const root = this.shadowRoot;
    if (!root || !this._config || !this._hass) return;
    const t = this._t;
    const pet = this._pet;
    if (!pet) {
      root.innerHTML = `<style>${PET_STYLE}</style><ha-card><div class="empty">${esc(t.noPet)}</div></ha-card>`;
      return;
    }
    const today = (key: string) => this._num(this._st(key)) ?? 0;
    const latest = this._latestSource;
    const last = this._st("pet_summary_last_visit");
    const sub = last && Number.isFinite(Date.parse(last.state))
      ? `${t.lastVisit.replace("{t}", relativeTime(last.state, this._lang))}${latest?.source && this._byKey("pet_last_visit").length > 1 ? ` · ${t.via.replace("{d}", this._sourceName(latest.source))}` : ""}`
      : t.noVisit;
    const weight = this._num(this._st("pet_weight", latest?.source));
    const left = this._num(this._st("pet_last_visit_waste", latest?.source));
    const wh = this._history?.weight || [];
    const recent = wh.slice(-7).map((p) => p.value);
    const avg = recent.length >= 3 ? recent.reduce((a, b) => a + b, 0) / recent.length : null;
    const trend = weight !== null && avg !== null && Math.abs(weight - avg) >= 0.05
      ? (weight > avg ? ["mdi:arrow-top-right", t.trendUp] : ["mdi:arrow-bottom-right", t.trendDown]) : null;
    const picture = this._picture();

    const playing = root.querySelector("video");
    if (playing && this._playing) return; // keep a playing video

    root.innerHTML = `<style>${PET_STYLE}</style>
      <ha-card>
        <div class="head">
          <div class="photo">${picture ? `<img alt="" src="${esc(picture)}">` : `<ha-icon icon="mdi:cat"></ha-icon>`}</div>
          <div class="titles"><div class="name">${esc(this._config.name || pet.name)}</div><div class="sub">${esc(sub)}</div></div>
        </div>
        <div class="label">${esc(t.today)}</div>
        <div class="tiles">
          ${this._tile("mdi:cat", t.visits, today("pet_summary_visits_today"))}
          ${this._tile("mdi:water", t.urine, today("pet_summary_urinations_today"))}
          ${this._tile("mdi:emoticon-poop", t.stool, today("pet_summary_defecations_today"))}
        </div>
        <div class="facts">
          ${weight !== null ? `<div><span class="k">${esc(t.weight)}</span><span class="v">${esc(this._kg(weight))}${trend ? ` <ha-icon icon="${trend[0]}" title="${esc(trend[1])}"></ha-icon>` : ""}</span></div>` : ""}
          ${left !== null && left >= 1 ? `<div><span class="k">${esc(t.left)}</span><span class="v">${esc(`${Math.round(left)} g`)}</span></div>` : ""}
        </div>
        ${this._charts()}
        ${this._clipHtml()}
      </ha-card>`;
  }

  private _tile(icon: string, label: string, value: number): string {
    return `<div class="tile"><ha-icon icon="${icon}"></ha-icon><div class="tv">${esc(value)}</div><div class="tl">${esc(label)}</div></div>`;
  }

  private _charts(): string {
    const t = this._t;
    const h = this._history;
    if (!h) return "";
    // Visits per day: the last 7 days, missing days as 0.
    const days: Date[] = [];
    for (let i = 6; i >= 0; i--) {
      days.push(new Date(Date.now() - i * 86400000));
    }
    const byDay = new Map(h.visits.map((p) => [new Date(p.start).toDateString(), p.value]));
    const counts = days.map((d) => byDay.get(d.toDateString()) ?? 0);
    const today = this._num(this._st("pet_summary_visits_today"));
    if (today !== null) counts[6] = Math.max(counts[6] ?? 0, today);
    const max = Math.max(1, ...counts);
    const bars = counts.map((c, i) => {
      const x = 8 + i * 40, height = Math.round((c / max) * 54), y = 66 - height;
      const label = days[i]?.toLocaleDateString(this._lang, { weekday: "narrow" }) ?? "";
      return `<rect x="${x}" y="${y}" width="26" height="${Math.max(height, 2)}" rx="4" class="${i === 6 ? "bar now" : "bar"}"><title>${c}</title></rect>
        <text x="${x + 13}" y="${y - 4}" text-anchor="middle" class="num">${c || ""}</text>
        <text x="${x + 13}" y="82" text-anchor="middle" class="day">${esc(label)}</text>`;
    }).join("");
    let weight = `<div class="hint">${esc(t.noHistory)}</div>`;
    const w = h.weight;
    if (w.length >= 2) {
      const values = w.map((p) => p.value);
      const lo = Math.min(...values), hi = Math.max(...values), span = Math.max(hi - lo, 0.1);
      const pts = w.map((p, i) => `${8 + (i / (w.length - 1)) * 264},${70 - ((p.value - lo) / span) * 56}`).join(" ");
      weight = `<svg viewBox="0 0 280 86" class="chart"><polyline points="${pts}" class="line"/>
        <text x="276" y="12" text-anchor="end" class="num">${esc(this._kg(hi))}</text>
        <text x="276" y="84" text-anchor="end" class="num">${esc(this._kg(lo))}</text></svg>`;
    }
    return `<div class="charts">
      <div><div class="label">${esc(t.visits7)}</div><svg viewBox="0 0 288 86" class="chart">${bars}</svg></div>
      <div><div class="label">${esc(t.weight30)}</div>${weight}</div>
    </div>`;
  }

  private _clipHtml(): string {
    const clip = this._clip;
    if (!clip) return "";
    if (this._playing) {
      return `<video controls autoplay playsinline muted ${clip.thumbnail ? `poster="${esc(clip.thumbnail)}"` : ""} src="${esc(clip.video)}"></video>`;
    }
    return `<button class="clip" data-play="1" aria-label="${esc(this._t.play)}">
      ${clip.thumbnail ? `<img loading="lazy" alt="" src="${esc(clip.thumbnail)}">` : ""}
      <span class="playicon"><ha-icon icon="mdi:play"></ha-icon></span>
      <span class="when">${esc(relativeTime(clip.start, this._lang))}</span>
    </button>`;
  }

  private _onClick(ev: Event): void {
    if ((ev.target as Element | null)?.closest("[data-play]")) {
      this._playing = true;
      this.shadowRoot?.querySelector("[data-play]")?.remove();
      this._render();
    }
  }
}

const PET_STYLE = `
  ha-card { padding: 16px; display: flex; flex-direction: column; gap: 12px; }
  button { font: inherit; color: inherit; cursor: pointer; border: none; background: none; padding: 0; }
  .empty { color: var(--secondary-text-color); }
  .head { display: flex; align-items: center; gap: 14px; }
  .photo { width: 64px; height: 64px; border-radius: 50%; overflow: hidden; flex: none; display: flex; align-items: center; justify-content: center;
    background: var(--secondary-background-color); color: var(--secondary-text-color); --mdc-icon-size: 34px; }
  .photo img { width: 100%; height: 100%; object-fit: cover; }
  .titles { min-width: 0; }
  .name { font-size: 1.35em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; }
  .label { font-size: 0.75em; font-weight: 500; letter-spacing: 0.04em; text-transform: uppercase; color: var(--secondary-text-color); margin-bottom: -4px; }
  .tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .tile { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 10px 6px; border-radius: 12px;
    background: var(--secondary-background-color); --mdc-icon-size: 20px; color: var(--secondary-text-color); }
  .tv { font-size: 1.5em; font-weight: 500; color: var(--primary-text-color); }
  .tl { font-size: 0.8em; }
  .facts { display: flex; flex-wrap: wrap; gap: 6px 18px; }
  .facts div { display: flex; flex-direction: column; }
  .k { font-size: 0.75em; color: var(--secondary-text-color); }
  .v { font-weight: 500; display: flex; align-items: center; gap: 2px; --mdc-icon-size: 18px; }
  .charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
  .chart { width: 100%; height: auto; display: block; margin-top: 6px; }
  .bar { fill: var(--secondary-text-color); opacity: 0.35; }
  .bar.now { fill: var(--primary-color); opacity: 1; }
  .num { font-size: 10px; fill: var(--secondary-text-color); }
  .day { font-size: 10px; fill: var(--secondary-text-color); }
  .line { fill: none; stroke: var(--primary-color); stroke-width: 2.5; stroke-linejoin: round; stroke-linecap: round; }
  .hint { color: var(--secondary-text-color); font-size: 0.85em; padding: 20px 0; }
  .clip { position: relative; display: block; width: 100%; aspect-ratio: 16 / 9; border-radius: 10px; overflow: hidden; background: #2a2f36; }
  .clip img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
  .playicon { position: absolute; inset: 0; margin: auto; width: 52px; height: 52px; border-radius: 50%; display: flex; align-items: center;
    justify-content: center; background: rgba(0, 0, 0, 0.55); color: #fff; --mdc-icon-size: 30px; }
  .when { position: absolute; left: 8px; bottom: 6px; padding: 2px 8px; border-radius: 8px; font-size: 0.8em; color: #fff; background: rgba(0, 0, 0, 0.55); }
  video { width: 100%; aspect-ratio: 16 / 9; border-radius: 10px; background: #000; display: block; }
`;

class PetlibroMqttPetCardEditor extends FormEditor {
  protected schema(hass: HomeAssistant): FormField[] {
    return [
      { name: "device_id", selector: { select: { mode: "dropdown", options: petDevices(hass).map((p) => ({ value: p.id, label: p.name })) } } },
      { name: "name", selector: { text: {} } },
      { name: "media", selector: { media: { accept: ["image/*"], image_upload: true } } },
      { name: "image_entity", selector: { entity: { domain: ["image", "camera", "person"] } } },
      { name: "image", selector: { text: {} } },
    ];
  }

  protected label(name: string, lang: string): string | undefined {
    const t = texts(PET_TEXT, lang);
    return ({ device_id: t.cfgPet, name: t.cfgName, media: t.cfgMedia, image_entity: t.cfgImageEntity, image: t.cfgImage } as Record<string, string>)[name];
  }

  // A cleared picture from Media leaves an object without an ID.
  protected override isEmpty(name: string, value: unknown): boolean {
    if (name === "media") return !(value as PetCardConfig["media"])?.media_content_id;
    return !value;
  }
}

registerCard({
  tag: PET_TAG,
  card: PetlibroMqttPetCard,
  editor: PetlibroMqttPetCardEditor,
  name: "PETLIBRO pet (MQTT)",
  description: "One pet: picture, today's visits, weight, history and the last visit",
  version: PET_VERSION,
});
