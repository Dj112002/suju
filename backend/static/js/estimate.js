// Alpine.js component for the Estimator page (templates/estimate.html).
//
// Talks to these JSON endpoints (all need the login; POSTs carry the CSRF header,
// which api.send() in api.js adds):
//   GET  /api/estimate/models     models you can pick, per provider
//   GET  /api/estimates           recent saved estimates (title + numbers, never the text)
//   POST /api/estimate            idea or plan text -> low / likely / high, in credits
//
// Money comes back from the estimator as strings ("4629.63") so nothing is rounded by
// JSON; money() turns them into numbers only for display.
// Loaded by estimate.html before Alpine.js starts (see the page_scripts block in base.html).
"use strict";

// Same limit as the server (app/estimator/service.py MAX_TEXT_CHARS).
const MAX_TEXT_CHARS = 2_000_000;
// A plan file bigger than this is surely not a text plan (avoids reading huge files).
const MAX_FILE_BYTES = 8 * 1024 * 1024;

document.addEventListener("alpine:init", () => {
  Alpine.data("estimator", () => ({
    // ---- data loaded at start ----
    modelChoices: {}, // {anthropic: [{key, name, default}], openai: [...]}
    recent: [], // saved estimates
    provider: "anthropic",
    // ---- the estimate form ----
    form: { title: "", text: "", kind: "", models: [], save: true, storeText: false },
    fileName: "",
    busy: false,
    error: "",
    result: null, // the last /api/estimate answer
    savedWithText: false, // whether that answer was saved with its text

    async init() {
      try {
        this.modelChoices = await api.get("/api/estimate/models");
        this.pickDefaultModels();
        await this.loadRecent();
      } catch (err) {
        this.error = err.message;
      }
    },

    // ------------------------------------------------------------------
    // Models
    // ------------------------------------------------------------------
    get models() { return this.modelChoices[this.provider] || []; },
    get defaultModels() { return this.models.filter((m) => m.default); },
    get otherModels() { return this.models.filter((m) => !m.default); },
    pickDefaultModels() {
      this.form.models = this.defaultModels.map((m) => m.key);
    },
    changeProvider() {
      this.pickDefaultModels();
      this.result = null;
    },

    // ------------------------------------------------------------------
    // Reading a file in the browser (nothing is uploaded; the text is sent like typed text)
    // ------------------------------------------------------------------
    readFile(event) {
      const file = event.target.files[0];
      if (!file) return;
      this.error = "";
      if (file.size > MAX_FILE_BYTES) {
        this.error = `${file.name} is too big for a plan file (${Math.round(file.size / 1048576)} MB).`;
        event.target.value = "";
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        this.form.text = String(reader.result);
        this.fileName = file.name;
        // The title is left empty on purpose: the server uses the plan's first heading.
      };
      reader.onerror = () => { this.error = `Couldn't read ${file.name}.`; };
      reader.readAsText(file);
    },
    clearText() {
      this.form.text = "";
      this.fileName = "";
      if (this.$refs.file) this.$refs.file.value = "";
    },

    // ------------------------------------------------------------------
    // Estimate
    // ------------------------------------------------------------------
    get canEstimate() {
      return !this.busy && this.form.text.trim() !== ""
        && this.form.text.length <= MAX_TEXT_CHARS
        // OpenAI has no default models, so at least one must be picked.
        && (this.form.models.length > 0 || this.defaultModels.length > 0);
    },
    async runEstimate() {
      if (!this.canEstimate) return;
      this.busy = true;
      this.error = "";
      const body = {
        text: this.form.text,
        provider: this.provider,
        save: this.form.save,
        store_full_text: this.form.save && this.form.storeText,
      };
      if (this.form.title.trim()) body.title = this.form.title.trim().slice(0, 200);
      if (this.form.kind) body.kind = this.form.kind;
      if (this.form.models.length) body.models = this.form.models.slice(0, 10);
      try {
        this.result = await api.send("POST", "/api/estimate", body);
        this.savedWithText = this.result.estimate_id !== null && body.store_full_text;
        if (this.result.estimate_id !== null) await this.loadRecent();
        this.$nextTick(() => this.$refs.results?.scrollIntoView({ behavior: "smooth", block: "start" }));
      } catch (err) {
        this.error = err.message;
      } finally {
        this.busy = false;
      }
    },
    get est() { return this.result ? this.result.estimate : null; },
    get hasMix() { return Boolean(this.est && this.est.models.some((m) => m.model === "your-mix")); },
    get unitsLeft() { return this.est ? this.est.units.filter((u) => u.status !== "done").length : 0; },

    // ------------------------------------------------------------------
    // Recent saved estimates
    // ------------------------------------------------------------------
    async loadRecent() {
      this.recent = await api.get("/api/estimates?limit=10");
    },

    // ------------------------------------------------------------------
    // Formatting
    // ------------------------------------------------------------------
    money(x, digits) { return fmt.usd(x === null || x === undefined ? null : Number(x), digits); },
    when(iso) {
      return new Date(iso).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    },
  }));
});

