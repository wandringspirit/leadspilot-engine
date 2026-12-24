/* "Bold" design: everything that moves. No libraries; every effect checks reduced motion. */
(() => {
  const ES = (document.documentElement.lang || "").toLowerCase().startsWith("es");   // the Spanish page (es/)
  const root = document.documentElement;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const finePointer = matchMedia("(hover: hover) and (pointer: fine)").matches;

  window.siteReady = true;
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.add("is-ready")));
  setTimeout(() => root.classList.add("is-ready"), 600);

  /* ---- preview countdown ---- */
  const timer = $("[data-ends]");
  if (timer) {
    const ends = new Date(timer.dataset.ends).getTime();
    const units = Object.fromEntries($$("[data-u]", timer).map((el) => [el.dataset.u, el]));
    const pad = (n) => String(n).padStart(2, "0");
    const tick = () => {
      let left = Math.max(0, Math.floor((ends - Date.now()) / 1000));
      if (!left) {
        timer.closest(".pv").classList.add("is-over");
        $(".pv-long").textContent = ES ? "Esta vista previa terminó." : "This preview has ended.";
        $(".pv-short").textContent = ES ? "Terminó" : "Ended";
        return;
      }
      units.d.textContent = Math.floor(left / 86400);
      units.h.textContent = pad(Math.floor((left % 86400) / 3600));
      units.m.textContent = pad(Math.floor((left % 3600) / 60));
      units.s.textContent = pad(left % 60);
      setTimeout(tick, 1000 - (Date.now() % 1000));
    };
    tick();
  }

  /* ---- header glass, scroll progress, mobile call bar ---- */
  const top = $("[data-top]");
  const progress = $("[data-progress]");
  const mbar = $("[data-mbar]");
  const hero = $("[data-hero]");
  let ticking = false;
  const onScroll = () => {
    const y = scrollY;
    top.classList.toggle("is-scrolled", y > 30);
    const max = document.body.scrollHeight - innerHeight;
    progress.style.transform = `scaleX(${max > 0 ? y / max : 0})`;
    if (mbar) mbar.classList.toggle("is-on", y > hero.offsetHeight * 0.6);
    steps();
    parallax();
    ticking = false;
  };
  addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });

  /* ---- mobile menu ---- */
  const burger = $("[data-burger]");
  const menu = $("[data-menu]");
  const setMenu = (open) => {
    burger.setAttribute("aria-expanded", String(open));
    menu.hidden = !open;
    document.body.style.overflow = open ? "hidden" : "";
    top.classList.toggle("is-scrolled", open || scrollY > 30);
  };
  burger.addEventListener("click", () => setMenu(burger.getAttribute("aria-expanded") !== "true"));
  menu.addEventListener("click", (e) => { if (e.target.closest("a")) setMenu(false); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) { setMenu(false); burger.focus(); } });

  /* ---- reveal on scroll + count-ups ---- */
  const countUp = (el) => {
    const end = parseFloat(el.dataset.count);
    const dec = parseInt(el.dataset.decimals || "0", 10);
    if (calm) { el.textContent = end.toFixed(dec); return; }
    const t0 = performance.now();
    const dur = 1600;
    const step = (now) => {
      const p = Math.min(1, (now - t0) / dur);
      const eased = 1 - Math.pow(2, -10 * p);
      el.textContent = (end * (p === 1 ? 1 : eased)).toFixed(dec);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };
  const seen = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      e.target.classList.add("is-in");
      $$("[data-count]", e.target).forEach(countUp);
      if (e.target.matches("[data-count]")) countUp(e.target);
      seen.unobserve(e.target);
    }
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });
  $$("[data-reveal], [data-ring]").forEach((el) => seen.observe(el));

  /* ---- drips (a pack's "hero_fx": "drips" - the plumber's): drops fall, speed up and ring out ---- */
  const drips = (canvas, density) => {
    const ctx = canvas.getContext("2d");
    let drops = [], rings = [], running = false, w = 0, h = 0;
    const drop = (d = {}) => Object.assign(d, {
      x: 40 + Math.random() * Math.max(0, w - 80), y: -20 - Math.random() * h * 0.9, v: 0,
      r: 3.4 + Math.random() * 3, floor: h * (0.5 + Math.random() * 0.42), a: 0.55 + Math.random() * 0.35,
    });
    const size = () => {
      const dpr = Math.min(devicePixelRatio || 1, 2);
      w = canvas.clientWidth; h = canvas.clientHeight;
      canvas.width = w * dpr; canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drops = Array.from({ length: Math.max(3, Math.round(Math.min(22, w / 80) * density)) }, () => drop());
      rings = [];
    };
    const frame = () => {
      if (!running) return;
      ctx.clearRect(0, 0, w, h);
      for (const d of drops) {
        d.v = Math.min(d.v + 0.32, 22);
        d.y += d.v;
        if (d.y >= d.floor) { rings.push({ x: d.x, y: d.floor, r: d.r, a: Math.min(0.95, d.a + 0.2) }); drop(d); continue; }
        if (d.y < -10) continue;
        const tip = d.y - d.r * 2.2 * (1 + d.v * 0.11);       // a teardrop, longer the faster it falls
        ctx.fillStyle = `rgba(200,228,255,${d.a})`;
        ctx.beginPath();
        ctx.moveTo(d.x, tip);
        ctx.bezierCurveTo(d.x + d.r * 0.9, d.y - d.r, d.x + d.r, d.y, d.x, d.y + d.r);
        ctx.bezierCurveTo(d.x - d.r, d.y, d.x - d.r * 0.9, d.y - d.r, d.x, tip);
        ctx.fill();
        ctx.fillStyle = `rgba(255,255,255,${d.a})`;          // the glint
        ctx.beginPath(); ctx.arc(d.x - d.r * 0.35, d.y - d.r * 0.2, d.r * 0.28, 0, Math.PI * 2); ctx.fill();
      }
      ctx.lineWidth = 1.6;
      rings = rings.filter((g) => g.a > 0.02);
      for (const g of rings) {
        ctx.strokeStyle = `rgba(200,228,255,${g.a})`;
        const flat = g.round ? 1 : 0.3;
        ctx.beginPath(); ctx.ellipse(g.x, g.y, g.r, g.r * flat, 0, 0, Math.PI * 2); ctx.stroke();
        if (g.r > 14) { ctx.beginPath(); ctx.ellipse(g.x, g.y, g.r * 0.55, g.r * 0.55 * flat, 0, 0, Math.PI * 2); ctx.stroke(); }
        g.r += 1.4; g.a *= 0.96;
      }
      requestAnimationFrame(frame);
    };
    size();
    addEventListener("resize", size);
    new IntersectionObserver(([e]) => {
      const was = running;
      running = e.isIntersecting;
      if (running && !was) requestAnimationFrame(frame);
    }).observe(canvas);
    const host = canvas.parentElement;
    let last = 0, lx = -99, ly = -99;
    const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    host.addEventListener("pointermove", (e) => {
      if (e.pointerType !== "mouse") return;
      const [x, y] = at(e), now = performance.now();
      if (now - last < 70 || Math.hypot(x - lx, y - ly) < 30) return;
      last = now; lx = x; ly = y;
      if (rings.length < 60) rings.push({ x, y, r: 2, a: 0.32, round: true });
    }, { passive: true });
    host.addEventListener("pointerdown", (e) => {
      const [x, y] = at(e);
      rings.push({ x, y, r: 4, a: 0.9, round: true }, { x, y, r: 0, a: 0.55, round: true });
    }, { passive: true });
  };

  /* ---- rain (hero and closing band) + lightning (hero) ---- */
  const rain = (canvas) => {
    const density = Number(canvas.dataset.rain || 1);
    if (!(density > 0) || calm) return;
    if (canvas.dataset.fx === "drips") return drips(canvas, density);
    const ctx = canvas.getContext("2d");
    const flash = canvas.closest("[data-hero]") ? $("[data-flash]") : null;
    let drops = [];
    let running = false;
    let w = 0, h = 0;
    const size = () => {
      const dpr = Math.min(devicePixelRatio || 1, 2);
      w = canvas.clientWidth; h = canvas.clientHeight;
      canvas.width = w * dpr; canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const count = Math.round(Math.min(160, (w * h) / 9000) * density);
      drops = Array.from({ length: count }, () => ({
        x: Math.random() * (w + 200), y: Math.random() * h, len: 10 + Math.random() * 22, v: 9 + Math.random() * 10, a: 0.08 + Math.random() * 0.22,
      }));
    };
    const wind = 0.22;
    const frame = () => {
      if (!running) return;
      ctx.clearRect(0, 0, w, h);
      ctx.lineCap = "round";
      ctx.lineWidth = 1;
      for (const d of drops) {
        ctx.strokeStyle = `rgba(200,215,240,${d.a})`;
        ctx.beginPath();
        ctx.moveTo(d.x, d.y);
        ctx.lineTo(d.x - d.len * wind, d.y + d.len);
        ctx.stroke();
        d.y += d.v; d.x -= d.v * wind;
        if (d.y > h) { d.y = -d.len; d.x = Math.random() * (w + 200); }
      }
      requestAnimationFrame(frame);
    };
    size();
    addEventListener("resize", size);
    new IntersectionObserver(([e]) => {
      const was = running;
      running = e.isIntersecting;
      if (running && !was) requestAnimationFrame(frame);
    }).observe(canvas);
    if (flash) {
      const strike = () => {
        if (running && document.visibilityState === "visible") {
          flash.classList.remove("is-on"); void flash.offsetWidth; flash.classList.add("is-on");
        }
        setTimeout(strike, 7000 + Math.random() * 9000);
      };
      setTimeout(strike, 2600);
    }
  };
  $$("[data-rain]").forEach(rain);

  /* ---- tilt cards + magnetic buttons (mouse only) ---- */
  if (finePointer && !calm) {
    $$("[data-tilt]").forEach((card) => {
      card.addEventListener("pointermove", (e) => {
        const r = card.getBoundingClientRect();
        const px = (e.clientX - r.left) / r.width - 0.5;
        const py = (e.clientY - r.top) / r.height - 0.5;
        card.style.setProperty("--ry", `${px * 6}deg`);
        card.style.setProperty("--rx", `${-py * 6}deg`);
      });
      card.addEventListener("pointerleave", () => { card.style.setProperty("--rx", "0deg"); card.style.setProperty("--ry", "0deg"); });
    });
    $$("[data-magnetic]").forEach((btn) => {
      btn.addEventListener("pointermove", (e) => {
        const r = btn.getBoundingClientRect();
        btn.style.setProperty("--mx", `${(e.clientX - r.left - r.width / 2) * 0.18}px`);
        btn.style.setProperty("--my", `${(e.clientY - r.top - r.height / 2) * 0.3}px`);
      });
      btn.addEventListener("pointerleave", () => { btn.style.setProperty("--mx", "0px"); btn.style.setProperty("--my", "0px"); });
    });
  }

  /* ---- roof check: pins on the photo, a card per pin, arrows to step through ---- */
  const zoom = $("[data-zoom]");
  if (zoom) {
    const pins = $$(".pin", zoom);
    const keys = pins.map((p) => p.dataset.spot);
    let current = keys[0];
    const show = (key, closer = true) => {
      current = key;
      pins.forEach((p) => {
        const on = p.dataset.spot === key;
        p.classList.toggle("is-on", on);
        p.setAttribute("aria-pressed", String(on));
        if (on && closer && !calm) {
          zoom.style.transformOrigin = `${p.dataset.x}% ${p.dataset.y}%`;
          zoom.classList.add("is-zoomed");
        }
      });
      $$("[data-card]").forEach((c) => { c.hidden = c.dataset.card !== key; });
      $$("[data-dot]").forEach((d) => d.classList.toggle("is-on", d.dataset.dot === key));
    };
    pins.forEach((p) => p.addEventListener("click", () => show(p.dataset.spot)));
    $$("[data-xp-step]").forEach((b) => b.addEventListener("click", () => {
      const i = keys.indexOf(current) + Number(b.dataset.xpStep);
      show(keys[(i + keys.length) % keys.length]);
    }));
    show(current, false);
  }

  /* ---- process line ---- */
  const stepsWrap = $(".steps-wrap");
  const stepEls = $$(".step");
  function steps() {
    if (!stepsWrap) return;
    const r = stepsWrap.getBoundingClientRect();
    const p = Math.min(1, Math.max(0, (innerHeight * 0.75 - r.top) / (r.height || 1)));
    stepsWrap.style.setProperty("--p", calm ? 1 : p.toFixed(3));
    stepEls.forEach((s, i) => s.classList.toggle("is-lit", calm || p >= i / stepEls.length + 0.02));
  }

  /* ---- parallax ---- */
  const para = $$("[data-parallax]");
  function parallax() {
    if (calm) return;
    for (const el of para) {
      const r = el.parentElement.getBoundingClientRect();
      if (r.bottom < 0 || r.top > innerHeight) continue;
      const p = (r.top + r.height / 2 - innerHeight / 2) / innerHeight;
      el.style.transform = `translateY(${(-p * 8).toFixed(2)}%)`;
    }
  }

  /* ---- gallery: drag to scroll + progress ---- */
  const rail = $("[data-rail]");
  const railBar = $("[data-rail-bar]");
  if (rail) {
    const update = () => {
      const max = rail.scrollWidth - rail.clientWidth;
      const view = rail.clientWidth / rail.scrollWidth;
      railBar.style.transform = `translateX(${max > 0 ? (rail.scrollLeft / max) * (1 / view - 1) * 100 : 0}%) scaleX(1)`;
      railBar.style.width = `${view * 100}%`;
    };
    rail.addEventListener("scroll", update, { passive: true });
    addEventListener("resize", update);
    update();
    let down = null;
    rail.addEventListener("pointerdown", (e) => {
      if (e.pointerType !== "mouse") return;
      down = { x: e.clientX, left: rail.scrollLeft, moved: false };
      rail.classList.add("is-drag");
    });
    addEventListener("pointermove", (e) => {
      if (!down) return;
      const dx = e.clientX - down.x;
      if (Math.abs(dx) > 4) down.moved = true;
      rail.scrollLeft = down.left - dx;
    });
    addEventListener("pointerup", () => { down = null; rail.classList.remove("is-drag"); });
  }

  /* ---- quote form ---- */
  const form = $("[data-quote]");
  if (form) {
    // one form, everything visible; the Quick start chips fill the "what's going on" dropdown
    const next = $("[data-qf-next]", form);
    const err = $("[data-qf-error]", form);
    const need = form.elements.problem;
    const chips = $$("[data-chip]", form);
    const sync = () => {
      const val = need.selectedOptions[0] ? need.selectedOptions[0].dataset.val : "";
      chips.forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.chip === val)));
    };
    const pick = (val) => {
      const option = $$("option", need).find((o) => o.dataset.val === val);
      if (!option) return;
      need.value = option.value;
      need.removeAttribute("aria-invalid");
      err.hidden = true;
      sync();
    };
    chips.forEach((c) => c.addEventListener("click", () => pick(c.dataset.chip)));
    need.addEventListener("change", sync);
    // a service card or "we'll check it for free" link elsewhere on the page picks it too
    // a pack can say which option each service picks (data-for: {"for": {slug: option}, "else": option})
    const own = form.dataset.for ? JSON.parse(form.dataset.for) : null;
    const SERVICE = own ? own.for : { "storm-damage": "storm", "leak-detection": "leak", "roof-replacement": "replace", "roof-repair": "leak" };
    const OTHER = own ? own.else : "check";
    $$("[data-pick]").forEach((a) => a.addEventListener("click", () => pick(SERVICE[a.dataset.pick] || OTHER)));
    $$("[data-service]").forEach((a) => a.addEventListener("click", () => pick(SERVICE[a.dataset.service] || OTHER)));
    const fields = $$("input[required], select[required]", form);
    const digits = Number(form.dataset.phoneMin) || 10;          // New Zealand numbers can have 9
    fields.forEach((f) => f.addEventListener("input", () => { f.removeAttribute("aria-invalid"); err.hidden = true; }));
    const valid = () => {
      let first = null, message = "";
      for (const f of fields) {
        const bad = !f.value.trim() || (f.type === "tel" && f.value.replace(/\D/g, "").length < digits);
        f.setAttribute("aria-invalid", String(bad));
        if (bad && !first) {
          first = f;
          const label = f.labels[0].firstElementChild.textContent;
          message = f === need ? (ES ? "Elija lo que necesita." : "Please choose what you need.")
            : f.type === "tel" ? (ES ? "Escriba un teléfono de 10 dígitos." : (digits === 10 ? "Please enter a 10-digit phone number." : "Please enter your full phone number, with the area code."))
            : ES ? `Llene "${label}".` : `Please fill in "${label}".`;
        }
      }
      if (first) first.focus();
      return message;
    };
    let sending = false;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (sending) return;
      const problem = valid();
      if (problem) { err.textContent = problem; err.hidden = false; return; }
      const data = Object.fromEntries(new FormData(form));
      const endpoint = form.dataset.endpoint;
      if (endpoint) {
        sending = true;
        next.disabled = true;
        let sent = false;
        try {
          const page = { slug: decodeURIComponent(location.pathname.split("/")[1] || ""), copy: new URLSearchParams(location.search).has("copy") };
          const answer = await fetch(endpoint, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...data, ...page }) });
          sent = answer.ok;
        } catch { /* said below */ }
        sending = false;
        next.disabled = false;
        if (!sent) {                                     // never thank someone whose request went nowhere
          const phone = form.dataset.phone;
          err.textContent = ES ? (phone ? `No se pudo enviar. Llame al ${phone}.` : "No se pudo enviar. Inténtelo de nuevo.")
            : phone ? `That didn't go through. Please call ${phone}.` : "That didn't go through. Please try again.";
          err.hidden = false;
          return;
        }
      }
      $("[data-qf-name]", form).textContent = data.name ? `, ${data.name.split(" ")[0]}` : "";
      form.classList.add("is-done");
      $("[data-qf-done]", form).hidden = false;
      if (!endpoint && form.dataset.email && !root.closest(".is-preview") && !document.body.classList.contains("is-preview")) {
        const body = Object.entries(data).map(([k, v]) => `${k}: ${v}`).join("\n");
        location.href = `mailto:${form.dataset.email}?subject=${encodeURIComponent("Quote request")}&body=${encodeURIComponent(body)}`;
      }
    });
    sync();
  }

  /* ---- FAQ: smooth open/close ---- */
  if (!calm) {
    $$(".faq-list details").forEach((d) => {
      const summary = $("summary", d);
      const body = $(".faq-a", d);
      summary.addEventListener("click", (e) => {
        e.preventDefault();
        if (d.open) {
          body.animate([{ height: `${body.offsetHeight}px` }, { height: "0px" }], { duration: 320, easing: "cubic-bezier(.2,.8,.2,1)" }).onfinish = () => { d.open = false; };
        } else {
          d.open = true;
          body.animate([{ height: "0px" }, { height: `${body.offsetHeight}px` }], { duration: 380, easing: "cubic-bezier(.2,.8,.2,1)" });
        }
      });
    });
  }

  /* ---- right now: the helper's tabs (arrow keys move between them) ---- */
  const tabs = $$("[data-help] [role=tab]");
  const showTab = (tab, focus) => {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => {
      showTab(t);
      if (innerWidth <= 900) {
        document.getElementById(t.getAttribute("aria-controls")).scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
      }
    });
    t.addEventListener("keydown", (e) => {
      const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      showTab(tabs[(i + step + tabs.length) % tabs.length], true);
    });
  });

  /* ---- the drip calculator: EPA - one drip a second is over 3,000 gallons a year, so 50 a year per drip a minute
     (data-per-dpm; 189 litres outside the US), a shower about 17 gallons (data-shower; 65 litres) ---- */
  const calc = $("[data-calc]");
  if (calc) {
    const input = $("[data-calc-in]", calc);
    const max = Number(calc.dataset.max) || 120;
    const perDpm = Number(calc.dataset.perDpm) || 50, perShower = Number(calc.dataset.shower) || 17;
    const fmt = (n) => Math.round(n).toLocaleString(ES ? "es-US" : "en-US");
    const set = () => {
      const dpm = Number(input.value);
      const gallons = dpm * perDpm;
      $("[data-calc-dpm]", calc).textContent = dpm;
      $("[data-calc-gal]", calc).textContent = fmt(gallons);
      $("[data-calc-sh]", calc).textContent = fmt(gallons / perShower);
      const top = 400 - (dpm / max) * 180;                  // the water's surface in the drawing
      calc.style.setProperty("--wl", `${top}px`);
      calc.style.setProperty("--fall", `${top - 152}px`);
      calc.style.setProperty("--rt", `${top - 300}px`);
      calc.style.setProperty("--dt", `${Math.max(0.5, Math.min(4, 60 / dpm)).toFixed(2)}s`);
      input.style.setProperty("--p", `${((dpm - 1) / (max - 1)) * 100}%`);
    };
    input.addEventListener("input", set);
    set();
  }

  /* ---- language: the dropdown. A page always opens in its own language; the other only when picked ---- */
  const langBtn = $("[data-lang-btn]"), langMenu = $("[data-lang-menu]");
  if (langBtn && langMenu) {
    const show = (open) => { langMenu.hidden = !open; langBtn.setAttribute("aria-expanded", String(open)); };
    langBtn.addEventListener("click", (e) => { e.stopPropagation(); show(langMenu.hidden); });
    document.addEventListener("click", (e) => { if (!langMenu.hidden && !langMenu.contains(e.target)) show(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !langMenu.hidden) { show(false); langBtn.focus(); } });
    $$("[data-lang-pick]", langMenu).forEach((a) => a.addEventListener("click", (e) => {
      if (a.hasAttribute("aria-current")) { e.preventDefault(); show(false); return; }
      a.href = a.getAttribute("href") + location.search + location.hash;
    }));
  }

  onScroll();
})();
