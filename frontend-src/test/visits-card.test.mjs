import assert from "node:assert/strict";
import { test } from "node:test";
import { $, $$, FakeHass, iso, loadCard, localDay, mount, settle, texts } from "./helpers.mjs";

const NOW = Date.now();
const TODAY = localDay(NOW);
const YESTERDAY = localDay(NOW - 86400e3);
const OLD = "2026-11-20";

function visit(day, i, extra = {}) {
  return {
    id: `entry/${day}/${String(i).padStart(6, "0")}`, device_id: "dev1", device: "Luma", day,
    start: `${day}T08:${String(i).padStart(2, "0")}:00+00:00`, duration: 30, trigger: "visit", lead_in: 0,
    detections: ["cat"], pets: [], camera_pets: [], weight: null, waste: null,
    video: "/v.mp4", thumbnail: "/t.jpg", before: null, after: null, portrait: null, ...extra,
  };
}

// The integration with recordings on three days: 15 today (or `today`), 1 yesterday, 1 older.
function hassWithVisits(today = 15) {
  const byDay = {
    [TODAY]: Array.from({ length: today }, (_, i) => visit(TODAY, today - 1 - i, i % 2 ? { pets: [{ id: 7, name: "Mia" }] } : {})),
    [YESTERDAY]: [visit(YESTERDAY, 1, { camera_pets: [{ id: 8, name: "Leo" }] })],
    [OLD]: [visit(OLD, 1, { pets: [{ id: 8, name: "Leo" }] })],
  };
  const hass = new FakeHass();
  hass.add("binary_sensor.luma_recording", "off", { key: "recording" });
  hass.wsHandler = (msg) => {
    const days = Object.keys(byDay).sort().reverse().map((day) => ({ day, count: byDay[day].length }));
    const day = msg.day === "latest" ? days[0]?.day ?? null : msg.day;
    return {
      recordings: byDay[day] || [], day, days,
      devices: [{ device_id: "dev1", device: "Luma", enabled: true, recording: false, keep_days: 30, usage: 3e8, count: 17 }],
    };
  };
  return { hass, byDay };
}

test("shows the newest day, 12 visits at a time", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  const card = await mount(window, "visits", {}, hass);
  assert.equal(hass.ws[0].day, "latest");
  assert.equal($(card, ".sub").textContent, "17 videos · 300 MB · kept 30 days");
  assert.deepEqual(texts(card, "select[data-day] option"), ["Today · 15", "Yesterday · 1", "Fri, Nov 20 · 1"]);
  assert.equal($(card, "select[data-day]").value, TODAY);
  assert.equal($$(card, ".tile").length, 12);
  // Newest day: only back in time.
  assert.equal($(card, '.nav[title="Next day"]').disabled, true);
  assert.equal($(card, '.nav[title="Previous day"]').disabled, false);
  $(card, ".more").click();
  assert.equal($$(card, ".tile").length, 15);
  assert.equal($(card, ".more"), null);
});

test("pages through the days and back to the newest", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  const card = await mount(window, "visits", {}, hass);
  $(card, '.nav[title="Previous day"]').click();
  await settle();
  assert.equal(hass.ws.at(-1).day, YESTERDAY);
  assert.equal($(card, "select[data-day]").value, YESTERDAY);
  assert.equal($$(card, ".tile").length, 1);
  const select = $(card, "select[data-day]");
  select.value = OLD;
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await settle();
  assert.equal(hass.ws.at(-1).day, OLD);
  assert.equal($(card, '.nav[title="Previous day"]').disabled, true);
  $(card, '.nav[title="Next day"]').click();
  await settle();
  $(card, '.nav[title="Next day"]').click();
  await settle();
  // Back on the newest day the card follows new days again.
  assert.equal(hass.ws.at(-1).day, "latest");
});

test("a chosen day that is gone falls back to the newest", async () => {
  const window = loadCard("visits");
  const { hass, byDay } = hassWithVisits();
  const card = await mount(window, "visits", {}, hass);
  $(card, '.nav[title="Previous day"]').click();
  await settle();
  delete byDay[YESTERDAY];
  // A recording ends: the card reads the list again.
  card.hass = hass.set("binary_sensor.luma_recording", "on");
  await settle();
  assert.deepEqual(hass.ws.slice(-2).map((m) => m.day), [YESTERDAY, "latest"]);
  assert.equal($(card, "select[data-day]").value, TODAY);
});

test("the device's verdict names the cat, the camera's match is a guess", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  const card = await mount(window, "visits", {}, hass);
  assert.ok(texts(card, ".tile .pet").includes("Mia"));
  assert.deepEqual(texts(card, ".chip"), ["All", "Detected", "Mia"]);
  $(card, '[data-kind="pet:Mia"]').click();
  assert.equal($$(card, ".tile").length, 7);
  $(card, '.nav[title="Previous day"]').click();
  await settle();
  const guess = $(card, ".tile .pet.guess");
  assert.equal(guess.textContent, "Leo?");
  assert.match(guess.title, /not counted for Leo/);
  // A guess is no filter.
  assert.deepEqual(texts(card, ".chip"), ["All", "Detected"]);
});

test("setConfig again does not add a second set of listeners", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits(30);
  const card = await mount(window, "visits", {}, hass);
  card.setConfig({ title: "Litter box" });
  await settle();
  $(card, ".more").click();
  // Once 12 more, not twice.
  assert.equal($$(card, ".tile").length, 24);
  assert.equal($(card, ".name").textContent, "Litter box");
});

test("the player shows the visit and steps within the day", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  const card = await mount(window, "visits", {}, hass);
  $$(card, ".tile")[1].click();
  assert.equal($(card, "video").getAttribute("src"), "/v.mp4");
  assert.ok(texts(card, ".player .tag").includes("Mia"));
  $(card, ".controls .btn").click(); // newer
  assert.deepEqual(texts(card, ".player .tag"), ["Cat"]);
  $(card, '[data-close="1"]').click();
  assert.equal($$(card, ".tile").length, 12);
});

test("an administrator says which cat it was, the video plays on", async () => {
  const window = loadCard("visits");
  const { hass, byDay } = hassWithVisits();
  hass.user = { is_admin: true };
  const list = hass.wsHandler;
  hass.wsHandler = (msg) => {
    if (msg.type === "petlibro_mqtt/recordings/assign") {
      const item = byDay[TODAY].find((i) => i.id === msg.recording);
      item.assigned = true;
      item.pets = msg.pet_id ? [{ id: msg.pet_id, name: "Leo" }] : [];
      return null;
    }
    const result = list(msg);
    result.devices[0].pets = [{ id: 7, name: "Mia" }, { id: 8, name: "Leo" }];
    return result;
  };
  const card = await mount(window, "visits", {}, hass);
  $$(card, ".tile")[0].click();
  const video = $(card, "video");
  let select = $(card, "select[data-assign]");
  assert.deepEqual(texts(card, "select[data-assign] option"), ["Not assigned", "Mia", "Leo"]);
  assert.equal(select.value, "");
  select.value = "8";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await settle();
  const asked = hass.ws.find((m) => m.type === "petlibro_mqtt/recordings/assign");
  assert.equal(asked.recording, byDay[TODAY][0].id);
  assert.equal(asked.pet_id, 8);
  assert.equal($(card, "video"), video);
  assert.deepEqual(texts(card, ".player .tag"), ["Leo"]);
  select = $(card, "select[data-assign]");
  assert.equal(select.value, "8");
  // And back to no cat.
  select.value = "";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await settle();
  assert.equal(hass.ws.filter((m) => m.type === "petlibro_mqtt/recordings/assign").at(-1).pet_id, null);
  assert.deepEqual(texts(card, ".player .tag"), ["Cat"]);
});

test("others see the cat but cannot change it", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  hass.user = { is_admin: false };
  const list = hass.wsHandler;
  hass.wsHandler = (msg) => {
    const result = list(msg);
    result.devices[0].pets = [{ id: 7, name: "Mia" }];
    return result;
  };
  const card = await mount(window, "visits", {}, hass);
  $$(card, ".tile")[1].click();
  assert.ok(texts(card, ".player .tag").includes("Mia"));
  assert.equal($(card, "select[data-assign]"), null);
});

// The integration with videos without a visit: two today, one older.
function hassWithCleanup() {
  const { hass, byDay } = hassWithVisits();
  hass.user = { is_admin: true };
  let empty = [visit(TODAY, 40), visit(TODAY, 41), visit(OLD, 30)];
  const list = hass.wsHandler;
  hass.wsHandler = (msg) => {
    if (msg.type === "petlibro_mqtt/recordings/without_visit") return { recordings: empty, size: 5e6 * empty.length };
    if (msg.type === "petlibro_mqtt/recordings/delete_without_visit") {
      empty = [];
      return { deleted: msg.recordings.length, size: 0 };
    }
    if (msg.type === "petlibro_mqtt/recordings/assign") {
      empty = empty.filter((i) => i.id !== msg.recording);
      return null;
    }
    const result = list(msg);
    result.devices[0].pets = [{ id: 7, name: "Mia" }];
    return result;
  };
  const sent = (what) => hass.ws.filter((m) => m.type === `petlibro_mqtt/recordings/${what}`);
  return { hass, byDay, sent };
}

test("videos without a visit: shown first, deleted only once confirmed", async () => {
  const window = loadCard("visits");
  const { hass, sent } = hassWithCleanup();
  const card = await mount(window, "visits", {}, hass);
  const answers = [false, true];
  const asked = [];
  window.confirm = (text) => (asked.push(text), answers.shift());
  $(card, '[data-cleanup="show"]').click();
  await settle();
  assert.equal($$(card, ".tile").length, 3);
  assert.match($$(card, ".tile .where")[2].textContent, /^Fri, Nov 20, /);
  assert.equal($(card, '[data-cleanup="delete"]').textContent, "Delete 3 (15 MB)");
  $(card, '[data-cleanup="delete"]').click();
  await settle();
  assert.deepEqual(asked, ["Delete 3 videos for good?"]);
  assert.equal(sent("delete_without_visit").length, 0);
  // One of them is a visit after all: given to Mia, it leaves the list.
  $$(card, ".tile")[0].click();
  const select = $(card, "select[data-assign]");
  select.value = "7";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await settle();
  assert.equal($(card, '[data-cleanup="delete"]').textContent, "Delete 2 (10 MB)");
  const shown = $$(card, ".tile").map((el) => el.dataset.open);
  $(card, '[data-cleanup="delete"]').click();
  await settle();
  assert.deepEqual([...sent("delete_without_visit")[0].recordings], shown);
  // Back to the day.
  assert.equal($$(card, ".tile").length, 12);
  assert.ok($(card, "select[data-day]"));
});

test("the clean-up can be left, and is for administrators", async () => {
  const window = loadCard("visits");
  const { hass, sent } = hassWithCleanup();
  const card = await mount(window, "visits", { device_id: "dev1" }, hass);
  $(card, '[data-cleanup="show"]').click();
  await settle();
  assert.equal(sent("without_visit")[0].device_id, "dev1");
  $(card, '[data-cleanup="cancel"]').click();
  assert.equal($$(card, ".tile").length, 12);
  assert.equal(sent("delete_without_visit").length, 0);
  hass.user = { is_admin: false };
  const other = await mount(window, "visits", {}, hass);
  assert.equal($(other, "[data-cleanup]"), null);
});

test("an empty list says how to turn recording on", async () => {
  const window = loadCard("visits");
  const hass = new FakeHass();
  hass.wsHandler = () => ({ recordings: [], day: null, days: [], devices: [{ device_id: "dev1", device: "Luma", enabled: false, recording: false, keep_days: 30, usage: 0, count: 0 }] });
  const card = await mount(window, "visits", {}, hass);
  assert.match($(card, ".empty").textContent, /No videos yet/);
  assert.match($(card, ".hint").textContent, /Record visits/);
});

test("German texts", async () => {
  const window = loadCard("visits");
  const { hass } = hassWithVisits();
  hass.locale = { language: "de" };
  const card = await mount(window, "visits", {}, hass);
  assert.equal($(card, ".name").textContent, "Besuche");
  assert.equal(texts(card, "select[data-day] option")[0], "Heute · 15");
  assert.equal($(card, ".more").textContent, "Mehr anzeigen");
});
