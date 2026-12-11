/**
 * ego-browser nodejs local AI closed-loop helper template.
 *
 * Rendered by `local_ai_suite.py ego-bridge --out /tmp/ego-m6-helper.mjs`
 * so `ego-browser nodejs` (which does not inherit shell env vars) can call
 * the LAN Local AI Suite directly via Node.js built-in fetch() with automatic
 * graceful fallback on timeout or 503 host_memory_guard.
 */

import fs from "node:fs/promises";

export const BASE_URL = __LOCAL_AI_SUITE_URL__;
export const API_TOKEN = __LOCAL_AI_SUITE_TOKEN__;

function makeHeaders(hasBody) {
  const h = { Accept: "application/json" };
  if (hasBody) h["Content-Type"] = "application/json";
  if (API_TOKEN) h["Authorization"] = `Bearer ${API_TOKEN}`;
  return h;
}

async function callJson(path, payload = null, timeoutMs = 45000) {
  const t0 = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${BASE_URL}${path}`, {
      method: payload === null ? "GET" : "POST",
      headers: makeHeaders(payload !== null),
      body: payload === null ? undefined : JSON.stringify(payload),
      signal: controller.signal,
    });
    const text = await res.text();
    const clientElapsedMs = Date.now() - t0;
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { raw: text };
    }
    if (res.status === 502 || res.status === 503 || res.status === 504) {
      return { ok: false, fallback: true, status: res.status, clientElapsedMs, reason: data.detail || text.slice(0, 240) };
    }
    if (!res.ok) {
      return { ok: false, fallback: false, status: res.status, clientElapsedMs, reason: data.detail || text.slice(0, 240) };
    }
    return { ok: true, fallback: false, clientElapsedMs, data };
  } catch (err) {
    return { ok: false, fallback: true, status: null, clientElapsedMs: Date.now() - t0, reason: String(err) };
  } finally {
    clearTimeout(timer);
  }
}

async function readImageBase64(imagePath) {
  const buf = await fs.readFile(imagePath);
  return buf.toString("base64");
}

export async function health(timeoutMs = 2500) {
  return callJson("/health", null, timeoutMs);
}

export async function ocr(imagePath, timeoutMs = 25000) {
  const image = await readImageBase64(imagePath);
  const res = await callJson("/v1/ocr", { image }, timeoutMs);
  if (!res.ok) return res;
  const items = res.data.items || [];
  return {
    ok: true,
    model: res.data.model || "rapidocr",
    items,
    fullText: items.map((x) => x.text).filter(Boolean).join("\n"),
    latencyMs: res.data.latency_ms ?? null,
    clientElapsedMs: res.clientElapsedMs,
  };
}

export async function parseUi(imagePath, { conf = 0.05, caption = false, timeoutMs = 60000 } = {}) {
  const image = await readImageBase64(imagePath);
  const res = await callJson("/v1/omniparser", { image, conf, caption, draw: false }, timeoutMs);
  if (!res.ok) return res;
  return {
    ok: true,
    model: res.data.model || "omniparser",
    elements: res.data.elements || [],
    count: res.data.count || 0,
    latencyMs: res.data.latency_ms ?? null,
    clientElapsedMs: res.clientElapsedMs,
    raw: res.data,
  };
}

export async function locate(imagePath, target, timeoutMs = 60000) {
  const image = await readImageBase64(imagePath);
  const res = await callJson("/v1/vlm/locate", { image, target }, timeoutMs);
  if (!res.ok) return res;
  return {
    ok: true,
    model: res.data.model || "qwen3-vl-4b",
    center: res.data.center || null,
    box: res.data.box || null,
    latencyMs: res.data.latency_ms ?? null,
    clientElapsedMs: res.clientElapsedMs,
    raw: res.data,
  };
}

export async function decideChoice(state, criteria, { model = "d3-mini", questionName = "decision", timeoutMs = 45000 } = {}) {
  const payload = {
    model,
    state,
    questions: {
      [questionName]: { type: "choice", criteria },
    },
  };
  const res = await callJson("/v1/systemone", payload, timeoutMs);
  if (!res.ok) return res;
  const ans = (res.data.answers || {})[questionName] || {};
  return {
    ok: true,
    choice: ans.choice || null,
    confidence: ans.confidence ?? null,
    probabilities: ans.probabilities || {},
    routedWorker: res.data.routed_worker || model,
    latencyMs: res.data.latency_ms ?? null,
    clientElapsedMs: res.clientElapsedMs,
  };
}

/**
 * Screenshot -> OmniParser structured elements -> D3-mini choice -> mouse click.
 * Ideal for canvas/no-DOM popups (0.40s warm loop on M6 with zero added swap).
 */
export async function clickElementByOmniAndD3(page, goal, { shotPath = "/tmp/ego-local-ai-shot.png", label = "local ai click" } = {}) {
  await page.screenshot({ path: shotPath });
  const parsed = await parseUi(shotPath);
  if (!parsed.ok) return parsed;
  const criteria = {};
  const byKey = {};
  for (const el of parsed.elements.slice(0, 25)) {
    const key = `el_${el.id ?? Object.keys(criteria).length}`;
    const desc = `${el.type || "control"} "${el.content || ""}" at (${(el.center || []).join(",")})`;
    criteria[key] = desc;
    byKey[key] = el;
  }
  criteria.none = "No matching target button or control is visible";
  const decision = await decideChoice(`Goal: ${goal}`, criteria, { model: "d3-mini" });
  if (!decision.ok) return decision;
  if (!decision.choice || decision.choice === "none" || !byKey[decision.choice]?.center) {
    return { ok: false, fallback: true, reason: `no_confident_match:${decision.choice}`, decision };
  }
  const [x, y] = byKey[decision.choice].center;
  await page.mouse.click(x, y, { label });
  return { ok: true, clicked: [x, y], element: byKey[decision.choice], decision };
}
