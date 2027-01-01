import assert from "node:assert/strict";
import { test } from "node:test";
import { $, $$, FakeHass, iso, loadCard, localDay, mount, plain, settle, texts } from "./helpers.mjs";

const NOW = Date.now();

// A Dockstream 2 Cordless with the entities the card shows.
function hassWithFountain() {
  const hass = new FakeHass();
  hass.devices = { dev1: { id: "dev1", name: "Dockstream" } };
  const add = (id, state, key, attributes = {}) =>
    hass.add(id, state, { key, attributes: { friendly_name: `Dockstream ${key}`, ...attributes } });
  add("sensor.dockstream_water_weight", "1793", "water_weight", { unit_of_measurement: "g" });
  add("sensor.dockstream_battery", "100", "battery");
  add("sensor.dockstream_battery_state", "charged", "battery_state");
  add("sensor.dockstream_last_presence", iso(NOW - 10 * 60e3), "last_presence");
  add("sensor.dockstream_filter", iso(NOW + 10.5 * 86400e3), "filter_replacement");
  add("binary_sensor.dockstream_container", "off", "water_container_removed");
  add("binary_sensor.dockstream_power", "on", "plugged_in");
  add("sensor.dockstream_water", "1165", "water_amount", { unit_of_measurement: "g" });
  add("sensor.dockstream_water_level", "ok", "water_level");
  add("sensor.dockstream_used_today", "0", "water_used_today", { unit_of_measurement: "g" });
  add("number.dockstream_low_water", "1032.0", "low_water_threshold", { min: 0, max: 3000, step: 1, unit_of_measurement: "g" });
  add("number.dockstream_filter_interval", "10", "filter_interval", { min: 1, max: 60, step: 1, unit_of_measurement: "d" });
  add("button.dockstream_filter_reset", "unknown", "filter_reset");
  add("button.dockstream_calibrate", "unknown", "calibrate_scale", { friendly_name: "Dockstream Calibrate scale" });
  add("switch.dockstream_pump", "on", "pump");
  add("switch.dockstream_light", "off", "light");
  add("switch.dockstream_filter_reminder", "on", "filter_reminder");
  add("select.dockstream_pump_mode", "pet_sensing", "pump_mode", { options: ["continuous", "pet_sensing"] });
  add("select.dockstream_light_mode", "always", "light_mode", { options: ["always", "schedule"] });
  add("time.dockstream_light_start", "08:00:00", "light_start");
  add("time.dockstream_light_end", "21:00:00", "light_end");
  return hass;
}

test("status, tiles and the switches of a fountain on its dock", async () => {
  const window = loadCard("fountain");
  const card = await mount(window, "fountain", {}, hassWithFountain());
  assert.equal($(card, ".name").textContent, "Dockstream");
  assert.equal($(card, ".sub").textContent, "Last visit 10 minutes ago");
  assert.deepEqual(texts(card, ".tile .tvalue"), ["1165", "100 %", "in 11 d"]);
  assert.equal($$(card, ".tile.warn").length, 0);
  assert.equal($(card, ".chip.state").textContent.trim(), "Flowing");
  assert.equal($(card, ".chip.power"), null);
  assert.deepEqual(texts(card, ".action"), ["Pump on", "Light off"]);
  assert.equal($(card, '[data-toggle="pump"]').getAttribute("aria-pressed"), "true");
  // Light window only with scheduled light hours.
  assert.deepEqual(texts(card, ".group"), ["Pump", "Light", "Device"]);
  assert.equal($(card, '[data-time="lightStart"]'), null);
});

test("container lifted, on battery, battery low", async () => {
  const window = loadCard("fountain");
  let hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  hass = hass.set("binary_sensor.dockstream_container", "on");
  hass = hass.set("binary_sensor.dockstream_power", "off");
  hass = hass.set("sensor.dockstream_battery_state", "discharging");
  card.hass = hass.set("sensor.dockstream_battery", "15");
  assert.equal($(card, ".chip.state").textContent.trim(), "Water container removed");
  assert.equal($(card, ".chip.power").textContent.trim(), "On battery");
  assert.deepEqual(texts(card, ".tile .tvalue").slice(0, 2), ["Removed", "15 %"]);
  assert.equal($$(card, ".tile.warn").length, 2);
});

test("charging is shown, a charging battery is no warning", async () => {
  const window = loadCard("fountain");
  let hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  hass = hass.set("sensor.dockstream_battery_state", "charging");
  card.hass = hass.set("sensor.dockstream_battery", "15");
  assert.equal(texts(card, ".tile .tvalue")[1], "15 % · Charging");
  assert.equal($$(card, ".tile.warn").length, 0);
});

test("switches, selects and times call the services", async () => {
  const window = loadCard("fountain");
  let hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  $(card, '[data-toggle="pump"]').click();
  $(card, '[data-toggle="light"]').click();
  $(card, '[data-toggle="filterLight"]').click();
  const mode = $(card, '[data-select="pumpMode"]');
  mode.value = "continuous";
  mode.dispatchEvent(new window.Event("change", { bubbles: true }));
  card.hass = hass = hass.set("select.dockstream_light_mode", "schedule");
  const end = $(card, '[data-time="lightEnd"]');
  end.value = "22:30";
  end.dispatchEvent(new window.Event("change", { bubbles: true }));
  assert.deepEqual(plain(hass.calls), [
    ["switch", "turn_off", { entity_id: "switch.dockstream_pump" }],
    ["switch", "turn_on", { entity_id: "switch.dockstream_light" }],
    ["switch", "turn_off", { entity_id: "switch.dockstream_filter_reminder" }],
    ["select", "select_option", { entity_id: "select.dockstream_pump_mode", option: "continuous" }],
    ["time", "set_value", { entity_id: "time.dockstream_light_end", time: "22:30:00" }],
  ]);
});

test("water used today next to the last visit", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  assert.equal($(card, ".sub").textContent, "Last visit 10 minutes ago");
  card.hass = hass.set("sensor.dockstream_used_today", "85");
  assert.equal($(card, ".sub").textContent, "Last visit 10 minutes ago · 85 used today");
});

test("water low and too low, as the fountain's light", async () => {
  const window = loadCard("fountain");
  let hass = hassWithFountain().set("sensor.dockstream_water", "900").set("sensor.dockstream_water_level", "low");
  const card = await mount(window, "fountain", {}, hass);
  assert.equal(texts(card, ".tile .tvalue")[0], "900 · low");
  assert.equal($$(card, ".tile.warn").length, 1);
  assert.equal($(card, ".chip.state").textContent.trim(), "Flowing");

  card.hass = hass = hass.set("sensor.dockstream_water", "800").set("sensor.dockstream_water_level", "too_low");
  assert.equal(texts(card, ".tile .tvalue")[0], "800 · too low");
  assert.equal($(card, ".chip.state").textContent.trim(), "Too little water, pump off");
  assert.ok($(card, ".chip.state .dot.err"));
  $(card, ".chip.state").click();

  // Lifted: "Removed", not "too low".
  card.hass = hass.set("binary_sensor.dockstream_container", "on");
  assert.equal(texts(card, ".tile .tvalue")[0], "Removed");
});

test("calibrating only with the container lifted", async () => {
  const window = loadCard("fountain");
  let hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  const button = () => $(card, '[data-press="calibrate"]');
  assert.equal(button().textContent, "Calibrate");
  assert.equal(button().disabled, true);
  assert.equal(button().getAttribute("title"), "Lift the water container off the scale first");
  card.hass = hass = hass.set("binary_sensor.dockstream_container", "on");
  assert.equal(button().disabled, false);
  button().click();
  assert.deepEqual(plain(hass.calls), [["button", "press", { entity_id: "button.dockstream_calibrate" }]]);
});

test("without a water amount the tile shows the scale", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  delete hass.entities["sensor.dockstream_water"];
  delete hass.states["sensor.dockstream_water"];
  const card = await mount(window, "fountain", {}, hass);
  assert.equal(texts(card, ".tile .tvalue")[0], "1793");
});

test("low water threshold and filter", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  const card = await mount(window, "fountain", {}, hass);
  const threshold = $(card, '[data-number="lowWater"]');
  assert.equal(threshold.value, "1032");
  threshold.value = "1200";
  threshold.dispatchEvent(new window.Event("change", { bubbles: true }));
  const interval = $(card, '[data-number="filterInterval"]');
  assert.equal(interval.value, "10");
  interval.value = "21";
  interval.dispatchEvent(new window.Event("change", { bubbles: true }));
  const reset = $(card, '[data-press="filterReset"]');
  assert.equal(reset.disabled, false);
  // Interval and reset in one row each.
  assert.deepEqual(
    texts(card, ".row .rlabel").slice(-2),
    ["Filter change", "Calibrate scale"],
  );
  assert.ok(reset.closest(".row").querySelector('[data-number="filterInterval"]'));
  reset.click();
  assert.deepEqual(plain(hass.calls), [
    ["number", "set_value", { entity_id: "number.dockstream_low_water", value: 1200 }],
    ["number", "set_value", { entity_id: "number.dockstream_filter_interval", value: 21 }],
    ["button", "press", { entity_id: "button.dockstream_filter_reset" }],
  ]);
});

test("offline: switches disabled, nothing claimed", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  const offline = hass
    .set("sensor.dockstream_water_weight", "unavailable")
    .set("sensor.dockstream_water", "unavailable")
    .set("sensor.dockstream_water_level", "unavailable")
    .set("button.dockstream_filter_reset", "unavailable");
  const card = await mount(window, "fountain", {}, offline);
  assert.equal($(card, ".sub").textContent, "Offline");
  assert.equal($(card, ".chip.state").textContent.trim(), "Offline");
  assert.ok($$(card, ".action").every((b) => b.disabled));
  assert.equal($(card, '[data-press="filterReset"]').disabled, true);
  // Kept in Home Assistant: still changeable.
  assert.equal($(card, '[data-number="filterInterval"]').disabled, false);
  assert.equal(texts(card, ".tile .tvalue")[0], "Unknown");
});

test("German texts, own picture and no fountain", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  hass.locale = { language: "de" };
  const card = await mount(window, "fountain", { image: "/local/brunnen.jpg", name: "Brunnen" }, hass);
  assert.equal($(card, ".name").textContent, "Brunnen");
  assert.equal($(card, ".chip.state").textContent.trim(), "Wasser fließt");
  assert.equal($(card, ".pic img").getAttribute("src"), "/local/brunnen.jpg");
  assert.deepEqual(texts(card, ".action"), ["Pumpe an", "Licht aus"]);

  const empty = await mount(window, "fountain", {}, new FakeHass());
  assert.equal($(empty, ".empty").textContent, "No PETLIBRO fountain found.");
});

test("stub config picks the fountain, not another device", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  hass.add("button.luma_level", "unknown", { key: "level", device: "luma" });
  const Card = window.customElements.get("petlibro-mqtt-fountain-card");
  assert.deepEqual(plain(Card.getStubConfig(hass)), { device_id: "dev1" });
});

const DAY = 86400e3;
const midnight = (back) => Date.parse(`${localDay(NOW - back * DAY)}T00:00:00Z`);

// The sensors that tell drinking apart, and the recorder's statistics: the
// day before yesterday only the total, yesterday divided, today an hour old.
function hassWithStatistics() {
  const hass = hassWithFountain();
  const add = (id, state, key, unit) => hass.add(id, state, { key, attributes: unit ? { unit_of_measurement: unit } : {} });
  add("sensor.dockstream_used_today", "90", "water_used_today", "g");
  add("sensor.dockstream_drunk_today", "70", "water_drunk_today", "g");
  add("sensor.dockstream_evaporated_today", "18", "water_evaporated_today", "g");
  add("sensor.dockstream_drinks_today", "6", "drinks_today");
  add("sensor.dockstream_last_drink", iso(NOW - 3 * 3600e3), "last_drink");
  add("sensor.dockstream_days_left", "4.6", "water_days_left", "d");
  hass.wsHandler = ({ period, statistic_ids: ids }) => {
    const used = [{ start: midnight(2), change: 150 }, { start: midnight(1), change: 160 }, { start: midnight(0), change: 40 }];
    const drunk = [{ start: midnight(1), change: 120 }, { start: midnight(0), change: 30 }];
    const evaporated = [{ start: midnight(1), change: 20 }, { start: midnight(0), change: 5 }];
    const hours = [{ start: midnight(1) + 7 * 3600e3, change: 80 }, { start: midnight(1) + 19 * 3600e3, change: 40 }];
    return period === "hour" ? { [ids[0]]: hours } : { [ids[0]]: used, [ids[1]]: drunk, [ids[2]]: evaporated };
  };
  return hass;
}

test("water use per day and by time of day", async () => {
  const window = loadCard("fountain");
  let hass = hassWithStatistics();
  const card = await mount(window, "fountain", {}, hass);
  assert.equal($(card, ".sub").textContent, "Last visit 10 minutes ago · 70 drunk today (6 drinks)");
  assert.deepEqual(texts(card, ".facts span"), ["Last drink 3 hours ago", "Pump runs for about 4.6 more days"]);
  const bars = $$(card, ".plot.days .bar");
  assert.equal(bars.length, 7);
  // Today from the sensors, not from the statistics.
  const label = (back) => bars[6 - back].getAttribute("aria-label").replace(/^.*?: /, "");
  assert.deepEqual([label(0), label(1), label(2), label(3)], [
    "Drunk 70 g, Evaporated 18 g",
    "Drunk 120 g, Evaporated 20 g, Other use 20 g",
    "Other use 150 g",
    "Other use 0 g",
  ]);
  assert.equal($(card, ".max").textContent, "160 g");
  assert.deepEqual([...bars[5].querySelectorAll("i")].map((i) => [i.className, i.style.height]), [["undivided", "12.5%"], ["rest", "12.5%"], ["drunk", "75%"]]);
  assert.deepEqual(texts(card, ".key"), ["Drunk", "Evaporated", "Other use"]);
  const hours = $$(card, ".plot.hours .bar");
  assert.equal(hours.length, 24);
  assert.equal(hours[7].getAttribute("aria-label"), "7:00 to 8:00: 80 g");
  // A bar's values stay below the chart, also when the card draws again.
  bars[5].click();
  assert.match($(card, '[data-readout="day"]').textContent, /: Drunk 120 g, Evaporated 20 g, Other use 20 g$/);
  card.hass = hass = hass.set("sensor.dockstream_battery", "50");
  assert.match($(card, '[data-readout="day"]').textContent, /: Drunk 120 g, Evaporated 20 g, Other use 20 g$/);
  $$(card, ".plot.hours .bar")[19].dispatchEvent(new window.Event("pointerover", { bubbles: true }));
  assert.equal($(card, '[data-readout="day"]').textContent, "");
  assert.equal($(card, '[data-readout="hour"]').textContent, "19:00 to 20:00: 40 g");
  // Nothing new to ask for: not asked again.
  assert.equal(hass.ws.length, 2);
  $(card, '[data-range="30"]').click();
  await settle();
  assert.equal(hass.ws.length, 4);
  assert.equal($$(card, ".plot.days .bar").length, 30);
});

test("no statistics: the card does without", async () => {
  const window = loadCard("fountain");
  const hass = hassWithStatistics();
  hass.wsHandler = () => Promise.reject(new Error("unknown command"));
  const card = await mount(window, "fountain", {}, hass);
  assert.equal($(card, ".stats"), null);
  assert.equal($$(card, ".tile").length, 3);
  // An integration without the new sensors asks for nothing.
  const old = hassWithFountain();
  await mount(window, "fountain", {}, old);
  assert.equal(old.ws.length, 0);
});
