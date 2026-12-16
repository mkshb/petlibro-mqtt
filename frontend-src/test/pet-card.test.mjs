import assert from "node:assert/strict";
import { test } from "node:test";
import { $, $$, FakeHass, iso, loadCard, mount, plain, settle, texts } from "./helpers.mjs";

const NOW = Date.now();
const PET = "petdev";

// Mia, known to one Luma, four visits today, history over four days.
function hassWithPet() {
  const hass = new FakeHass();
  hass.devices = {
    dev1: { id: "dev1", name: "Luma" },
    [PET]: { id: PET, name: "Mia", identifiers: [["petlibro_mqtt", "pet_7"]] },
    other: { id: "other", name: "Leo", identifiers: [["petlibro_mqtt", "pet_8"]] },
  };
  const at = (key, id, state, name) => hass.add(id, state, { key, device: PET, attributes: { friendly_name: name } });
  at("pet_summary_last_visit", "sensor.mia_last_visit", iso(NOW - 10 * 60e3), "Mia Last visit");
  at("pet_summary_visits_today", "sensor.mia_visits_today", "4", "Mia Visits today");
  at("pet_summary_urinations_today", "sensor.mia_urinations_today", "2", "Mia Urinations today");
  at("pet_summary_defecations_today", "sensor.mia_defecations_today", "1", "Mia Defecations today");
  at("pet_last_visit", "sensor.mia_last_visit_luma", iso(NOW - 10 * 60e3), "Mia Last visit (Luma)");
  at("pet_weight", "sensor.mia_weight_luma", "4.31", "Mia Weight (Luma)");
  at("pet_last_visit_waste", "sensor.mia_left_luma", "23.4", "Mia Left at last visit (Luma)");
  hass.wsHandler = (msg) => {
    if (msg.type === "petlibro_mqtt/recordings") {
      return {
        recordings: [{ id: "e/d/1", day: "d", start: iso(NOW - 10 * 60e3), pets: [{ id: 7, name: "Mia" }], video: "/v.mp4", thumbnail: "/t.jpg", portrait: "/p.jpg" }],
        devices: [], day: null, days: [],
      };
    }
    if (msg.type === "recorder/statistics_during_period") {
      const [id] = msg.statistic_ids;
      return { [id]: [3, 2, 1].map((d) => ({ start: NOW - d * 86400e3, change: d, mean: 4.1 })) };
    }
    return {};
  };
  return hass;
}

test("today's tiles, weight with trend, grams left", async () => {
  const window = loadCard("pet");
  const hass = hassWithPet();
  const card = await mount(window, "pet", { device_id: PET }, hass);
  assert.equal($(card, ".name").textContent, "Mia");
  assert.equal($(card, ".sub").textContent, "Last visit 10 minutes ago");
  assert.deepEqual(texts(card, ".tile .tv"), ["4", "2", "1"]);
  assert.deepEqual(texts(card, ".facts .v"), ["4.31 kg", "23 g"]);
  // 4.31 kg against a 7-day mean of 4.1 kg: heavier.
  assert.equal($(card, ".facts ha-icon").getAttribute("icon"), "mdi:arrow-top-right");
});

test("asks only for its pet's recordings and plays the last one", async () => {
  const window = loadCard("pet");
  const hass = hassWithPet();
  const card = await mount(window, "pet", { device_id: PET }, hass);
  const asked = hass.ws.find((m) => m.type === "petlibro_mqtt/recordings");
  assert.deepEqual(plain(asked), { type: "petlibro_mqtt/recordings", pet_id: 7, limit: 50 });
  // No picture configured: the cat cut out of its last visit.
  assert.equal($(card, ".photo img").getAttribute("src"), "/p.jpg");
  $(card, "[data-play]").click();
  await settle();
  assert.equal($(card, "video").getAttribute("src"), "/v.mp4");
});

test("visits of the last 7 days from the statistics", async () => {
  const window = loadCard("pet");
  const hass = hassWithPet();
  const card = await mount(window, "pet", { device_id: PET }, hass);
  // 3, 2, 1 visits on the days before, today 4 from the sensor.
  assert.deepEqual($$(card, ".chart rect title").map((t) => t.textContent), ["0", "0", "0", "3", "2", "1", "4"]);
});

test("without a pet it says where pets come from", async () => {
  const window = loadCard("pet");
  const hass = new FakeHass();
  const card = await mount(window, "pet", {}, hass);
  assert.match($(card, ".empty").textContent, /No pet found/);
});

test("the editor offers the pets and drops a cleared picture", async () => {
  const window = loadCard("pet");
  const hass = hassWithPet();
  const editor = window.document.createElement("petlibro-mqtt-pet-card-editor");
  editor.setConfig({ device_id: PET });
  editor.hass = hass;
  const form = editor.querySelector("ha-form");
  assert.deepEqual(plain(form.schema[0].selector.select.options), [{ value: "other", label: "Leo" }, { value: PET, label: "Mia" }]);
  assert.equal(form.computeLabel({ name: "media" }), "Picture from Media (optional)");
  let config;
  editor.addEventListener("config-changed", (ev) => (config = ev.detail.config));
  form.dispatchEvent(new window.CustomEvent("value-changed", { detail: { value: { device_id: PET, media: { media_content_id: "" }, name: "" } } }));
  assert.deepEqual(plain(config), { device_id: PET });
});

test("two litter boxes with the same name: matched by device, shown by the user's name", async () => {
  const window = loadCard("pet");
  const hass = hassWithPet();
  hass.devices.box2 = { id: "box2", name: "Luma", name_by_user: "Upstairs" };
  hass.devices.dev1 = { id: "dev1", name: "Luma" };
  const per = (key, id, state, device) =>
    hass.add(id, state, { key, device: PET, attributes: { friendly_name: `Mia ${key} (Luma)`, source_device_id: device } });
  per("pet_last_visit", "sensor.mia_last_visit_luma", iso(NOW - 3600e3), "dev1");
  per("pet_weight", "sensor.mia_weight_luma", "4.31", "dev1");
  per("pet_last_visit", "sensor.mia_last_visit_luma_2", iso(NOW - 10 * 60e3), "box2");
  per("pet_weight", "sensor.mia_weight_luma_2", "4.12", "box2");
  const card = await mount(window, "pet", { device_id: PET }, hass);
  // The latest visit was upstairs: its weight, and its (user given) name.
  assert.equal(texts(card, ".facts .v")[0], "4.12 kg");
  assert.match($(card, ".sub").textContent, /on Upstairs$/);
});
