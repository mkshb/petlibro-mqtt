// Helpers every card uses.
import type { HomeAssistant } from "./ha";

export const DOMAIN = "petlibro_mqtt";

const ENTITIES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

/** Text for HTML (also inside attributes). */
export const esc = (value: unknown): string => String(value ?? "").replace(/[&<>"']/g, (c) => ENTITIES[c] ?? c);

/** The user's language, e.g. "de" or "en-GB". */
export const language = (hass: HomeAssistant | undefined): string =>
  String(hass?.locale?.language || hass?.language || "en");

/** The card's texts in the user's language, English otherwise. */
export function texts<T>(table: { en: T; [lang: string]: T }, lang: string): T {
  return table[lang.slice(0, 2)] ?? table.en;
}

/** "in 3 hours", "yesterday", ... for an ISO time; "" if it is none. */
export function relativeTime(iso: string | null | undefined, lang: string): string {
  const diff = (Date.parse(String(iso)) - Date.now()) / 1000;
  if (!Number.isFinite(diff)) return "";
  const rtf = new Intl.RelativeTimeFormat(lang, { numeric: "auto" });
  const units: [Intl.RelativeTimeFormatUnit, number][] = [["day", 86400], ["hour", 3600], ["minute", 60]];
  for (const [unit, seconds] of units) {
    if (Math.abs(diff) >= seconds) return rtf.format(Math.round(diff / seconds), unit);
  }
  return rtf.format(0, "minute");
}

/** An event for Home Assistant's frontend (more-info, notification, config-changed). */
export function fire(element: HTMLElement, type: string, detail: unknown): void {
  element.dispatchEvent(new CustomEvent(type, { bubbles: true, composed: true, detail }));
}

/** The message of an error from a service call or WebSocket command. */
export const errorText = (err: unknown): string =>
  err instanceof Error ? err.message : String((err as { message?: unknown })?.message ?? err);

export interface CardInfo {
  tag: string;
  card: CustomElementConstructor;
  editor: CustomElementConstructor;
  name: string;
  description: string;
  version: string;
}

/** Define a card and its editor once, and list it in the card picker. */
export function registerCard(info: CardInfo): void {
  if (customElements.get(info.tag)) return;
  customElements.define(info.tag, info.card);
  customElements.define(`${info.tag}-editor`, info.editor);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: info.tag, name: info.name, description: info.description, preview: true });
  console.info(`%c ${info.tag.toUpperCase()} %c ${info.version} `, "background:#0277bd;color:#fff", "");
}
