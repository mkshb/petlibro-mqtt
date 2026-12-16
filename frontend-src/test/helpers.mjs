// Loads a built card into jsdom with a fake `hass`. The tests run against the
// shipped files in custom_components/petlibro_mqtt/frontend/.
import { readFileSync } from "node:fs";
import { afterEach } from "node:test";
import { JSDOM } from "jsdom";

// Days and times as the card shows them, the same on every machine.
process.env.TZ = "UTC";

const FRONTEND = new URL("../../custom_components/petlibro_mqtt/frontend/", import.meta.url);

// The cards start timers: close every window after its test.
const windows = [];
afterEach(() => {
  while (windows.length) windows.pop().close();
});

/** A window with the card's file loaded. */
export function loadCard(name) {
  const dom = new JSDOM("<!DOCTYPE html><body></body>", { runScripts: "outside-only", pretendToBeVisual: true });
  const window = dom.window;
  windows.push(window);
  window.console.info = () => {};
  window.Element.prototype.scrollIntoView = function () {};
  window.eval(readFileSync(new URL(`petlibro-mqtt-${name}-card.js`, FRONTEND), "utf8"));
  return window;
}

/** States and registry entries of the integration, added one by one. */
export class FakeHass {
  constructor() {
    this.states = {};
    this.entities = {};
    this.devices = {};
    this.locale = { language: "en" };
    this.language = "en";
    this.user = { is_admin: true };
    this.config = { time_zone: "UTC" };
    this.calls = [];
    this.ws = [];
    this.wsHandler = () => ({});
  }

  add(entityId, state, { key, device = "dev1", attributes = {} } = {}) {
    this.states[entityId] = { entity_id: entityId, state, attributes };
    if (key) this.entities[entityId] = { entity_id: entityId, platform: "petlibro_mqtt", device_id: device, translation_key: key };
    return this;
  }

  set(entityId, state) {
    this.states[entityId] = { ...this.states[entityId], state };
    // A new object, as Home Assistant hands the card a new hass on each change.
    return this.copy();
  }

  copy() {
    const next = Object.assign(Object.create(FakeHass.prototype), this);
    next.states = { ...this.states };
    return next;
  }

  formatEntityState(stateObj, state) {
    return state ?? stateObj.state;
  }

  localize() {
    return "";
  }

  async callService(domain, service, data) {
    this.calls.push([domain, service, data]);
  }

  async callWS(message) {
    this.ws.push(message);
    return this.wsHandler(message);
  }
}

/** Let promises and timers of the card run. */
export const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

/** Create the card, give it its config and hass, wait for its first load. */
export async function mount(window, name, config, hass) {
  const card = window.document.createElement(`petlibro-mqtt-${name}-card`);
  window.document.body.appendChild(card);
  card.setConfig(config);
  card.hass = hass;
  await settle();
  return card;
}

export const $ = (card, selector) => card.shadowRoot.querySelector(selector);
export const $$ = (card, selector) => [...card.shadowRoot.querySelectorAll(selector)];
export const texts = (card, selector) => $$(card, selector).map((el) => el.textContent.trim());

export const iso = (ms) => new Date(ms).toISOString();
export const localDay = (ms) => new Date(ms).toLocaleDateString("sv-SE", { timeZone: "UTC" });

/** Objects from the card's window as plain data, for deepEqual. */
export const plain = (value) => JSON.parse(JSON.stringify(value));
