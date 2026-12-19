// Alpine.js components for the dashboard pages.
//
// Each page's root element has x-data="overview" (or events / budget / settings).
// Alpine calls init() once, and re-renders the HTML whenever a property changes,
// a bit like a Jinja template that keeps re-rendering itself in the browser.
"use strict";

// ---------------------------------------------------------------------------
// Daily spend chart (one series -> one colour, no legend; hover/focus tooltip;
// a table view of the same numbers sits next to it in the template).
// Built with DOM calls and textContent, never innerHTML.
// ---------------------------------------------------------------------------
function drawDailyChart(svg, tooltip, daily) {
  const NS = "http://www.w3.org/2000/svg";
  const W = 960, H = 260, left = 64, right = 8, top = 24, bottom = 28;
  const plotW = W - left - right, plotH = H - top - bottom;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  while (svg.firstChild) svg.removeChild(svg.firstChild);

  const el = (name, attrs, parent = svg) => {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    parent.appendChild(node);
    return node;
  };
  const text = (x, y, value, cls, anchor = "end") => {
    const t = el("text", { x, y, class: cls, "text-anchor": anchor });
    t.textContent = value;
    return t;
  };

  const max = Math.max(...daily.map((d) => d.cost_usd), 0);
  // Round tick steps (1, 2 or 5 x 10^n) so every axis label is exact.
  const step = niceStep((max || 1) / 4);
  const ticks = Math.max(1, Math.ceil(max / step - 1e-9));
  const niceMax = step * ticks;
  const decimals = Math.max(0, -Math.floor(Math.log10(step)));
  const y = (v) => top + plotH - (v / niceMax) * plotH;

  // Gridlines (hairline, recessive) + y-axis labels.
  for (let i = 0; i <= ticks; i++) {
    const v = step * i;
    el("line", { x1: left, x2: W - right, y1: y(v), y2: y(v), class: "viz-grid" });
    text(left - 8, y(v) + 4, fmt.usd(v, decimals), "viz-tick");
  }

  const slot = plotW / daily.length;
  const barW = Math.min(24, slot - 2); // <= 24px, 2px+ gap between bars
  const maxIndex = daily.findIndex((d) => d.cost_usd === max && max > 0);

  daily.forEach((d, i) => {
    const cx = left + slot * i + slot / 2;
    const h = Math.max(0, top + plotH - y(d.cost_usd));
    if (h > 0) {
      // Column: 4px rounded top (data end), square at the baseline.
      const r = Math.min(4, h, barW / 2);
      const x0 = cx - barW / 2, x1 = cx + barW / 2, yb = top + plotH, yt = yb - h;
      el("path", {
        class: "viz-bar",
        d: `M${x0},${yb} V${yt + r} Q${x0},${yt} ${x0 + r},${yt} H${x1 - r} Q${x1},${yt} ${x1},${yt + r} V${yb} Z`,
      });
    }
    // x labels: every other day, plus the last one (today).
    if (i % 2 === daily.length % 2 || i === daily.length - 1) {
      text(cx, H - 8, fmt.day(d.day), "viz-tick", "middle");
    }
    // Label only the highest day (never a number on every bar).
    if (i === maxIndex) text(cx, y(d.cost_usd) - 6, fmt.usd(d.cost_usd, 2), "viz-label", "middle");

    // Hit target: the whole column slot, bigger than the bar. Mouse + keyboard.
    const hit = el("rect", {
      x: left + slot * i, y: top, width: slot, height: plotH,
      class: "viz-hit", tabindex: "0", role: "img",
      "aria-label": `${fmt.day(d.day)}: ${fmt.usd(d.cost_usd, 2)}`,
    });
    const show = () => {
      tooltip.replaceChildren();
      const strong = document.createElement("strong");
      strong.textContent = fmt.usd(d.cost_usd, d.cost_usd < 1 ? 4 : 2);
      const span = document.createElement("span");
      span.textContent = ` ${fmt.day(d.day)}`;
      tooltip.append(strong, span);
      const box = svg.getBoundingClientRect();
      tooltip.style.left = `${((cx / W) * box.width).toFixed(0)}px`;
      tooltip.style.top = `${((y(d.cost_usd) / H) * box.height - 8).toFixed(0)}px`;
      tooltip.hidden = false;
    };
    const hide = () => { tooltip.hidden = true; };
    hit.addEventListener("pointerenter", show);
    hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("blur", hide);
  });

  // Baseline.
  el("line", { x1: left, x2: W - right, y1: top + plotH, y2: top + plotH, class: "viz-axis" });
}

function niceStep(v) {
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 5, 10]) if (v <= m * p + 1e-12) return m * p;
  return 10 * p;
}

function meterClass(fraction) {
  // Same thresholds as SuJu's mood (config/pet.yaml defaults): >40 % ok, 10-40 % low, <10 % critical.
  if (fraction === null || fraction === undefined) return "meter-none";
  if (fraction < 0.1) return "meter-critical";
  if (fraction <= 0.4) return "meter-warning";
  return "meter-ok";
}

document.addEventListener("alpine:init", () => {
  // -------------------------------------------------------------------------
  // Overview
  // -------------------------------------------------------------------------
  Alpine.data("overview", () => ({
    s: null,
    error: "",
    showTable: false,
    flash: "",
    stream: null,
    reloadTimer: null,

    async init() {
      await this.load();
      this.stream = api.live({
        usage: (e) => {
          if (e.cost_usd !== null) this.say(`that one was ${fmt.usd(e.cost_usd)} (${e.event.model})`);
          this.reloadSoon();
        },
        mood: () => this.reloadSoon(),
        refresh: () => this.reloadSoon(),
      });
    },
    async load() {
      try {
        this.s = await api.get("/api/summary");
        this.error = "";
        this.$nextTick(() => drawDailyChart(this.$refs.chart, this.$refs.tip, this.s.daily));
      } catch (err) {
        this.error = err.message;
      }
    },
    reloadSoon() {
      clearTimeout(this.reloadTimer);
      this.reloadTimer = setTimeout(() => this.load(), 500);
    },
    say(message) {
      this.flash = message;
      setTimeout(() => { if (this.flash === message) this.flash = ""; }, 6000);
    },
    meterClass,
  }));

  // -------------------------------------------------------------------------
  // Per-prompt table
  // -------------------------------------------------------------------------
  Alpine.data("events", () => ({
    page: null,
    error: "",
    filters: { provider: "", model: "", since: "" },
    pageNo: 1,
    pageSize: 50,
    stream: null,

    async init() {
      await this.load();
      this.stream = api.live({ usage: () => { if (this.pageNo === 1) this.load(); } });
    },
    async load() {
      const q = new URLSearchParams({ page: this.pageNo, page_size: this.pageSize });
      if (this.filters.provider) q.set("provider", this.filters.provider);
      if (this.filters.model) q.set("model", this.filters.model.trim());
      if (this.filters.since) q.set("since", new Date(this.filters.since + "T00:00:00").toISOString());
      try {
        this.page = await api.get(`/api/events?${q}`);
        this.error = "";
      } catch (err) {
        this.error = err.message;
      }
    },
    go(n) { this.pageNo = n; this.load(); },
    apply() { this.pageNo = 1; this.load(); },
  }));

  // -------------------------------------------------------------------------
  // Budget: credits
  // -------------------------------------------------------------------------
  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };
  const emptyCredit = () => ({ id: null, provider: "anthropic", amount_usd: "", paid_total_usd: "", added_on: today(), note: "" });
  const numOrNull = (v) => (v === "" || v === null || v === undefined ? null : Number(v));

  Alpine.data("budget", () => ({
    b: null,
    credits: [],
    form: emptyCredit(),
    bal: { provider: "anthropic", amount: "" },
    error: "",
    message: "",

    async init() { await this.load(); },
    async load() {
      try {
        [this.b, this.credits] = await Promise.all([api.get("/api/budget"), api.get("/api/credits")]);
        this.error = "";
      } catch (err) {
        this.error = err.message;
      }
    },
    edit(c) {
      this.form = { ...c, paid_total_usd: c.paid_total_usd ?? "", note: c.note ?? "" };
      this.$refs.creditForm.scrollIntoView({ behavior: "smooth" });
    },
    cancel() { this.form = emptyCredit(); },
    // "My balance is $X": SuJu adds one adjustment entry so $ left matches the billing page.
    async setBalance() {
      try {
        const r = await api.send("POST", "/api/credits/balance", {
          provider: this.bal.provider,
          balance_usd: Number(this.bal.amount),
        });
        this.message = r.adjustment
          ? `Done: ${fmt.usd(r.usd_left, 2)} left (added ${fmt.usd(r.adjustment.amount_usd, 2)}).`
          : `Already matching: ${fmt.usd(r.usd_left, 2)} left.`;
        this.error = "";
        this.bal.amount = "";
        await this.load();
      } catch (err) {
        this.error = err.message;
        this.message = "";
      }
    },
    async saveCredit() {
      const body = {
        provider: this.form.provider,
        amount_usd: Number(this.form.amount_usd),
        paid_total_usd: numOrNull(this.form.paid_total_usd),
        added_on: this.form.added_on || null,
        note: this.form.note || null,
      };
      try {
        if (this.form.id) await api.send("PUT", `/api/credits/${this.form.id}`, body);
        else await api.send("POST", "/api/credits", body);
        this.message = this.form.id ? "Credit updated." : "Credit added.";
        this.form = emptyCredit();
        await this.load();
      } catch (err) {
        this.error = err.message;
      }
    },
    async remove(c) {
      if (!confirm(`Delete the ${fmt.usd(c.amount_usd, 2)} credit from ${c.added_on}?`)) return;
      try {
        await api.send("DELETE", `/api/credits/${c.id}`);
        await this.load();
      } catch (err) {
        this.error = err.message;
      }
    },
    meterClass,
  }));

  // -------------------------------------------------------------------------
  // Settings: SuJu's colours (with live preview), mode, quiet hours, messages
  // -------------------------------------------------------------------------
  // Settings -> Change password (POST /api/auth/password).
  Alpine.data("changePassword", () => ({
    current: "",
    next: "",
    again: "",
    busy: false,
    error: "",
    message: "",
    async submit() {
      this.error = "";
      this.message = "";
      if (this.next !== this.again) { this.error = "The two new passwords are different."; return; }
      if (this.next.length < 8) { this.error = "The new password needs at least 8 characters."; return; }
      this.busy = true;
      try {
        await api.send("POST", "/api/auth/password", { current_password: this.current, new_password: this.next });
        this.message = "Password changed.";
        this.current = this.next = this.again = "";
      } catch (err) {
        this.error = err.message;
      } finally {
        this.busy = false;
      }
    },
  }));

  // Settings -> Password reset email (your Gmail + app password, kept in the Keychain).
  Alpine.data("resetEmail", () => ({
    configured: false,
    address: "",
    form: { address: "", app_password: "" },
    busy: false,
    error: "",
    message: "",
    async init() {
      try {
        const r = await api.get("/api/auth/reset-email");
        this.configured = r.configured;
        this.address = r.address || "";
        this.form.address = this.address;
      } catch (err) {
        this.error = err.message;
      }
    },
    async run(work, done) {
      this.busy = true;
      this.error = "";
      this.message = "";
      try {
        await work();
        this.message = done;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.busy = false;
      }
    },
    save() {
      return this.run(async () => {
        const r = await api.send("PUT", "/api/auth/reset-email", this.form);
        this.configured = r.configured;
        this.address = r.address;
        this.form.app_password = "";
      }, "Saved. Try \"Send test email\".");
    },
    test() {
      return this.run(() => api.send("POST", "/api/auth/reset-email/test"), `Test email sent to ${this.address}.`);
    },
    remove() {
      return this.run(async () => {
        await api.send("DELETE", "/api/auth/reset-email");
        this.configured = false;
        this.address = "";
      }, "Removed from the Keychain.");
    },
  }));

  Alpine.data("settings", () => ({
    s: null,
    presets: null,
    error: "",
    message: "",
    // Plain #RRGGBB values for the colour pickers.
    pick: { fur: "#a7b4cb", shade: "#5d6b8c", eye: "#5c8fd6" },

    async init() {
      try {
        [this.s, this.presets] = await Promise.all([api.get("/api/settings"), api.get("/api/settings/presets")]);
        this.s.quiet_hours.start = this.s.quiet_hours.start.slice(0, 5);
        this.s.quiet_hours.end = this.s.quiet_hours.end.slice(0, 5);
        this.pick = { fur: fmt.argbToRgb(this.s.colors.furColor), shade: fmt.argbToRgb(this.s.colors.furShade), eye: fmt.argbToRgb(this.s.colors.eyeColor) };
      } catch (err) {
        this.error = err.message;
      }
    },
    // The colours shown in the preview right now (before saving).
    get preview() {
      if (!this.s || !this.presets) return { fur: "transparent", shade: "transparent", eye: "transparent" };
      const coat = this.presets.coats.find((c) => c.id === this.s.coat);
      const eyes = this.presets.eyes.find((e) => e.id === this.s.eyes);
      return {
        fur: coat ? fmt.argb(coat.furColor) : this.pick.fur,
        shade: coat ? fmt.argb(coat.furShade) : this.pick.shade,
        eye: eyes ? fmt.argb(eyes.eyeColor) : this.pick.eye,
      };
    },
    // The Show/Hide switch saves at once; the desktop app follows within a few seconds.
    async saveVisible() {
      try {
        const r = await api.send("PUT", "/api/settings", { visible: this.s.visible });
        this.s.visible = r.visible;
        this.message = r.visible ? "SuJu will appear in a few seconds." : "SuJu will wave bye in a few seconds.";
        this.error = "";
      } catch (err) {
        this.s.visible = !this.s.visible; // put the switch back
        this.error = err.message;
        this.message = "";
      }
    },
    async save() {
      const s = this.s;
      const body = {
        mode: s.mode,
        coat: s.coat,
        eyes: s.eyes,
        quiet_hours: s.quiet_hours,
        message_categories: s.message_categories,
        wander: s.wander,
      };
      if (s.coat === "custom") {
        body.custom_fur_color = fmt.rgbToArgb(this.pick.fur);
        body.custom_fur_shade = fmt.rgbToArgb(this.pick.shade, "B3"); // shading is see-through
      }
      if (s.eyes === "custom") body.custom_eye_color = fmt.rgbToArgb(this.pick.eye);
      try {
        this.s = await api.send("PUT", "/api/settings", body);
        this.s.quiet_hours.start = this.s.quiet_hours.start.slice(0, 5);
        this.s.quiet_hours.end = this.s.quiet_hours.end.slice(0, 5);
        this.message = "Saved.";
        this.error = "";
      } catch (err) {
        this.error = err.message;
        this.message = "";
      }
    },
    label(category) {
      const words = category.replaceAll("_", " ");
      return words[0].toUpperCase() + words.slice(1);
    },
  }));
});
