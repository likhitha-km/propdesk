import { test } from "node:test";
import assert from "node:assert/strict";
import { duration, slaText, initials, pct } from "./format.ts";

test("durations read naturally", () => {
  assert.equal(duration(45), "45 min");
  assert.equal(duration(90), "1 h 30 min");
  assert.equal(duration(60 * 26), "1 d 2 h");
  assert.equal(duration(null), "—");
});

test("service level text", () => {
  assert.equal(slaText("breached", -125), "Overdue by 2 h 5 min");
  assert.equal(slaText("within", 300), "5 h left");
  assert.equal(slaText("met", 10), "Met target");
});

test("initials ignore job titles in brackets", () => {
  assert.equal(initials("Prakash H (Lift AMC)"), "PH");
  assert.equal(pct(87.456, 1), "87.5%");
});
