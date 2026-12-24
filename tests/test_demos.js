const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadGlobal(file, name) {
  const full = path.join(__dirname, "..", file);
  const code = fs.readFileSync(full, "utf8");
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(`${code}\nthis.result = ${name};`, ctx);
  return ctx.result;
}

test("yezixi cards: 40 cards, 4 doors x 10, points 1-10 each", () => {
  const cards = loadGlobal("src/demos/yezixi-demo/data.js", "YEZIXI_CARDS");
  assert.equal(cards.length, 40);
  const doorValue = { "万贯": 4, "索子": 3, "文钱": 2, "十字": 1 };
  for (const door of Object.keys(doorValue)) {
    const list = cards.filter((c) => c["门"] === door);
    assert.equal(list.length, 10, `${door} count`);
    const points = list.map((c) => c["点数"]).sort((a, b) => a - b);
    assert.deepEqual(Array.from(points), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], `${door} points`);
    for (const card of list) {
      assert.equal(card["门值"], doorValue[door], `${card.id} 门值`);
      for (const field of ["名号", "绰号", "称谓"]) {
        assert.ok(card[field], `${card.id} missing ${field}`);
      }
    }
  }
  const ids = new Set(cards.map((c) => c.id));
  assert.equal(ids.size, 40);
});

test("card game demo cards have unique ids and fields", () => {
  const cards = loadGlobal("src/demos/card-game-demo/data.js", "CARDS");
  assert.ok(Array.isArray(cards) && cards.length > 0);
  const ids = new Set();
  for (const card of cards) {
    assert.ok(card.id && !ids.has(card.id), `invalid/duplicate id: ${card.id}`);
    ids.add(card.id);
    for (const field of ["name", "cost", "atk", "hp", "text", "art", "rarity", "type"]) {
      assert.ok(Object.prototype.hasOwnProperty.call(card, field),
                `${card.id} missing ${field}`);
    }
    assert.equal(typeof card.art, "string");
  }
});
