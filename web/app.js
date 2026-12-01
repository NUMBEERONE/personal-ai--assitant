/* Personal AI Assistant — web dashboard (vanilla JS, no build step).
 * Security: every piece of data is inserted with textContent (el() helper) — never innerHTML —
 * so event titles or document text can't inject scripts. CSP blocks inline scripts anyway. */
"use strict";

// ---------------------------------------------------------------- helpers
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid instanceof Node ? kid : String(kid));
  return e;
}
const $ = (id) => document.getElementById(id);
const view = () => $("view");
const pad = (n) => String(n).padStart(2, "0");
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const hm = (iso) => (iso || "").slice(11, 16);
const dateOf = (iso) => (iso || "").slice(0, 10);
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const CATS = ["general", "college", "work", "study", "cybersecurity", "collegebot", "grc", "exam", "assignment", "personal", "fitness", "meeting", "sleep"];
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function toast(msg, kind = "") {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast " + kind;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 4500);
}

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: { "X-Requested-With": "pa" }, credentials: "same-origin" };
  if (opts.body instanceof FormData) init.body = opts.body;
  else if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch("/api" + path, init);
  if (r.status === 401) { showLogin(); throw new Error("Please log in."); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    const msg = typeof data === "object" ? (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail) : data;
    throw new Error(msg || `Error ${r.status}`);
  }
  return data;
}
const run = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, "error"); } };

// ---------------------------------------------------------------- auth & shell
function showLogin() { $("shell").classList.add("hidden"); $("login").classList.remove("hidden"); }
function showShell() { $("login").classList.add("hidden"); $("shell").classList.remove("hidden"); }

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-error").textContent = "";
  try {
    await api("/auth/login", { method: "POST", body: { key: $("login-key").value } });
    $("login-key").value = "";
    showShell();
    refreshStatus();
    route();
  } catch (err) { $("login-error").textContent = err.message; }
});
$("logout").addEventListener("click", run(async () => { await api("/auth/logout", { method: "POST" }); showLogin(); }));

async function refreshStatus() {
  try {
    const st = await api("/system/status");
    const pill = $("ai-status");
    if (st.ollama.available && st.ollama.model_installed) { pill.textContent = "AI: " + st.ollama.model; pill.className = "pill ok"; }
    else if (st.ollama.available) { pill.textContent = "AI: model missing"; pill.className = "pill warn"; }
    else { pill.textContent = "AI offline (rules)"; pill.className = "pill bad"; }
    return st;
  } catch (_) { return null; }
}

// ---------------------------------------------------------------- shared widgets
function eventItem(ev, onClick) {
  const time = ev.all_day ? "All day" : `${hm(ev.occ_start_local)}–${hm(ev.occ_end_local)}`;
  return el("div", { class: "item" },
    el("div", {}, el("div", { class: "t" }, `${time}  ${ev.title}`),
      el("small", {}, `${ev.category} · ${ev.priority}${ev.recurrence !== "none" ? " · repeats " + ev.recurrence : ""}` +
        `${ev.status !== "scheduled" ? " · " + ev.status : ""}${ev.sync_state !== "local_only" ? " · sync: " + ev.sync_state : ""}`)),
    onClick ? el("button", { class: "secondary", onclick: () => onClick(ev) }, "Edit") : null);
}

function modal(title, body, actions) {
  const bg = el("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) bg.remove(); } },
    el("div", { class: "card modal" }, el("h2", {}, title), body, el("div", { class: "row" }, ...actions(() => bg.remove()))));
  document.body.append(bg);
  return bg;
}

function eventForm(ev) {
  const start = ev ? new Date(ev.occ_start_local || ev.start_utc) : new Date();
  const f = {
    title: el("input", { value: ev ? ev.title : "", maxlength: 200, placeholder: "Title" }),
    date: el("input", { type: "date", value: ev ? dateOf(ev.occ_start_local) : isoDate(start) }),
    start: el("input", { type: "time", value: ev ? hm(ev.occ_start_local) : "09:00" }),
    end: el("input", { type: "time", value: ev ? hm(ev.occ_end_local) : "10:00" }),
    category: el("select", {}, CATS.map((c) => el("option", { value: c }, c))),
    priority: el("select", {}, ["low", "normal", "high"].map((c) => el("option", { value: c }, c))),
    recurrence: el("select", {}, ["none", "daily", "weekdays", "weekly"].map((c) => el("option", { value: c }, c))),
    reminders: el("input", { value: ev ? ev.reminder_offsets : "15", placeholder: "15,60" }),
    description: el("textarea", { maxlength: 4000 }),
  };
  f.category.value = ev ? ev.category : "general";
  f.priority.value = ev ? ev.priority : "normal";
  f.recurrence.value = ev ? ev.recurrence : "none";
  f.description.value = ev ? ev.description : "";
  const body = el("div", { class: "grid" },
    el("label", {}, "Title", f.title),
    el("div", { class: "row" }, el("label", {}, "Date", f.date), el("label", {}, "Start", f.start), el("label", {}, "End", f.end)),
    el("div", { class: "row" }, el("label", {}, "Category", f.category), el("label", {}, "Priority", f.priority), el("label", {}, "Repeats", f.recurrence)),
    el("label", {}, "Reminders (minutes before, comma-separated)", f.reminders),
    el("label", {}, "Notes", f.description));
  const value = () => ({ title: f.title.value, date: f.date.value, start: f.start.value, end: f.end.value,
    category: f.category.value, priority: f.priority.value, recurrence: f.recurrence.value,
    reminder_offsets: f.reminders.value, description: f.description.value });
  return { body, value };
}

function openEventEditor(ev, after) {
  const form = eventForm(ev);
  modal(ev ? "Edit event" : "New event", form.body, (close) => [
    el("button", { onclick: run(async () => {
      const res = ev ? await api(`/events/${ev.id}`, { method: "PUT", body: form.value() })
                     : await api("/events", { method: "POST", body: form.value() });
      close();
      let msg = ev ? "Saved. Reminders recalculated." : res.created ? "Event added." : "That event already exists.";
      if (res.conflicts && res.conflicts.length) msg += ` ⚠️ Overlaps: ${res.conflicts.map((c) => c.title).join(", ")}`;
      if (res.wake_followup) msg += ` ⏰ Your ${res.wake_followup.current} alarm may need to move to ${res.wake_followup.recommended} — see Alarms.`;
      toast(msg);
      after && after();
    }) }, "Save"),
    ev ? el("button", { class: "secondary", onclick: run(async () => { await api(`/events/${ev.id}/done`, { method: "POST" }); close(); toast("Marked done."); after && after(); }) }, "Done") : null,
    ev ? el("button", { class: "danger", onclick: run(async () => {
      if (!confirm(`Cancel “${ev.title}”${ev.recurrence !== "none" ? " (whole series)" : ""}?`)) return;
      await api(`/events/${ev.id}`, { method: "DELETE" }); close(); toast("Cancelled."); after && after();
    }) }, "Cancel event") : null,
    el("button", { class: "secondary", onclick: close }, "Close"),
  ]);
}

// ---------------------------------------------------------------- pages
const pages = {};

pages[""] = async () => {
  const [ag, notes] = await Promise.all([api("/agenda"), api("/notifications")]);
  const wp = ag.wake_plan;
  view().replaceChildren(
    el("h1", {}, "Today"),
    el("div", { class: "grid g2" },
      el("div", { class: "card" }, el("h2", {}, new Date(ag.date + "T12:00").toDateString()),
        el("div", { class: "list" }, ag.events.length ? ag.events.map((e) => eventItem(e, (x) => openEventEditor(x, route))) : el("p", { class: "muted" }, "Nothing scheduled today."))),
      el("div", { class: "card" }, el("h2", {}, "Open tasks"),
        el("div", { class: "list" }, ag.tasks.length ? ag.tasks.slice(0, 8).map((t) => el("div", { class: "item" },
          el("div", {}, el("div", { class: "t" }, t.title), el("small", {}, t.due_utc ? "due " + new Date(t.due_utc + "Z").toLocaleString() : "no due date")),
          el("button", { class: "secondary", onclick: run(async () => { await api(`/tasks/${t.id}/done`, { method: "POST" }); route(); }) }, "Done")))
          : el("p", { class: "muted" }, "No open tasks."))),
      el("div", { class: "card" }, el("h2", {}, "Tomorrow's wake-up"),
        el("p", {}, el("strong", {}, wp.wake_time || "—"), wp.bedtime ? `  (bed by ${wp.bedtime})` : ""),
        el("ul", { class: "steps" }, wp.steps.map((s) => el("li", {}, s))),
        wp.warnings.map((w) => el("p", { class: "warn" }, "⚠️ " + w)),
        el("button", { onclick: run(async () => { const r = await api("/wake-plan/apply", { method: "POST", body: { date: wp.day } }); toast(`Alarm set for ${r.alarm.time_local}. Your phone picks it up at its next sync.`); route(); }) }, "Set this alarm")),
      el("div", { class: "card" }, el("h2", {}, "Notifications"),
        el("div", { class: "list" }, notes.length ? notes.slice(0, 8).map((n) => el("div", { class: "item" },
          el("div", {}, el("div", { class: "t" }, n.title), el("small", {}, n.body.split("\n").slice(0, 4).join(" · ")))))
          : el("p", { class: "muted" }, "Nothing yet.")),
        notes.length ? el("button", { class: "link", onclick: run(async () => { await api("/notifications/read", { method: "POST" }); toast("Marked read."); }) }, "Mark all read") : null)));
};

pages.week = async () => {
  const start = new Date(); start.setHours(0, 0, 0, 0);
  const days = [...Array(7)].map((_, i) => addDays(start, i));
  const evs = await api(`/events?start=${isoDate(days[0])}&end=${isoDate(days[6])}`);
  const todayIso = isoDate(new Date());
  view().replaceChildren(
    el("div", { class: "row" }, el("h1", {}, "Next 7 days"), el("button", { onclick: () => openEventEditor(null, route) }, "+ New event")),
    el("div", { class: "week" }, days.map((d) => {
      const iso = isoDate(d);
      const list = evs.filter((e) => dateOf(e.occ_start_local) === iso);
      return el("div", { class: "day" + (iso === todayIso ? " today" : "") },
        el("h3", {}, d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })),
        list.length ? list.map((e) => el("div", { class: `ev ${e.priority === "high" ? "high" : ""} ${e.status === "done" ? "done" : ""}`, onclick: () => openEventEditor(e, route) },
          el("div", {}, e.all_day ? "All day" : `${hm(e.occ_start_local)}–${hm(e.occ_end_local)}`), el("div", {}, e.title)))
          : el("div", { class: "muted" }, "—"));
    })));
};

pages.events = async () => {
  const start = new Date(); start.setHours(0, 0, 0, 0);
  const evs = await api(`/events?start=${isoDate(addDays(start, -7))}&end=${isoDate(addDays(start, 45))}`);
  const conflicts = await api("/events/conflicts");
  view().replaceChildren(
    el("div", { class: "row" }, el("h1", {}, "Events"), el("button", { onclick: () => openEventEditor(null, route) }, "+ New event")),
    conflicts.length ? el("div", { class: "card" }, el("h2", { class: "warn" }, `⚠️ ${conflicts.length} sync conflict(s)`),
      conflicts.map((c) => el("div", { class: "item" }, el("div", {}, el("div", { class: "t" }, c.title), el("small", {}, c.sync_error)),
        el("button", { class: "secondary", onclick: run(async () => { await api(`/events/${c.id}/resolve`, { method: "POST", body: { keep: "local" } }); route(); }) }, "Keep mine"),
        el("button", { class: "secondary", onclick: run(async () => { await api(`/events/${c.id}/resolve`, { method: "POST", body: { keep: "remote" } }); route(); }) }, "Keep Google's")))) : null,
    el("div", { class: "card" }, el("p", { class: "muted" }, "Last 7 days and next 45 days (repeating events listed per occurrence)."),
      el("div", { class: "list" }, evs.length ? evs.map((e) => el("div", {}, el("small", { class: "muted" }, dateOf(e.occ_start_local)), eventItem(e, (x) => openEventEditor(x, route)))) : el("p", { class: "muted" }, "No events."))));
};

pages.tasks = async () => {
  const list = await api("/tasks?include_done=true");
  const title = el("input", { placeholder: "New task (e.g. Finish GRC assignment)", maxlength: 200 });
  const due = el("input", { type: "date" });
  const prio = el("select", {}, ["normal", "high", "low"].map((p) => el("option", { value: p }, p)));
  view().replaceChildren(el("h1", {}, "Tasks"),
    el("div", { class: "card" }, el("div", { class: "row" }, title, due, prio,
      el("button", { onclick: run(async () => { if (!title.value.trim()) return; await api("/tasks", { method: "POST", body: { title: title.value, due_date: due.value || null, priority: prio.value } }); route(); }) }, "Add"))),
    el("div", { class: "card" }, el("div", { class: "list" }, list.length ? list.map((t) => el("div", { class: "item" },
      el("div", {}, el("div", { class: "t" }, (t.status === "done" ? "✅ " : "") + t.title + (t.priority === "high" ? " ❗" : "")),
        el("small", {}, t.due_utc ? "due " + new Date(t.due_utc + "Z").toLocaleString() : "no due date")),
      el("button", { class: "secondary", onclick: run(async () => { await api(`/tasks/${t.id}/done?done=${t.status !== "done"}`, { method: "POST" }); route(); }) }, t.status === "done" ? "Reopen" : "Done"),
      el("button", { class: "link", onclick: run(async () => { if (confirm("Delete task?")) { await api(`/tasks/${t.id}`, { method: "DELETE" }); route(); } }) }, "Delete")))
      : el("p", { class: "muted" }, "No tasks."))));
};

pages.alarms = async () => {
  const [list, devices] = await Promise.all([api("/alarms"), api("/devices")]);
  const tomorrow = isoDate(addDays(new Date(), 1));
  const planDate = el("input", { type: "date", value: tomorrow });
  const planBox = el("div");
  const showPlan = run(async () => {
    const p = await api(`/wake-plan?d=${planDate.value}`);
    planBox.replaceChildren(el("p", {}, "Recommended: ", el("strong", {}, p.wake_time), `  · bed by ${p.bedtime}`),
      el("ul", { class: "steps" }, p.steps.map((s) => el("li", {}, s))), p.warnings.map((w) => el("p", { class: "warn" }, "⚠️ " + w)),
      el("button", { onclick: run(async () => { const r = await api("/wake-plan/apply", { method: "POST", body: { date: planDate.value } }); toast(`Alarm ${r.alarm.time_local} saved.`); route(); }) }, "Apply"));
  });
  const t = el("input", { type: "time", value: "06:30" });
  const mode = el("select", {}, el("option", { value: "once" }, "Once"), el("option", { value: "days" }, "Repeating"));
  const d = el("input", { type: "date", value: tomorrow });
  const dayBoxes = DAYS.map((n, i) => el("label", { class: "check" }, el("input", { type: "checkbox", "data-d": i, checked: i < 5 }), n));
  const label = el("input", { value: "Wake up", maxlength: 120 });
  view().replaceChildren(el("h1", {}, "Alarms"),
    el("p", { class: "muted" }, "Alarms ring natively on your paired Android phone from its own copy — they keep working if this computer or Ollama is off."),
    el("div", { class: "grid g2" },
      el("div", { class: "card" }, el("h2", {}, "Wake-up planner"), el("div", { class: "row" }, planDate, el("button", { onclick: showPlan }, "Plan")), planBox),
      el("div", { class: "card" }, el("h2", {}, "New alarm"),
        el("div", { class: "row" }, el("label", {}, "Time", t), el("label", {}, "Type", mode), el("label", {}, "Date", d)),
        el("div", { class: "row" }, dayBoxes), el("label", {}, "Label", label),
        el("button", { onclick: run(async () => {
          const days = dayBoxes.map((b) => b.querySelector("input")).filter((x) => x.checked).map((x) => x.dataset.d).join(",");
          await api("/alarms", { method: "POST", body: { time_local: t.value, label: label.value,
            one_time_date: mode.value === "once" ? d.value : null, days: mode.value === "days" ? days : "" } });
          toast("Alarm saved."); route();
        }) }, "Save alarm"))),
    el("div", { class: "card" }, el("h2", {}, "Your alarms"), el("div", { class: "list" }, list.length ? list.map((a) => el("div", { class: "item" },
      el("div", {}, el("div", { class: "t" }, `${a.time_local}  ${a.label}`), el("small", {}, (a.one_time_date ? "once on " + a.one_time_date : "repeats " + a.days.split(",").map((x) => DAYS[+x]).join(", ")) + (a.enabled ? "" : " · off"))),
      el("button", { class: "secondary", onclick: run(async () => { await api(`/alarms/${a.id}`, { method: "PUT", body: { ...a, enabled: !a.enabled, days: a.one_time_date ? "" : a.days } }); route(); }) }, a.enabled ? "Turn off" : "Turn on"),
      el("button", { class: "link", onclick: run(async () => { if (confirm("Delete alarm?")) { await api(`/alarms/${a.id}`, { method: "DELETE" }); route(); } }) }, "Delete")))
      : el("p", { class: "muted" }, "No alarms yet."))),
    el("div", { class: "card" }, el("h2", {}, "Phones"),
      el("div", { class: "list" }, devices.map((dv) => el("div", { class: "item" }, el("div", {}, el("div", { class: "t" }, dv.name), el("small", {}, "last seen " + (dv.last_used_at || "never"))),
        el("button", { class: "danger", onclick: run(async () => { if (confirm("Revoke this phone's access?")) { await api(`/devices/${dv.id}`, { method: "DELETE" }); route(); } }) }, "Revoke")))),
      el("button", { onclick: run(async () => { const r = await api("/devices/pairing-code", { method: "POST" });
        modal("Pair your phone", el("div", {}, el("p", {}, "In the Android app enter this code (valid 10 minutes):"), el("h1", {}, r.code),
          el("p", { class: "muted" }, "Server address for the app: " + location.origin.replace("localhost", "<this PC's LAN IP>"))), (close) => [el("button", { onclick: close }, "Done")]);
      }) }, "Pair a phone")));
  showPlan();
};

pages.documents = async () => {
  const docs = await api("/documents");
  const file = el("input", { type: "file", accept: ".pdf,.docx,.txt,.csv,.xlsx,.ics" });
  const review = el("div");
  view().replaceChildren(el("h1", {}, "Schedule documents"),
    el("p", { class: "muted" }, "Upload a timetable, work roster, exam list or .ics file. Everything is processed on this computer. You'll review every entry before anything is added."),
    el("div", { class: "card" }, el("div", { class: "row" }, file, el("button", { onclick: run(async () => {
      if (!file.files[0]) return toast("Pick a file first.");
      const fd = new FormData(); fd.append("file", file.files[0]);
      const d = await api("/documents", { method: "POST", body: fd });
      toast(d.status === "failed" ? d.error : `Found ${d.candidates.length} entries.`);
      await showReview(d.id, review);
    }) }, "Upload"))),
    review,
    el("div", { class: "card" }, el("h2", {}, "Previous uploads"), el("div", { class: "list" }, docs.map((d) => el("div", { class: "item" },
      el("div", {}, el("div", { class: "t" }, d.name), el("small", {}, `${d.kind} · ${d.status}${d.error ? " · " + d.error : ""}`)),
      el("button", { class: "secondary", onclick: () => showReview(d.id, review) }, "Review"))))));
};

async function showReview(id, box) {
  const d = await api(`/documents/${id}`);
  const today = new Date();
  const termStart = el("input", { type: "date", value: isoDate(today) });
  const termEnd = el("input", { type: "date" });
  const rows = d.candidates.map((c) => {
    const f = { use: el("input", { type: "checkbox", checked: c.confidence !== "low" && !(c.issues || []).some((i) => /Missing|No day/.test(i)) }),
      title: el("input", { value: c.title, maxlength: 200 }),
      day: el("select", {}, el("option", { value: "" }, "—"), DAYS.map((n, i) => el("option", { value: i }, n))),
      date: el("input", { type: "date", value: c.date || "" }),
      start: el("input", { type: "time", value: c.start || "" }), end: el("input", { type: "time", value: c.end || "" }),
      category: el("select", {}, CATS.map((x) => el("option", { value: x }, x))) };
    f.day.value = c.weekday == null ? "" : String(c.weekday);
    f.category.value = CATS.includes(c.category) ? c.category : "general";
    return { c, f };
  });
  const aiButton = el("button", { class: "secondary", onclick: run(async () => {
    toast("Asking the local AI… (can take a minute)");
    await api(`/documents/${id}/interpret`, { method: "POST" });
    await showReview(id, box);
  }) }, "Interpret with local AI");

  const noteFor = (c) => el("small", { class: c.confidence === "high" ? "ok" : "warn" },
    (c.kind === "task" ? "deadline → task. " : "") + c.confidence + ((c.issues || []).length ? " — " + c.issues.join(" ") : ""));
  const header = el("tr", {}, ["Add", "Title", "Weekly on", "or Date", "Start", "End", "Category", "Notes"].map((h) => el("th", {}, h)));
  const body = rows.map(({ c, f }) => el("tr", {},
    el("td", {}, f.use), el("td", {}, f.title), el("td", {}, f.day), el("td", {}, f.date),
    el("td", {}, f.start), el("td", {}, f.end), el("td", {}, f.category), el("td", {}, noteFor(c))));
  const table = el("table", {}, el("thead", {}, header), el("tbody", {}, body));

  const importButton = el("button", { onclick: run(async () => {
    const items = rows.filter(({ f }) => f.use.checked).map(({ c, f }) => ({
      kind: c.kind, title: f.title.value,
      weekday: f.date.value ? null : (f.day.value === "" ? null : +f.day.value),
      date: f.date.value || null, start: f.start.value || null, end: f.end.value || null,
      all_day: !!c.all_day && !f.start.value,
      recurrence: f.date.value ? "none" : (f.day.value !== "" ? "weekly" : c.recurrence),
      until: c.until, category: f.category.value }));
    if (!items.length) return toast("Nothing selected.");
    const r = await api(`/documents/${id}/import`, { method: "POST",
      body: { items, term_start: termStart.value, term_end: termEnd.value || null } });
    const problems = r.errors.length ? `, ${r.errors.length} problems: ${r.errors.join("; ")}` : "";
    toast(`Added ${r.created}, skipped ${r.skipped_duplicates} duplicates${problems}.`);
  }) }, "Add selected to my schedule");

  const reviewPart = rows.length
    ? el("div", {},
        el("p", { class: "muted" }, "Weekly classes start on their first weekday on/after the term start and repeat until the term end (optional). Untick anything that's wrong."),
        el("div", { class: "row" }, el("label", {}, "Term start", termStart), el("label", {}, "Term end (optional)", termEnd)),
        table, importButton)
    : el("p", { class: "muted" }, "No entries to review.");

  box.replaceChildren(el("div", { class: "card" },
    el("h2", {}, `Review: ${d.name}`),
    d.error ? el("p", { class: "warn" }, d.error) : null,
    el("div", { class: "row" }, aiButton),
    reviewPart));
}

pages.calendars = async () => {
  const st = await api("/calendars/status");
  const g = st.google;
  const cals = g.connected ? await api("/calendars/google/calendars").catch(() => []) : [];
  const linked = new Map(g.links.map((l) => [l.calendar_id, l]));
  view().replaceChildren(el("h1", {}, "Calendars"),
    el("div", { class: "card" }, el("h2", {}, "Google Calendar"),
      !g.client_configured ? el("p", { class: "warn" }, "Google OAuth isn't set up yet — follow README › Google Calendar setup (create a “Web application” OAuth client with redirect URI http://localhost:8000/api/calendars/google/callback and save it as backend/secrets/google_client.json).") : null,
      g.connected ? el("div", {},
        el("p", { class: "ok" }, "Connected."),
        el("label", { class: "check" }, el("input", { type: "checkbox", checked: g.sync_enabled, onchange: run(async (e) => { await api("/settings", { method: "PUT", body: { google_sync_enabled: e.target.checked } }); toast("Saved."); }) }), "Two-way sync (new events go to Google; Google changes come back here)"),
        el("h3", {}, "Import from these calendars"),
        cals.map((c) => el("label", { class: "check" }, el("input", { type: "checkbox", checked: linked.get(c.id)?.import_enabled,
          onchange: run(async (e) => { await api("/calendars/google/links", { method: "PUT", body: { calendar_id: c.id, name: c.name, import_enabled: e.target.checked } }); }) }),
          `${c.name}${c.primary ? " (primary)" : ""}${linked.get(c.id)?.last_error ? " — error: " + linked.get(c.id).last_error : ""}`)),
        el("div", { class: "row" },
          el("button", { onclick: run(async () => { const r = await api("/calendars/sync", { method: "POST" }); toast(`Synced: ${r.created} new, ${r.updated} updated, ${r.cancelled} removed, ${r.pushed} sent to Google, ${r.conflicts} conflicts${r.errors.length ? ", errors: " + r.errors.join("; ") : ""}`); }) }, "Sync now"),
          el("button", { class: "danger", onclick: run(async () => { if (confirm("Disconnect Google Calendar?")) { await api("/calendars/google/disconnect", { method: "POST" }); route(); } }) }, "Disconnect")),
        g.conflicts ? el("p", { class: "warn" }, `${g.conflicts} conflict(s) — resolve them on the Events page.`) : null)
      : el("button", { disabled: !g.client_configured, onclick: run(async () => { const r = await api("/calendars/google/connect"); location.href = r.url; }) }, "Connect Google Calendar")),
    el("div", { class: "card" }, el("h2", {}, "Apple Calendar, Outlook & others"),
      el("p", { class: "muted" }, "Import their .ics export on the Documents page. To see this schedule inside Apple Calendar or Outlook, export a file or subscribe to your private feed link (read-only)."),
      el("div", { class: "row" },
        el("button", { class: "secondary", onclick: () => { location.href = "/api/calendars/export.ics"; } }, "Download .ics"),
        el("button", { class: "secondary", onclick: run(async () => { if (!confirm("Create a new private feed link? Any older link stops working.")) return; const r = await api("/calendars/feed-token", { method: "POST" });
          modal("Private calendar feed", el("div", {}, el("p", {}, r.note), el("input", { value: r.url, readonly: true })), (close) => [el("button", { onclick: close }, "Done")]); }) }, "Create feed link")),
      el("p", { class: "muted" }, "Planned next: two-way Outlook (Microsoft Graph) and iCloud (CalDAV) via the same provider interface.")));
};

pages.chat = async () => {
  const msgs = el("div", { class: "msgs" });
  const input = el("textarea", { placeholder: "e.g. Move my cybersecurity study session to 7 PM", rows: 2, maxlength: 2000 });
  const history = pages.chat.history || (pages.chat.history = []);
  const render = () => msgs.replaceChildren(...history.map((m) => m.node));
  const send = run(async () => {
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    history.push({ role: "user", content: text, node: el("div", { class: "msg user" }, text) });
    const thinking = el("div", { class: "msg bot muted" }, "Thinking…");
    msgs.append(...history.slice(-1).map((m) => m.node), thinking);
    msgs.scrollTop = msgs.scrollHeight;
    let res;
    try {
      res = await api("/chat", { method: "POST", body: { message: text, history: history.filter((m) => m.content).slice(-6).map(({ role, content }) => ({ role, content })) } });
    } finally { thinking.remove(); }
    const node = el("div", { class: "msg bot" }, res.reply,
      res.notice ? el("div", { class: "facts warn" }, res.notice) : null,
      res.proposals.map((p) => {
        const box = el("div", { class: "prop" }, el("div", {}, el("strong", {}, "Proposed: "), p.summary),
          p.conflicts.length ? el("div", { class: "warn" }, "⚠️ Overlaps: " + p.conflicts.join(", ")) : null,
          p.warnings.map((w) => el("div", { class: "warn" }, "⚠️ " + w)),
          p.wake_plan ? el("ul", { class: "steps" }, p.wake_plan.steps.map((s) => el("li", {}, s))) : null);
        const btn = el("button", { onclick: run(async () => { btn.disabled = true; const r = await api("/chat/apply", { method: "POST", body: { proposal_id: p.id } });
          box.append(el("div", { class: "ok" }, "✓ " + r.message)); if (r.wake_followup) box.append(el("div", { class: "warn" }, `⏰ Your ${r.wake_followup.current} alarm may need to move to ${r.wake_followup.recommended} — ask “what time should I wake up?”`)); }) }, "Apply");
        box.append(el("div", { class: "row" }, btn));
        return box;
      }),
      res.rejected.length ? el("div", { class: "facts" }, "Ignored invalid suggestions: " + res.rejected.join("; ")) : null,
      el("div", { class: "facts" }, `answered by: ${res.source === "ollama" ? "local AI (" + res.model + ")" : res.source === "schedule" ? "your schedule (exact)" : "built-in rules"}`));
    history.push({ role: "assistant", content: res.reply, node });
    render();
    msgs.scrollTop = msgs.scrollHeight;
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  view().replaceChildren(el("div", { class: "chat" }, el("div", { class: "card msgs-card" }, msgs),
    el("div", { class: "row" }, input, el("button", { onclick: send }, "Send"))));
  if (!history.length) history.push({ node: el("div", { class: "msg bot" }, "Hi! Ask me “What do I have today?”, “Add two hours of CollegeBot after college”, or “I have work at 10 AM tomorrow. What time should I wake up?”. I only change things after you press Apply.") });
  render();
  input.focus();
};

pages.settings = async () => {
  const [s, st] = await Promise.all([api("/settings"), refreshStatus()]);
  const f = {};
  const field = (key, label, attrs = {}) => { f[key] = el("input", { value: s[key], ...attrs }); return el("label", {}, label, f[key]); };
  const models = st && st.ollama.models.length ? st.ollama.models : [s.ollama_model];
  f.ollama_model = el("select", {}, models.map((m) => el("option", { value: m }, m)));
  f.ollama_model.value = s.ollama_model;
  const checks = {};
  const check = (key, label) => { checks[key] = el("input", { type: "checkbox", checked: s[key] }); return el("label", { class: "check" }, checks[key], label); };
  view().replaceChildren(el("h1", {}, "Settings"),
    el("div", { class: "grid g2" },
      el("div", { class: "card grid" }, el("h2", {}, "General"), field("timezone", "Time zone (IANA, e.g. Asia/Kathmandu)"),
        el("label", {}, "Local AI model (installed in Ollama)", f.ollama_model),
        st && !st.ollama.available ? el("p", { class: "warn" }, "Ollama isn't running — start the Ollama app. Chat falls back to built-in rules meanwhile.") : null,
        field("default_reminders", "Default reminders (minutes before)"),
        check("briefing_enabled", "Morning briefing"), field("briefing_time", "Briefing time", { type: "time" }),
        check("evening_review_enabled", "Evening review"), field("evening_review_time", "Review time", { type: "time" })),
      el("div", { class: "card grid" }, el("h2", {}, "Wake-up routine"),
        el("div", { class: "row" }, field("prep_minutes", "Getting ready (min)", { type: "number", min: 0, max: 240 }), field("travel_minutes", "Travel (min)", { type: "number", min: 0, max: 300 })),
        field("min_sleep_hours", "Minimum sleep (hours)", { type: "number", step: 0.5, min: 3, max: 12 }),
        el("div", { class: "row" }, field("weekday_wake", "Usual weekday wake-up", { type: "time" }), field("weekend_wake", "Usual weekend wake-up", { type: "time" })),
        el("div", { class: "row" }, field("weekday_bedtime", "Weekday bedtime", { type: "time" }), field("weekend_bedtime", "Weekend bedtime", { type: "time" })),
        el("div", { class: "row" }, field("snooze_minutes", "Snooze (min)", { type: "number", min: 1, max: 60 }), field("alarm_sound", "Alarm sound (phone)")))),
    el("button", { onclick: run(async () => {
      const body = {};
      for (const [k, input] of Object.entries(f)) body[k] = input.type === "number" ? Number(input.value) : input.value;
      for (const [k, c] of Object.entries(checks)) body[k] = c.checked;
      await api("/settings", { method: "PUT", body });
      toast("Settings saved. Reminders recalculated.");
      refreshStatus();
    }) }, "Save settings"));
};

// ---------------------------------------------------------------- router
async function route() {
  const name = (location.hash.replace(/^#\/?/, "").split("?")[0]) || "";
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === name));
  const page = pages[name] || pages[""];
  view().replaceChildren(el("p", { class: "muted" }, "Loading…"));
  try { await page(); } catch (e) { view().replaceChildren(el("p", { class: "error" }, e.message)); }
  if (/google=connected/.test(location.hash)) toast("Google Calendar connected ✓");
  if (/google=failed/.test(location.hash)) toast("Google connection failed or was cancelled.", "error");
}
window.addEventListener("hashchange", route);

(async () => {
  try { await api("/auth/me"); showShell(); refreshStatus(); route(); setInterval(refreshStatus, 60000); }
  catch (_) { showLogin(); }
})();
