import assert from "node:assert/strict";
import { test } from "node:test";
import { $, $$, FakeHass, iso, loadCard, mount, plain, texts } from "./helpers.mjs";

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
  add("number.dockstream_low_water", "1032.0", "low_water_threshold", { min: 0, max: 3000, step: 1, unit_of_measurement: "g" });
  add("number.dockstream_filter_interval", "10", "filter_interval", { min: 1, max: 60, step: 1, unit_of_measurement: "d" });
  add("button.dockstream_filter_reset", "unknown", "filter_reset");
  add("sensor.dockstream_cleaning_due", iso(NOW + 20.5 * 86400e3), "cleaning_due");
  add("number.dockstream_cleaning_interval", "7", "cleaning_interval", { min: 1, max: 60, step: 1, unit_of_measurement: "d" });
  add("button.dockstream_cleaning_reset", "unknown", "cleaning_reset");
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
  assert.deepEqual(texts(card, ".tile .tvalue"), ["1165", "100 %", "in 11 d", "in 21 d"]);
  assert.ok($(card, ".tiles.four"));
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

test("a cleaning due within a week warns", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain().set("sensor.dockstream_cleaning_due", iso(NOW - 1.5 * 86400e3));
  const card = await mount(window, "fountain", {}, hass);
  assert.equal(texts(card, ".tile .tvalue")[3], "Due");
  assert.equal($$(card, ".tile.warn").length, 1);
});

test("without a water amount the tile shows the scale", async () => {
  const window = loadCard("fountain");
  const hass = hassWithFountain();
  delete hass.entities["sensor.dockstream_water"];
  delete hass.states["sensor.dockstream_water"];
  const card = await mount(window, "fountain", {}, hass);
  assert.equal(texts(card, ".tile .tvalue")[0], "1793");
});

test("low water threshold, filter and cleaning", async () => {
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
    texts(card, ".row .rlabel").slice(-3),
    ["Filter change", "Cleaning", "Calibrate scale"],
  );
  assert.ok(reset.closest(".row").querySelector('[data-number="filterInterval"]'));
  assert.ok($(card, '[data-press="cleaningReset"]').closest(".row").querySelector('[data-number="cleaningInterval"]'));
  reset.click();
  const cleaning = $(card, '[data-number="cleaningInterval"]');
  cleaning.value = "14";
  cleaning.dispatchEvent(new window.Event("change", { bubbles: true }));
  $(card, '[data-press="cleaningReset"]').click();
  assert.deepEqual(plain(hass.calls), [
    ["number", "set_value", { entity_id: "number.dockstream_low_water", value: 1200 }],
    ["number", "set_value", { entity_id: "number.dockstream_filter_interval", value: 21 }],
    ["button", "press", { entity_id: "button.dockstream_filter_reset" }],
    ["number", "set_value", { entity_id: "number.dockstream_cleaning_interval", value: 14 }],
    ["button", "press", { entity_id: "button.dockstream_cleaning_reset" }],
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
  // Sends nothing to the fountain: usable while it is offline.
  assert.equal($(card, '[data-press="cleaningReset"]').disabled, false);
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
