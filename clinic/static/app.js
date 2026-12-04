"use strict";

/* ------------------------------------------------------------ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const pad = (n) => String(n).padStart(2, "0");
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseYmd = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const startOfWeek = (d) => addDays(d, -((d.getDay() + 6) % 7)); // Monday first
const timeOf = (iso) => iso.slice(11, 16);
const dateOf = (iso) => iso.slice(0, 10);
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtLong = (d) => d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const fmtWhen = (iso) => `${fmtLong(parseYmd(dateOf(iso)))} at ${timeOf(iso)}`;

const state = {
  token: localStorage.getItem("token"),
  user: null,
  view: "week",
  cursor: new Date(),
  doctors: [],
  doctorId: null,
  slots: [],
  appts: [],
  events: [],
  tab: "calendar",
  rules: [],
};

/* --------------------------------------------------------------- api */
async function api(path, { method = "GET", body } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers.Authorization = "Bearer " + state.token;
  const res = await fetch("/api" + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) {
    if (res.status === 401 && state.token) logout();
    throw new Error((data && data.error) || res.statusText || "Request failed");
  }
  return data;
}

let toastTimer;
function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
}
const guard = (fn) => async (...args) => { try { await fn(...args); } catch (e) { toast(e.message, true); } };

function openDialog(html, buttons) {
  $("#dlgBody").innerHTML = html;
  const box = $("#dlgActions");
  box.innerHTML = "";
  buttons.forEach((b) => {
    const btn = document.createElement("button");
    btn.className = "btn " + (b.cls || "");
    btn.textContent = b.label;
    btn.addEventListener("click", guard(async () => {
      if (b.onClick) await b.onClick();
      $("#dlg").close();
    }));
    box.appendChild(btn);
  });
  $("#dlg").showModal();
}

/* -------------------------------------------------------------- auth */
function showAuth() {
  $("#authView").classList.remove("hidden");
  $("#appView").classList.add("hidden");
  $("#userBox").classList.add("hidden");
}

function logout() {
  localStorage.removeItem("token");
  state.token = null;
  state.user = null;
  showAuth();
}

async function onAuthSuccess(data) {
  state.token = data.token;
  localStorage.setItem("token", data.token);
  await startApp(data.user);
}

document.querySelectorAll("[data-auth]").forEach((btn) =>
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-auth]").forEach((b) => b.classList.toggle("active", b === btn));
    $("#loginForm").classList.toggle("hidden", btn.dataset.auth !== "login");
    $("#registerForm").classList.toggle("hidden", btn.dataset.auth !== "register");
  }));

$("#loginForm").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  await onAuthSuccess(await api("/auth/login", { method: "POST", body: f }));
}));

$("#registerForm").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  await onAuthSuccess(await api("/auth/register", { method: "POST", body: f }));
}));

$("#logoutBtn").addEventListener("click", logout);

/* ------------------------------------------------------ app start-up */
async function startApp(user) {
  state.user = user;
  $("#authView").classList.add("hidden");
  $("#appView").classList.remove("hidden");
  $("#userBox").classList.remove("hidden");
  $("#userLabel").textContent = `${user.name} (${user.role})`;

  const { doctors } = await api("/doctors");
  state.doctors = doctors;
  state.doctorId = doctors.length ? doctors[0].id : null;

  const isDoctor = user.role === "doctor";
  $("#doctorPicker").classList.toggle("hidden", isDoctor);
  $("#doctorSelect").innerHTML = doctors
    .map((d) => `<option value="${d.id}">Dr. ${esc(d.name)}${d.specialty ? " – " + esc(d.specialty) : ""}</option>`).join("");

  $("#legend").innerHTML = user.role === "patient"
    ? `<span><i class="dot available"></i>Available slot (click to book)</span><span><i class="dot mine"></i>Your appointment</span>`
    : `<span><i class="dot available"></i>Available</span><span><i class="dot booked"></i>Booked</span>`;

  const tabs = [["calendar", "Calendar"], ["appointments", user.role === "patient" ? "My appointments" : "Appointments"]];
  if (user.role !== "patient") tabs.push(["availability", "Working hours"]);
  if (user.role === "admin") tabs.push(["admin", "Admin"]);
  $("#mainTabs").innerHTML = tabs
    .map(([id, label]) => `<button class="tab" data-tab="${id}">${label}</button>`).join("");
  switchTab("calendar");
}

$("#mainTabs").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-tab]");
  if (btn) switchTab(btn.dataset.tab);
});

const switchTab = guard(async (tab) => {
  state.tab = tab;
  document.querySelectorAll("#mainTabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("hidden", p.id !== "panel-" + tab));
  if (tab === "calendar") await refreshCalendar();
  if (tab === "appointments") await renderAppointments();
  if (tab === "availability") await loadAvailability();
  if (tab === "admin") await renderAdmin();
});

/* ---------------------------------------------------------- calendar */
function currentRange() {
  const c = state.cursor;
  if (state.view === "day") return [c, c];
  if (state.view === "week") { const s = startOfWeek(c); return [s, addDays(s, 6)]; }
  const first = new Date(c.getFullYear(), c.getMonth(), 1);
  const last = new Date(c.getFullYear(), c.getMonth() + 1, 0);
  return [startOfWeek(first), addDays(startOfWeek(last), 6)];
}

function calTitle() {
  const c = state.cursor;
  if (state.view === "day") return fmtLong(c);
  if (state.view === "month") return c.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const [s, e] = currentRange();
  const short = (d) => d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return `${short(s)} – ${short(e)} ${e.getFullYear()}`;
}

const refreshCalendar = guard(async () => {
  if (!state.user) return;
  const [s, e] = currentRange();
  const qs = `start=${ymd(s)}&end=${ymd(e)}`;
  const isDoctor = state.user.role === "doctor";
  const [appts, slots] = await Promise.all([
    api("/appointments"),
    isDoctor ? api(`/slots?${qs}`)
      : state.doctorId ? api(`/slots?doctor_id=${state.doctorId}&${qs}`) : Promise.resolve({ slots: [] }),
  ]);
  state.appts = appts.appointments;
  state.slots = slots.slots;

  const events = state.slots.map((s) => ({ dt: s.datetime, kind: s.status, slot: s }));
  if (state.user.role === "patient") {
    state.appts
      .filter((a) => a.status === "upcoming" && dateOf(a.datetime) >= ymd(currentRange()[0]) && dateOf(a.datetime) <= ymd(currentRange()[1]))
      .forEach((a) => events.push({ dt: a.datetime, kind: "mine", appt: a }));
  }
  events.sort((a, b) => a.dt.localeCompare(b.dt));
  state.events = events;
  renderCalendar();
});

function chipHtml(ev, idx, detailed) {
  let label = "";
  if (ev.kind === "available") label = state.user.role === "patient" ? "Free" : "Available";
  if (ev.kind === "booked") label = esc(ev.slot.patient_name);
  if (ev.kind === "mine") label = `Dr. ${esc(ev.appt.doctor_name)}`;
  const extra = detailed && ev.kind === "available" && state.user.role === "patient" ? " – click to book" : "";
  return `<button class="chip ${ev.kind}" data-idx="${idx}"><strong>${timeOf(ev.dt)}</strong> <small>${label}${extra}</small></button>`;
}

function renderCalendar() {
  $("#calTitle").textContent = calTitle();
  document.querySelectorAll("#viewToggle button").forEach((b) => b.classList.toggle("active", b.dataset.view === state.view));
  const box = $("#calendar");
  const today = ymd(new Date());
  const byDate = {};
  state.events.forEach((ev, idx) => { (byDate[dateOf(ev.dt)] ||= []).push({ ev, idx }); });

  if (state.view === "day") {
    const items = byDate[ymd(state.cursor)] || [];
    box.innerHTML = `<div class="day-list">${items.length
      ? items.map(({ ev, idx }) => chipHtml(ev, idx, true)).join("")
      : '<div class="empty">No slots on this day.</div>'}</div>`;
  } else if (state.view === "week") {
    const start = startOfWeek(state.cursor);
    let html = '<div class="week-grid">';
    for (let i = 0; i < 7; i++) {
      const d = addDays(start, i), key = ymd(d), items = byDate[key] || [];
      html += `<div class="day-col"><div class="day-head ${key === today ? "today" : ""}">${WEEKDAYS[i].slice(0, 3)} ${d.getDate()}</div>
        <div class="day-body">${items.length ? items.map(({ ev, idx }) => chipHtml(ev, idx, false)).join("") : '<div class="empty">–</div>'}</div></div>`;
    }
    box.innerHTML = html + "</div>";
  } else {
    const [s, e] = currentRange();
    let html = '<div class="month-grid">' + WEEKDAYS.map((w) => `<div class="month-head">${w.slice(0, 3)}</div>`).join("");
    for (let d = s; d <= e; d = addDays(d, 1)) {
      const key = ymd(d), items = byDate[key] || [];
      const n = (k) => items.filter(({ ev }) => ev.kind === k).length;
      const pills = ["available", "booked", "mine"].map((k) => {
        const c = n(k);
        const text = k === "available" ? `${c} free` : k === "booked" ? `${c} booked` : `${c} yours`;
        return c ? `<span class="pill ${k}">${text}</span>` : "";
      }).join("");
      html += `<div class="month-cell ${d.getMonth() !== state.cursor.getMonth() ? "other" : ""} ${key === today ? "today" : ""}" data-date="${key}">
        <span class="num">${d.getDate()}</span>${pills}</div>`;
    }
    box.innerHTML = html + "</div>";
  }
}

$("#calendar").addEventListener("click", (e) => {
  const cell = e.target.closest("[data-date]");
  if (cell) {
    state.cursor = parseYmd(cell.dataset.date);
    state.view = "day";
    refreshCalendar();
    return;
  }
  const chip = e.target.closest("[data-idx]");
  if (chip) onEventClick(state.events[Number(chip.dataset.idx)]);
});

function doctorName() {
  const d = state.doctors.find((x) => x.id === state.doctorId);
  return d ? d.name : "";
}

function onEventClick(ev) {
  const role = state.user.role;
  if (ev.kind === "available" && role === "patient") {
    openDialog(`<h3>Book appointment</h3><p>Dr. ${esc(doctorName())}<br><strong>${esc(fmtWhen(ev.dt))}</strong> (30 min)</p>
      <p class="hint">Reminders are sent by SMS/email 24 hours before. You can cancel up to 6 hours before.</p>`, [
      { label: "Close" },
      { label: "Confirm booking", cls: "primary", onClick: async () => {
        await api("/appointments", { method: "POST", body: { doctor_id: state.doctorId, datetime: ev.dt } });
        toast("Appointment booked!");
        await refreshCalendar();
      } },
    ]);
  } else if (ev.kind === "mine") {
    askCancel(ev.appt);
  } else if (ev.kind === "booked") {
    askCancel({
      id: ev.slot.appointment_id, datetime: ev.dt, patient_name: ev.slot.patient_name,
      doctor_name: doctorName() || state.user.name, phone: ev.slot.patient_phone,
    });
  }
}

function askCancel(appt) {
  const role = state.user.role;
  const who = role === "patient" ? `Dr. ${esc(appt.doctor_name)}` : `Patient: ${esc(appt.patient_name)}${appt.phone ? " · " + esc(appt.phone) : ""}`;
  openDialog(`<h3>Appointment</h3><p>${who}<br><strong>${esc(fmtWhen(appt.datetime))}</strong></p>
    <label>Reason for cancelling (optional)<textarea id="cancelReason" rows="2" maxlength="500"></textarea></label>
    <p class="hint">${role === "admin" ? "Admins can cancel at any time." : "Cancellation is only allowed at least 6 hours before the appointment."}</p>`, [
    { label: "Close" },
    { label: "Cancel appointment", cls: "danger", onClick: async () => {
      await api(`/appointments/${appt.id}`, { method: "DELETE", body: { reason: $("#cancelReason").value } });
      toast("Appointment cancelled.");
      if (state.tab === "appointments") await renderAppointments(); else await refreshCalendar();
    } },
  ]);
}

$("#doctorSelect").addEventListener("change", (e) => { state.doctorId = Number(e.target.value); refreshCalendar(); });
$("#todayBtn").addEventListener("click", () => { state.cursor = new Date(); refreshCalendar(); });
$("#viewToggle").addEventListener("click", (e) => {
  const b = e.target.closest("[data-view]");
  if (b) { state.view = b.dataset.view; refreshCalendar(); }
});

function shift(dir) {
  const c = state.cursor;
  if (state.view === "day") state.cursor = addDays(c, dir);
  else if (state.view === "week") state.cursor = addDays(c, 7 * dir);
  else state.cursor = new Date(c.getFullYear(), c.getMonth() + dir, 1);
  refreshCalendar();
}
$("#prevBtn").addEventListener("click", () => shift(-1));
$("#nextBtn").addEventListener("click", () => shift(1));

/* ------------------------------------------------------ appointments */
function table(headers, rows) {
  if (!rows.length) return '<p class="empty">Nothing here yet.</p>';
  return `<table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows
    .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

const renderAppointments = guard(async () => {
  const { appointments } = await api("/appointments");
  const role = state.user.role;
  const upcoming = appointments.filter((a) => a.status === "upcoming");
  const past = appointments.filter((a) => a.status === "past").reverse();

  const heads = role === "patient" ? ["When", "Doctor", "Status", ""]
    : role === "doctor" ? ["When", "Patient", "Status", ""]
    : ["When", "Patient", "Doctor", "Status", ""];

  const row = (a) => {
    const people = role === "patient" ? [`Dr. ${esc(a.doctor_name)}`]
      : role === "doctor" ? [esc(a.patient_name)]
      : [esc(a.patient_name), `Dr. ${esc(a.doctor_name)}`];
    const action = a.cancellable
      ? `<button class="btn danger" data-cancel="${a.id}">Cancel</button>`
      : a.status === "upcoming" ? '<span class="hint">Less than 6h away – cannot cancel</span>' : "";
    return [esc(fmtWhen(a.datetime)), ...people, `<span class="badge ${a.status}">${a.status}</span>`, action];
  };

  $("#apptList").innerHTML = `<h2>Upcoming</h2>${table(heads, upcoming.map(row))}
    <h2 style="margin-top:20px">Past</h2>${table(heads, past.map(row))}`;
});

$("#apptList").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-cancel]");
  if (!btn) return;
  api("/appointments").then(({ appointments }) => {
    const a = appointments.find((x) => x.id === Number(btn.dataset.cancel));
    if (a) askCancel(a);
  }).catch((err) => toast(err.message, true));
});

/* ------------------------------------------------------ availability */
const loadAvailability = guard(async () => {
  const isAdmin = state.user.role === "admin";
  $("#availDoctorPicker").classList.toggle("hidden", !isAdmin);
  if (isAdmin) {
    const sel = $("#availDoctorSelect");
    const keep = sel.value;
    sel.innerHTML = state.doctors.map((d) => `<option value="${d.id}">Dr. ${esc(d.name)}</option>`).join("");
    if (keep) sel.value = keep;
  }
  const q = isAdmin ? `?doctor_id=${$("#availDoctorSelect").value}` : "";
  if (isAdmin && !$("#availDoctorSelect").value) { state.rules = []; renderRules(); return; }
  state.rules = (await api("/availability" + q)).rules;
  renderRules();
});

function renderRules() {
  $("#availRules").innerHTML = state.rules.length ? state.rules.map((r, i) => `
    <div class="rule-row" data-i="${i}">
      <select data-f="weekday">${WEEKDAYS.map((w, n) => `<option value="${n}" ${n === Number(r.weekday) ? "selected" : ""}>${w}</option>`).join("")}</select>
      <input type="time" data-f="start_time" value="${esc(r.start_time)}">
      <span>to</span>
      <input type="time" data-f="end_time" value="${esc(r.end_time)}">
      <button class="btn" data-remove="${i}">Remove</button>
    </div>`).join("") : '<p class="empty">No working windows – no slots will be offered.</p>';
}

$("#availRules").addEventListener("input", (e) => {
  const row = e.target.closest("[data-i]");
  if (row && e.target.dataset.f) state.rules[Number(row.dataset.i)][e.target.dataset.f] = e.target.value;
});
$("#availRules").addEventListener("click", (e) => {
  const b = e.target.closest("[data-remove]");
  if (b) { state.rules.splice(Number(b.dataset.remove), 1); renderRules(); }
});
$("#addRuleBtn").addEventListener("click", () => { state.rules.push({ weekday: 0, start_time: "09:00", end_time: "13:00" }); renderRules(); });
$("#availDoctorSelect").addEventListener("change", loadAvailability);
$("#saveAvailBtn").addEventListener("click", guard(async () => {
  const body = { rules: state.rules.map((r) => ({ weekday: Number(r.weekday), start_time: r.start_time, end_time: r.end_time })) };
  if (state.user.role === "admin") body.doctor_id = Number($("#availDoctorSelect").value);
  await api("/availability", { method: "PUT", body });
  toast("Working hours saved.");
}));

/* -------------------------------------------------------------- admin */
const renderAdmin = guard(async () => {
  const [logs, notifs, users] = await Promise.all([
    api("/admin/cancellations"), api("/admin/notifications"), api("/admin/users"),
  ]);
  $("#adminLogs").innerHTML = table(
    ["Cancelled at", "Appointment", "Patient", "Doctor", "By", "Hours before", "Reason"],
    logs.logs.map((l) => [esc(l.cancelled_at), esc(l.appointment_datetime.replace("T", " ")), esc(l.patient_name),
      "Dr. " + esc(l.doctor_name), `${esc(l.cancelled_by_name)} (${esc(l.cancelled_by_role)})`, l.hours_before, esc(l.reason || "–")]));
  $("#adminNotifs").innerHTML = table(
    ["Time", "Channel", "To", "Status", "Message"],
    notifs.notifications.map((n) => [esc(n.created_at), esc(n.channel), esc(n.recipient),
      `<span class="badge ${esc(n.status)}">${esc(n.status)}</span>`, esc(n.message)]));
  $("#adminUsers").innerHTML = table(
    ["Name", "Email", "Role", "Specialty"],
    users.users.map((u) => [esc(u.name), esc(u.email), esc(u.role), esc(u.specialty || "–")]));
});

$("#doctorForm").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  await api("/admin/doctors", { method: "POST", body: f });
  e.target.reset();
  toast("Doctor added with default Mon–Fri working hours.");
  state.doctors = (await api("/doctors")).doctors;
  $("#doctorSelect").innerHTML = state.doctors.map((d) => `<option value="${d.id}">Dr. ${esc(d.name)}${d.specialty ? " – " + esc(d.specialty) : ""}</option>`).join("");
  await renderAdmin();
}));

/* ---------------------------------------------------------------- boot */
(async function boot() {
  if (!state.token) return showAuth();
  try {
    const { user } = await api("/me");
    await startApp(user);
  } catch (_) {
    logout();
  }
})();
