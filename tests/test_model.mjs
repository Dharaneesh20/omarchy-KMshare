import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const modelPath = path.resolve(import.meta.dirname, "..", "Model.js");
const code = fs.readFileSync(modelPath, "utf8");
const ctx = vm.createContext({});
vm.runInContext(code, ctx);

assert.equal(ctx.isValidPort(4242), true);
assert.equal(ctx.isValidPort(70000), false);
assert.equal(ctx.isValidSubnet("192.168.1.0/24"), true);
assert.equal(ctx.isValidSubnet("999.168.1.0/24"), false);

const parsed = ctx.parseHealth(JSON.stringify({
  schema: 1,
  subnet: "192.168.1.0/24",
  port: 4242,
  package: { state: "ok", detail: "lan-mouse 0.11.0" },
  config: { state: "ok", detail: "1 authorized fingerprint" },
  firewall: { state: "ok", detail: "Allows udp/4242" },
  network: { state: "mismatch", detail: "Active LAN differs" },
  daemon: { state: "running", detail: "Running as PID 123", desired: "on", pid: 123 }
}));

assert.equal(ctx.tierFor(parsed, "network"), "warn");
assert.match(ctx.tooltipText(parsed), /Network: Active LAN differs/);
console.log("Model.js tests passed");
