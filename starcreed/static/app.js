"use strict";

const state = {
  me: null,
  bots: [],
  botId: localStorage.getItem("sc-bot") || null,
  days: Number(localStorage.getItem("sc-days") || 30),
  view: "overview",
  subStatus: "all",
  subQuery: "",
  txKind: "",
  plans: [],
};

const $ = (sel) => document.querySelector(sel);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
};

/* ---------- formatting ---------- */
const nf = new Intl.NumberFormat("en-US");
function stars(n) {
  const value = Number(n || 0);
  const rounded = Math.abs(value) >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
  return nf.format(rounded);
}
function shortDate(ts) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
}
function shortDateYear(ts) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "2-digit", timeZone: "UTC" });
}
function stamp(ts) {
  if (!ts) return "never";
  return new Date(ts * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) + " UTC";
}
function inDays(days) {
  if (days === 0) return "today";
  if (days === 1) return "in 1 day";
  return "in " + days + " days";
}
function pct(value) {
  return (Math.round(Number(value || 0) * 10) / 10).toString() + "%";
}

/* ---------- api ---------- */
async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...options,
  });
  let body = null;
  const text = await response.text();
  if (text) {
    try { body = JSON.parse(text); } catch (err) { body = { error: text.slice(0, 200) }; }
  }
  if (!response.ok) {
    const message = (body && body.error) || "request failed (" + response.status + ")";
    if (response.status === 401) { showLogin(); }
    throw new Error(message);
  }
  return body || {};
}

let toastTimer = null;
function toast(message, ms = 3200) {
  const node = $("#toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, ms);
}

/* ---------- theme ---------- */
function applyTheme(theme) {
  if (theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("sc-theme", theme);
  } else {
    delete document.documentElement.dataset.theme;
    localStorage.removeItem("sc-theme");
  }
  const current = document.documentElement.dataset.theme ||
    (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  $("#theme-toggle").textContent = current === "dark" ? "Light" : "Dark";
}

/* ---------- auth ---------- */
function showLogin() {
  $("#app").hidden = true;
  $("#login").hidden = false;
  setTimeout(() => $("#login-pass").focus(), 40);
}

function showApp() {
  $("#login").hidden = true;
  $("#app").hidden = false;
}

async function login(event) {
  event.preventDefault();
  const button = event.target.querySelector("button");
  button.disabled = true;
  try {
    await api("/api/login", {
      method: "POST",
      body: JSON.stringify({ username: $("#login-user").value.trim(), password: $("#login-pass").value }),
    });
    await boot();
  } catch (err) {
    $("#login-note").textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

/* ---------- boot ---------- */
async function boot() {
  try {
    state.me = await api("/api/me");
  } catch (err) {
    showLogin();
    return;
  }
  showApp();
  $("#version").textContent = "v" + (state.me.version || "1");
  if (state.me.fixtures) $("#foot-note").textContent = "Fixture mode: recorded Telegram responses · times in UTC";
  await loadBots();
  switchView(state.view);
}

async function loadBots() {
  const data = await api("/api/bots");
  state.bots = data.bots || [];
  const select = $("#bot-select");
  select.innerHTML = "";
  state.bots.forEach((bot) => {
    const option = el("option", null, bot.name + (bot.username ? " · @" + bot.username : ""));
    option.value = bot.id;
    select.appendChild(option);
  });
  if (state.bots.length > 1) select.hidden = false;
  if (!state.bots.find((bot) => bot.id === state.botId)) {
    state.botId = state.bots.length ? state.bots[0].id : null;
  }
  if (state.botId) {
    localStorage.setItem("sc-bot", state.botId);
    select.value = state.botId;
  }
  const bot = currentBot();
  $("#bot-label").textContent = bot ? (bot.username ? "@" + bot.username : bot.name) : "Stars revenue";
  $("#connect-panel").hidden = Boolean(bot);
  $("#dash").hidden = !bot;
}

function currentBot() {
  return state.bots.find((bot) => bot.id === state.botId) || null;
}

/* ---------- views ---------- */
function switchView(view) {
  state.view = view;
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.setAttribute("aria-selected", String(tab.dataset.view === view));
  });
  ["overview", "subscribers", "transactions", "plans", "settings"].forEach((name) => {
    $("#view-" + name).hidden = name !== view;
  });
  if (!state.botId) return;
  if (view === "overview") loadOverview();
  if (view === "subscribers") loadSubscribers();
  if (view === "transactions") loadTransactions();
  if (view === "plans") loadPlans();
  if (view === "settings") loadSettings();
}

/* ---------- overview ---------- */
async function loadOverview() {
  if (!state.botId) return;
  try {
    const data = await api("/api/overview?bot_id=" + encodeURIComponent(state.botId) + "&days=" + state.days);
    state.overview = data;
    renderKpis(data.kpis);
    renderChart(data.series, data.kpis);
    renderPlanSplit(data.by_plan);
    renderExpiring(data.expiring, data.kpis);
    renderTelegram(data.telegram);
    renderMovements(data.kpis.movement, data.kpis);
    $("#plan-window").textContent = "last " + state.days + " days";
    $("#movement-window").textContent = "last " + state.days + " days";
  } catch (err) {
    toast(err.message);
  }
}

function kpiCard(label, value, suffix, sub, tone) {
  const card = el("div", "kpi");
  card.appendChild(el("span", "kpi-label", label));
  const number = el("div", "kpi-value", value);
  if (suffix) number.appendChild(el("small", null, suffix));
  card.appendChild(number);
  const line = el("div", "kpi-sub" + (tone ? " " + tone : ""), sub);
  card.appendChild(line);
  return card;
}

function renderKpis(k) {
  const box = $("#kpis");
  box.innerHTML = "";
  const movement = k.movement || {};
  const netTone = (movement.net_stars || 0) > 0 ? "pos" : (movement.net_stars || 0) < 0 ? "neg" : "";
  const netLabel = (movement.net_stars || 0) >= 0 ? "+" + stars(movement.net_stars) + " ★ net" : stars(movement.net_stars) + " ★ net";
  box.appendChild(kpiCard("MRR", stars(k.mrr_stars), "★", netLabel + " in " + k.window_days + "d", netTone));
  box.appendChild(kpiCard("Active subscribers", nf.format(k.active_subscribers), null, "of " + nf.format(k.total_subscribers) + " ever seen"));
  box.appendChild(
    kpiCard(
      "Expiring in 7 days",
      nf.format(k.expiring_7d),
      null,
      k.expiring_7d ? stars(k.expiring_7d_stars) + " ★/mo at risk" : "nothing due this week",
      k.expiring_7d ? "neg" : ""
    )
  );
  box.appendChild(
    kpiCard(
      "Refunds, " + k.window_days + "d",
      nf.format(k.refunds_count),
      null,
      k.refunds_count ? stars(k.refunds_stars) + " ★ returned" : "none this window"
    )
  );
  box.appendChild(
    kpiCard(
      "Churn, " + k.window_days + "d",
      pct(k.churn_rate),
      null,
      k.churn_base ? k.churn_count + " of " + k.churn_base + " terms ending" : "no terms ended"
    )
  );
}

function renderChart(series, kpis) {
  const box = $("#chart");
  box.innerHTML = "";
  const measured = Math.round(box.clientWidth || 720);
  const width = Math.max(300, measured);
  const height = width < 480 ? 170 : 210;
  const padL = width < 480 ? 30 : 38, padR = 8, padT = 12, padB = 22;
  const innerW = width - padL - padR, innerH = height - padT - padB;
  const values = series.map((d) => d.stars);
  const maxRefund = Math.max(0, ...series.map((d) => d.refunds));
  const rawMax = Math.max(1, ...values);
  const step = rawMax > 500 ? 500 : rawMax > 100 ? 100 : rawMax > 20 ? 20 : 5;
  const top = Math.ceil(rawMax / step) * step;
  const labelSize = width < 480 ? 10 : 10.5;
  const x = (i) => padL + (series.length <= 1 ? innerW / 2 : (i / (series.length - 1)) * innerW);
  const y = (v) => padT + innerH - (v / top) * innerH;

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 " + width + " " + height);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Daily revenue for the last " + series.length + " days");

  [0, 0.5, 1].forEach((fraction) => {
    const line = document.createElementNS(svg.namespaceURI, "line");
    line.setAttribute("x1", padL);
    line.setAttribute("x2", width - padR);
    line.setAttribute("y1", y(top * fraction));
    line.setAttribute("y2", y(top * fraction));
    line.setAttribute("class", "grid-line");
    svg.appendChild(line);
    const label = document.createElementNS(svg.namespaceURI, "text");
    label.setAttribute("x", padL - 6);
    label.setAttribute("y", y(top * fraction) + 3);
    label.setAttribute("text-anchor", "end");
    label.setAttribute("class", "axis-label");
    label.style.fontSize = labelSize + "px";
    label.textContent = stars(top * fraction);
    svg.appendChild(label);
  });

  const linePath = series.map((d, i) => (i === 0 ? "M" : "L") + x(i).toFixed(1) + " " + y(d.stars).toFixed(1)).join(" ");
  const areaPath = linePath + " L" + x(series.length - 1).toFixed(1) + " " + y(0) + " L" + x(0).toFixed(1) + " " + y(0) + " Z";
  const area = document.createElementNS(svg.namespaceURI, "path");
  area.setAttribute("d", areaPath);
  area.setAttribute("class", "area");
  svg.appendChild(area);
  const line = document.createElementNS(svg.namespaceURI, "path");
  line.setAttribute("d", linePath);
  line.setAttribute("class", "line");
  svg.appendChild(line);

  if (maxRefund > 0) {
    series.forEach((d, i) => {
      if (!d.refunds) return;
      const bar = document.createElementNS(svg.namespaceURI, "rect");
      const h = Math.max(2, (d.refunds / top) * innerH);
      bar.setAttribute("x", x(i) - 1.5);
      bar.setAttribute("y", padT + innerH - h);
      bar.setAttribute("width", 3);
      bar.setAttribute("height", h);
      bar.setAttribute("class", "bar-refund");
      const tip = document.createElementNS(svg.namespaceURI, "title");
      tip.textContent = d.date + ": " + d.stars + " ★ in, " + d.refunds + " ★ refunded";
      bar.appendChild(tip);
      svg.appendChild(bar);
    });
  }

  series.forEach((d, i) => {
    const dot = document.createElementNS(svg.namespaceURI, "circle");
    dot.setAttribute("cx", x(i));
    dot.setAttribute("cy", y(d.stars));
    dot.setAttribute("r", i === series.length - 1 ? 2.6 : 0.1);
    dot.setAttribute("class", "dot");
    const tip = document.createElementNS(svg.namespaceURI, "title");
    tip.textContent = d.date + ": " + d.stars + " ★ from " + d.payments + " payment" + (d.payments === 1 ? "" : "s");
    dot.appendChild(tip);
    svg.appendChild(dot);
  });

  const marks = series.length > 2 ? [0, Math.floor((series.length - 1) / 2), series.length - 1] : [0, series.length - 1];
  marks.forEach((i) => {
    if (!series[i]) return;
    const label = document.createElementNS(svg.namespaceURI, "text");
    label.setAttribute("x", x(i));
    label.setAttribute("y", height - 6);
    label.setAttribute("text-anchor", i === 0 ? "start" : i === series.length - 1 ? "end" : "middle");
    label.setAttribute("class", "axis-label");
    label.style.fontSize = labelSize + "px";
    label.textContent = shortDate(new Date(series[i].date + "T00:00:00Z").getTime() / 1000);
    svg.appendChild(label);
  });

  box.appendChild(svg);
  $("#chart-foot").innerHTML =
    "<span><strong>" + stars(kpis.revenue_stars) + " ★</strong> collected</span>" +
    "<span>" + nf.format(kpis.payments_count) + " payments</span>" +
    "<span>" + stars(kpis.refunds_stars) + " ★ refunded</span>" +
    "<span>" + stars(kpis.net_stars) + " ★ net</span>";
}

function renderPlanSplit(rows) {
  const box = $("#plan-split");
  box.innerHTML = "";
  if (!rows.length) {
    box.appendChild(el("p", "empty-row", "No payments in this window yet."));
    return;
  }
  const max = Math.max(...rows.map((row) => row.stars), 1);
  const total = rows.reduce((sum, row) => sum + row.stars, 0) || 1;
  rows.forEach((row) => {
    const wrapper = el("div", "bar-row");
    const top = el("div", "bar-top");
    top.appendChild(el("span", "name", row.name));
    const share = Math.round((row.stars / total) * 100) + "%";
    const refunded = row.refunds ? " · " + stars(row.refunds) + " ★ refunded" : "";
    top.appendChild(el("span", "val", stars(row.stars) + " ★ · " + row.payments + "× · " + share + refunded));
    wrapper.appendChild(top);
    const track = el("div", "bar-track");
    const fill = el("div", "bar-fill");
    fill.style.width = Math.max(2, (row.stars / max) * 100) + "%";
    track.appendChild(fill);
    wrapper.appendChild(track);
    box.appendChild(wrapper);
  });
}

function renderExpiring(rows, kpis) {
  const box = $("#expiring");
  box.innerHTML = "";
  $("#expiring-count").textContent = rows.length ? rows.length + " subscriber" + (rows.length === 1 ? "" : "s") : "";
  if (!rows.length) {
    box.appendChild(el("p", "empty-row", "Nothing expires in the next seven days."));
    return;
  }
  rows.slice(0, 8).forEach((row) => {
    const line = el("div", "mini-row");
    const who = el("span", "who", row.name + (row.username ? " @" + row.username : ""));
    line.appendChild(who);
    const when = el("span", "when" + (row.days_left <= 2 ? " soon" : ""), inDays(row.days_left) + " · " + stars(row.monthly_stars) + " ★");
    line.appendChild(when);
    box.appendChild(line);
  });
}

function renderTelegram(side) {
  const box = $("#telegram-side");
  box.innerHTML = "";
  const facts = el("div", "facts");
  const addFact = (label, value) => {
    const row = el("div");
    row.appendChild(el("dt", null, label));
    row.appendChild(el("dd", null, value));
    facts.appendChild(row);
  };
  addFact("Star balance", side.balance_stars === null || side.balance_stars === undefined ? "not reported" : stars(side.balance_stars) + " ★");
  addFact("Balance checked", side.balance_checked_at ? stamp(side.balance_checked_at) : "never");
  addFact("Withdrawn", stars(side.withdrawn_stars) + " ★");
  addFact("Pending withdrawal", stars(side.pending_stars) + " ★");
  box.appendChild(facts);
  if (side.withdrawals.length) {
    side.withdrawals.slice(0, 4).forEach((row) => {
      const line = el("div", "mini-row");
      line.appendChild(el("span", "who", stars(row.stars) + " ★ · " + row.state));
      const link = el("a", "when", shortDateYear(row.ts));
      if (row.url) { link.href = row.url; link.target = "_blank"; link.rel = "noreferrer"; }
      line.appendChild(link);
      box.appendChild(line);
    });
  } else {
    box.appendChild(el("p", "empty-row", "No withdrawals recorded. Stars stay in the bot balance until you withdraw on Fragment."));
  }
}

function renderMovements(movement, kpis) {
  const box = $("#movements");
  box.innerHTML = "";
  if (!movement) return;
  const rows = [
    ["New subscriptions", "+" + stars(movement.new_stars) + " ★", movement.new_count + " terms started", "pos"],
    ["Churned", "−" + stars(movement.churned_stars) + " ★", movement.churned_count + " terms ended", "neg"],
    ["Net MRR movement", (movement.net_stars >= 0 ? "+" : "") + stars(movement.net_stars) + " ★", "against " + stars(kpis.mrr_stars) + " ★ current MRR", ""],
  ];
  rows.forEach(([label, value, note, tone]) => {
    const line = el("div", "mini-row");
    const left = el("span", "who");
    left.appendChild(el("span", null, label));
    left.appendChild(el("span", "gt-sub", note));
    line.appendChild(left);
    line.appendChild(el("span", "when" + (tone === "pos" ? "" : tone === "neg" ? "" : ""), value));
    box.appendChild(line);
  });
}

/* ---------- subscribers ---------- */
async function loadSubscribers() {
  if (!state.botId) return;
  const params = new URLSearchParams({ bot_id: state.botId, status: state.subStatus });
  if (state.subQuery) params.set("q", state.subQuery);
  try {
    const data = await api("/api/subscribers?" + params.toString());
    renderSubscribers(data.subscribers);
  } catch (err) {
    toast(err.message);
  }
}

function renderSubscribers(rows) {
  const table = $("#subs-table");
  table.innerHTML = "";
  const head = el("div", "gt-head");
  ["Subscriber", "Plan", "Last payment", "Expires"].forEach((label) => head.appendChild(el("span", null, label)));
  table.appendChild(head);
  if (!rows.length) {
    table.appendChild(el("p", "empty-row", "No subscribers match this filter yet."));
    return;
  }
  rows.forEach((row) => {
    const line = el("div", "gt-row");
    const who = el("div", "gt-cell");
    who.appendChild(el("span", "who-name", row.display_name || row.username || String(row.user_id)));
    who.appendChild(el("span", "who-handle", row.username ? "@" + row.username : "id " + row.user_id));
    who.appendChild(
      el("span", "gt-sub", row.plan_name + " · last paid " + shortDate(row.last_payment_at) + " · " + stars(row.stars_paid) + " ★")
    );
    line.appendChild(who);
    const plan = el("div", "gt-cell opt");
    plan.appendChild(el("span", null, row.plan_name));
    line.appendChild(plan);
    line.appendChild(el("div", "gt-cell opt", shortDateYear(row.last_payment_at)));
    const when = el("div", "gt-cell when");
    const tag = el("span", "tag " + row.state, row.state);
    when.appendChild(el("span", null, row.state === "active" ? inDays(row.days_left) : shortDate(row.expires_at) + " "));
    when.appendChild(tag);
    line.appendChild(when);
    table.appendChild(line);
  });
}

/* ---------- transactions ---------- */
async function loadTransactions() {
  if (!state.botId) return;
  const params = new URLSearchParams({ bot_id: state.botId, limit: "300" });
  if (state.txKind) params.set("kind", state.txKind);
  try {
    const data = await api("/api/transactions?" + params.toString());
    renderTransactions(data.transactions);
  } catch (err) {
    toast(err.message);
  }
}

function renderTransactions(rows) {
  const table = $("#tx-table");
  table.innerHTML = "";
  const head = el("div", "gt-head");
  ["Date", "Who", "Type", "Stars"].forEach((label) => head.appendChild(el("span", null, label)));
  table.appendChild(head);
  if (!rows.length) {
    table.appendChild(el("p", "empty-row", "No transactions recorded yet. Run a refresh to pull from Telegram."));
    return;
  }
  rows.forEach((row) => {
    const line = el("div", "gt-row");
    const when = el("div", "gt-cell");
    when.appendChild(el("span", null, shortDateYear(row.ts)));
    when.appendChild(el("span", "gt-sub", row.plan_name || row.payload || ""));
    line.appendChild(when);
    const who = el("div", "gt-cell");
    who.appendChild(el("span", "who-name", row.display_name || row.username || "—"));
    who.appendChild(el("span", "who-handle", row.username ? "@" + row.username : row.user_id ? "id " + row.user_id : ""));
    line.appendChild(who);
    const kind = el("div", "gt-cell opt");
    kind.appendChild(el("span", "tag " + (row.kind === "refund" ? "refunded" : row.kind === "payment" ? "active" : ""), row.kind));
    if (row.refunded) kind.appendChild(el("span", "tag refunded", "reversed"));
    line.appendChild(kind);
    const amount = el("div", "gt-cell num", (row.amount > 0 ? "+" : "") + stars(row.amount) + " ★");
    line.appendChild(amount);
    table.appendChild(line);
  });
}

/* ---------- plans ---------- */
async function loadPlans() {
  if (!state.botId) return;
  try {
    const data = await api("/api/plans?bot_id=" + encodeURIComponent(state.botId));
    state.plans = data.plans || [];
    renderPlans();
  } catch (err) {
    toast(err.message);
  }
}

function renderPlans() {
  const box = $("#plan-list");
  box.innerHTML = "";
  if (!state.plans.length) {
    box.appendChild(el("p", "empty-row", "No plans yet. Add one so payments map to names instead of raw payloads."));
    return;
  }
  state.plans.forEach((plan) => {
    const row = el("div", "plan-row");
    const left = el("div");
    left.appendChild(el("div", "plan-name", plan.name));
    left.appendChild(
      el("div", "plan-meta", plan.stars + " ★ / " + plan.period_days + "d · ≈ " + stars(plan.monthly_stars) + " ★/mo · payload " + (plan.payload_prefix || "any"))
    );
    row.appendChild(left);
    const actions = el("div", "plan-actions");
    const edit = el("button", "btn btn-quiet", "Edit");
    edit.addEventListener("click", () => editPlan(row, plan));
    const remove = el("button", "btn btn-quiet", "Delete");
    remove.addEventListener("click", async () => {
      if (!confirm("Delete plan " + plan.name + "? Payments stay, they just stop matching it.")) return;
      try {
        await api("/api/plans/" + plan.id, { method: "DELETE" });
        await loadPlans();
        toast("Plan deleted");
      } catch (err) { toast(err.message); }
    });
    actions.appendChild(edit);
    actions.appendChild(remove);
    row.appendChild(actions);
    box.appendChild(row);
  });
}

function editPlan(row, plan) {
  row.innerHTML = "";
  const form = el("div", "form-grid");
  const fields = [
    ["Name", "text", plan.name, "name"],
    ["Price in Stars", "number", plan.stars, "stars"],
    ["Period in days", "number", plan.period_days, "period_days"],
    ["Payload prefix", "text", plan.payload_prefix, "payload_prefix"],
  ];
  const inputs = {};
  fields.forEach(([label, type, value, key]) => {
    const wrap = el("label", "field");
    wrap.appendChild(el("span", null, label));
    const input = el("input");
    input.type = type;
    input.value = value === undefined || value === null ? "" : value;
    wrap.appendChild(input);
    form.appendChild(wrap);
    inputs[key] = input;
  });
  row.appendChild(form);
  const actions = el("div", "plan-actions");
  const save = el("button", "btn btn-primary", "Save");
  save.addEventListener("click", async () => {
    try {
      await api("/api/plans/" + plan.id, {
        method: "PATCH",
        body: JSON.stringify({
          name: inputs.name.value.trim(),
          stars: Number(inputs.stars.value),
          period_days: Number(inputs.period_days.value),
          payload_prefix: inputs.payload_prefix.value.trim(),
        }),
      });
      await loadPlans();
      toast("Plan saved");
    } catch (err) { toast(err.message); }
  });
  const cancel = el("button", "btn btn-quiet", "Cancel");
  cancel.addEventListener("click", renderPlans);
  actions.appendChild(save);
  actions.appendChild(cancel);
  row.appendChild(actions);
}

async function addPlan(event) {
  event.preventDefault();
  try {
    await api("/api/plans?bot_id=" + encodeURIComponent(state.botId), {
      method: "POST",
      body: JSON.stringify({
        name: $("#plan-name").value.trim(),
        stars: Number($("#plan-stars").value),
        period_days: Number($("#plan-days").value),
        payload_prefix: $("#plan-prefix").value.trim(),
      }),
    });
    $("#plan-form").reset();
    $("#plan-days").value = 30;
    await loadPlans();
    toast("Plan added");
  } catch (err) { toast(err.message); }
}

/* ---------- settings ---------- */
async function loadSettings() {
  if (!state.botId) return;
  const bot = currentBot();
  const facts = $("#bot-facts");
  facts.innerHTML = "";
  const add = (label, value) => {
    const row = el("div");
    row.appendChild(el("dt", null, label));
    row.appendChild(el("dd", null, value));
    facts.appendChild(row);
  };
  add("Label", bot.name);
  add("Username", bot.username ? "@" + bot.username : "not reported");
  add("Token", bot.token_hint || "stored");
  add("Connected", bot.created_at ? String(bot.created_at).slice(0, 10) : "—");
  add("Last pull", bot.last_sync ? String(bot.last_sync).replace("T", " ").slice(0, 16) + " UTC" : "never");
  add("Last error", bot.last_error || "none");
  try {
    const info = await api("/api/ingest-info/" + bot.id);
    $("#ingest-url").textContent = info.url;
  } catch (err) {
    $("#ingest-url").textContent = "unavailable";
  }
}

/* ---------- actions ---------- */
async function refreshNow(button) {
  if (!state.botId) return;
  const label = button ? button.textContent : "";
  if (button) { button.disabled = true; button.textContent = "Pulling…"; }
  try {
    const result = await api("/api/bots/" + state.botId + "/refresh", { method: "POST" });
    toast(result.added ? "Pulled " + result.added + " new transactions" : "Already up to date");
    await loadBots();
    switchView(state.view);
  } catch (err) {
    toast(err.message, 5000);
  } finally {
    if (button) { button.disabled = false; button.textContent = label; }
  }
}

async function connectBot(tokenInput, nameInput, button) {
  const token = tokenInput.value.trim();
  if (!token) { toast("Paste the bot token first"); return; }
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "Connecting…";
  try {
    const data = await api("/api/bots", { method: "POST", body: JSON.stringify({ token, name: nameInput.value.trim() || null }) });
    state.botId = data.bot.id;
    localStorage.setItem("sc-bot", state.botId);
    tokenInput.value = "";
    nameInput.value = "";
    await loadBots();
    switchView("overview");
    toast("Connected " + data.bot.name + (data.first_sync ? ", " + data.first_sync.added + " transactions pulled" : ""));
  } catch (err) {
    toast(err.message, 6000);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

async function deleteBot() {
  const bot = currentBot();
  if (!bot) return;
  if (!confirm("Delete " + bot.name + " and all of its local data? Telegram is not touched.")) return;
  try {
    await api("/api/bots/" + bot.id, { method: "DELETE" });
    state.botId = null;
    localStorage.removeItem("sc-bot");
    await loadBots();
    switchView("overview");
    toast("Bot removed");
  } catch (err) { toast(err.message); }
}

/* ---------- wiring ---------- */
function wire() {
  $("#login-form").addEventListener("submit", login);
  $("#theme-toggle").addEventListener("click", () => {
    const current = document.documentElement.dataset.theme ||
      (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    applyTheme(current === "dark" ? "light" : "dark");
  });
  $("#signout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" }).catch(() => {});
    showLogin();
  });
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => switchView(tab.dataset.view));
  });
  $("#bot-select").addEventListener("change", (event) => {
    state.botId = event.target.value;
    localStorage.setItem("sc-bot", state.botId);
    loadBots().then(() => switchView(state.view));
  });
  $("#refresh").addEventListener("click", (event) => refreshNow(event.currentTarget));
  $("#refresh-2").addEventListener("click", (event) => refreshNow(event.currentTarget));
  $("#connect-btn").addEventListener("click", () => connectBot($("#token"), $("#bot-name"), $("#connect-btn")));
  $("#connect-btn2").addEventListener("click", () => connectBot($("#token2"), $("#bot-name2"), $("#connect-btn2")));
  $("#delete-bot").addEventListener("click", deleteBot);
  $("#plan-form").addEventListener("submit", addPlan);
  $("#range-seg").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    state.days = Number(button.dataset.days);
    localStorage.setItem("sc-days", String(state.days));
    $("#range-seg").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
    loadOverview();
  });
  $("#sub-status").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    state.subStatus = button.dataset.status;
    $("#sub-status").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
    loadSubscribers();
  });
  let searchTimer = null;
  $("#sub-search").addEventListener("input", (event) => {
    clearTimeout(searchTimer);
    const value = event.target.value;
    searchTimer = setTimeout(() => { state.subQuery = value; loadSubscribers(); }, 220);
  });
  $("#tx-kind").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    state.txKind = button.dataset.kind;
    $("#tx-kind").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
    loadTransactions();
  });
  $("#copy-ingest").addEventListener("click", async () => {
    const text = $("#ingest-url").textContent;
    try {
      await navigator.clipboard.writeText(text);
      toast("Copied");
    } catch (err) {
      toast("Select the URL and copy it");
    }
  });
  const setExport = () => {
    if (!state.botId) return;
    const suffix = "?bot_id=" + encodeURIComponent(state.botId);
    ["#export-subs", "#export-subs-2"].forEach((sel) => { $(sel).href = "/api/export/subscribers.csv" + suffix; });
    ["#export-tx", "#export-tx-2"].forEach((sel) => { $(sel).href = "/api/export/transactions.csv" + suffix; });
  };
  document.addEventListener("click", setExport);
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.overview && state.view === "overview") renderChart(state.overview.series, state.overview.kpis);
    }, 180);
  });
  setInterval(() => {
    if (state.view === "overview" && state.botId && !document.hidden) loadOverview();
  }, 60000);
}

applyTheme(localStorage.getItem("sc-theme"));
wire();
boot();
