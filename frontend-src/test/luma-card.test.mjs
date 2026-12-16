import assert from "node:assert/strict";
import { test } from "node:test";
import { $, $$, FakeHass, iso, loadCard, mount, plain, settle, texts } from "./helpers.mjs";

const NOW = Date.now();

// A Luma with the entities the card shows.
function hassWithLuma() {
  const hass = new FakeHass();
  hass.devices = { dev1: { id: "dev1", name: "Luma" } };
  const add = (id, state, key, attributes = {}) => hass.add(id, state, { key, attributes: { friendly_name: `Luma ${key}`, ...attributes } });
  add("sensor.luma_activity", "idle", "activity");
  add("sensor.luma_last_clean", iso(NOW - 2 * 3600e3), "last_clean");
  add("sensor.luma_filter", iso(NOW + 3.5 * 86400e3), "filter_replacement");
  for (const key of ["cat_inside", "recording", "waste_bin_full", "waste_bin_missing", "low_litter", "auto_clean_paused", "door_motor_stuck"]) {
    add(`binary_sensor.luma_${key}`, "off", key);
  }
  for (const key of ["clean", "level", "empty", "cancel"]) add(`button.luma_${key}`, "unknown", key);
  add("camera.luma_camera", "idle", "camera", { entity_picture: "/api/camera_proxy/camera.luma_camera?token=t" });
  for (const key of ["auto_clean", "odor_control_auto", "camera", "sleep_mode", "sound"]) add(`switch.luma_${key}`, "on", key);
  add("select.luma_odor_control_mode", "smart", "odor_control_mode", { options: ["smart", "schedule"] });
  add("time.luma_odor_control_schedule_start", "22:00:00", "odor_control_schedule_start");
  add("number.luma_clean_delay", "3", "clean_delay", { min: 1, max: 30, step: 1 });
  add("number.luma_volume", "40", "volume", { min: 0, max: 100, step: 10 });
  return hass;
}

test("status, tiles and the actions of an idle Luma", async () => {
  const window = loadCard("luma");
  const card = await mount(window, "luma", {}, hassWithLuma());
  assert.equal($(card, ".name").textContent, "Luma");
  assert.equal($(card, ".sub").textContent, "Last cleaned 2 hours ago");
  assert.deepEqual(texts(card, ".tile .tvalue"), ["OK", "OK", "in 4 d"]);
  // The filter is due within a week.
  assert.ok($$(card, ".tile")[2].classList.contains("warn"));
  assert.deepEqual(texts(card, ".action"), ["Clean", "Level", "Empty all"]);
  assert.equal($(card, ".chip.state").textContent.trim(), "idle");
  assert.match($(card, ".media img").getAttribute("src"), /^\/api\/camera_proxy\/camera\.luma_camera\?token=t&t=\d+$/);
});

test("while it cleans only Cancel, and problems show on the picture", async () => {
  const window = loadCard("luma");
  let hass = hassWithLuma();
  const card = await mount(window, "luma", {}, hass);
  hass = hass.set("sensor.luma_activity", "cleaning");
  card.hass = hass;
  card.hass = hass.set("binary_sensor.luma_door_motor_stuck", "on");
  assert.deepEqual(texts(card, ".action"), ["Cancel"]);
  // The name without the device name in front.
  assert.deepEqual(texts(card, ".notes .alert"), ["door_motor_stuck"]);
});

test("buttons and switches call the services", async () => {
  const window = loadCard("luma");
  const hass = hassWithLuma();
  const card = await mount(window, "luma", {}, hass);
  $(card, '[data-press="clean"]').click();
  window.confirm = () => false;
  $(card, '[data-press="empty"]').click();
  $(card, '[data-toggle="autoClean"]').click();
  await settle();
  assert.deepEqual(plain(hass.calls), [
    ["button", "press", { entity_id: "button.luma_clean" }],
    ["switch", "turn_off", { entity_id: "switch.luma_auto_clean" }],
  ]);
});

test("tabs and rows follow their conditions", async () => {
  const window = loadCard("luma");
  let hass = hassWithLuma();
  const card = await mount(window, "luma", {}, hass);
  assert.deepEqual(texts(card, ".tabs button"), ["Cleaning", "Odor", "Camera", "Device"]);
  assert.deepEqual(texts(card, ".rlabel"), ["Enabled", "Delay"]);
  // The delay has 30 steps: a slider.
  assert.ok($(card, 'input[type="range"][data-number="cleanDelay"]'));
  $(card, '[data-tab="odor"]').click();
  assert.deepEqual(texts(card, ".rlabel"), ["Enabled", "Mode"]);
  // Start time only in the schedule mode.
  card.hass = hass.set("select.luma_odor_control_mode", "schedule");
  assert.deepEqual(texts(card, ".rlabel"), ["Enabled", "Mode", "Start"]);
  assert.equal($(card, 'input[type="time"]').value, "22:00");
  // The moon opens the sleep settings; volume has 10 steps: a dropdown.
  $(card, '[data-goto="gSleep"]').click();
  assert.equal($(card, ".tabs button.sel").textContent, "Device");
  assert.equal($$(card, 'select[data-number="volume"] option').length, 11);
});

test("German texts", async () => {
  const window = loadCard("luma");
  const hass = hassWithLuma();
  hass.locale = { language: "de" };
  const card = await mount(window, "luma", {}, hass);
  assert.deepEqual(texts(card, ".action"), ["Reinigen", "Nivellieren", "Alles leeren"]);
  assert.deepEqual(texts(card, ".tabs button"), ["Reinigung", "Geruch", "Kamera", "Gerät"]);
});

test("without a Luma it says so", async () => {
  const window = loadCard("luma");
  const card = await mount(window, "luma", {}, new FakeHass());
  assert.equal($(card, ".empty").textContent, "No PETLIBRO Luma found.");
});

test("unknown litter and waste bin are not shown as OK", async () => {
  const window = loadCard("luma");
  let hass = hassWithLuma();
  const card = await mount(window, "luma", {}, hass);
  hass = hass.set("binary_sensor.luma_low_litter", "unknown");
  card.hass = hass;
  card.hass = hass.set("binary_sensor.luma_waste_bin_missing", "unavailable");
  assert.deepEqual(texts(card, ".tile .tvalue").slice(0, 2), ["Unknown", "Unknown"]);
  assert.ok($$(card, ".tile")[0].classList.contains("unknown"));
  assert.ok(!$$(card, ".tile")[0].classList.contains("warn"));
});

test("starts are disabled with a reason while a cat is inside or the bin is out", async () => {
  const window = loadCard("luma");
  let hass = hassWithLuma();
  const card = await mount(window, "luma", {}, hass);
  hass = hass.set("binary_sensor.luma_cat_inside", "on");
  card.hass = hass;
  assert.deepEqual($$(card, ".action").map((b) => b.disabled), [true, true, true]);
  assert.equal($(card, ".blocked").textContent, "Not while a cat is inside.");
  hass = hass.set("binary_sensor.luma_cat_inside", "off");
  card.hass = hass;
  card.hass = hass.set("binary_sensor.luma_waste_bin_missing", "on");
  // Without the bin the device refuses every start, leveling too.
  assert.deepEqual($$(card, ".action").map((b) => b.disabled), [true, true, true]);
  assert.equal($(card, ".blocked").textContent, "Nothing starts without the waste bin in place.");
});

test("one press at a time until the device answered", async () => {
  const window = loadCard("luma");
  const hass = hassWithLuma();
  let answer;
  hass.callService = (domain, service, data) => {
    hass.calls.push([domain, service, data]);
    return new Promise((resolve) => {
      answer = resolve;
    });
  };
  const card = await mount(window, "luma", {}, hass);
  $(card, '[data-press="clean"]').click();
  $(card, '[data-press="level"]').click();
  assert.equal(hass.calls.length, 1);
  assert.deepEqual($$(card, ".action").map((b) => b.disabled), [true, true, true]);
  answer();
  await settle();
  assert.deepEqual($$(card, ".action").map((b) => b.disabled), [false, false, false]);
});

test("a failed press leaves the message to Home Assistant", async () => {
  const window = loadCard("luma");
  const hass = hassWithLuma();
  hass.callService = (domain, service, data) => {
    hass.calls.push([domain, service, data]);
    return Promise.reject(new Error("The device refused LEVELING (code 2056)."));
  };
  const card = await mount(window, "luma", {}, hass);
  const shown = [];
  card.addEventListener("hass-notification", (ev) => shown.push(ev.detail));
  $(card, '[data-press="level"]').click();
  await settle();
  assert.equal(hass.calls.length, 1);
  assert.deepEqual(shown, []);
  assert.deepEqual($$(card, ".action").map((b) => b.disabled), [false, false, false]);
});
