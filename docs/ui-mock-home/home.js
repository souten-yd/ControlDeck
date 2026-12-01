/* ControlDeck Home の見本の動き。値は作り物で、サーバーへは一切問い合わせない（fetch・WebSocket を使わない）。
   実装で使う決まりをそのまま写している:
   - 値の更新は 1 本の刻み（本物ではメトリクスの WebSocket の 1 点と、ホームの要約の 1 回の取得）で全部の部品へ配る
   - 数字は端末側で補間して数える（サーバーへ細かく聞かない）
   - 画面が隠れたら刻み・rAF・CSS の動きを全部止める
   - 控えめ（data-motion="reduce"）では数字は補間せず、その場で置き換える */
(() => {
  const root = document.documentElement;
  const q = new URLSearchParams(location.search);
  const $ = (id) => document.getElementById(id);
  const home = $("home");
  const shot = q.get("shot") === "1";

  // ---- 設定（本物では 設定 → 表示 の「テーマ」「画面の動き」と、エキスパートの切り替え） ----
  const sysDark = matchMedia("(prefers-color-scheme: dark)");
  const sysReduce = matchMedia("(prefers-reduced-motion: reduce)");
  let motionChoice = q.get("motion") === "reduce" ? "calm" : q.get("motion") === "full" ? "full" : "system";
  const reduced = () => motionChoice === "calm" || (motionChoice === "system" && sysReduce.matches);
  const applyMotion = () => {
    root.dataset.motion = reduced() ? "reduce" : "full";
    $("mb-motion").textContent = motionChoice === "calm" ? "控えめ" : motionChoice === "full" ? "いつも動かす" : "端末に従う";
  };
  root.dataset.theme = q.get("theme") || (sysDark.matches ? "dark" : "light");
  if (shot) root.dataset.shot = "1";
  if (q.get("expert") === "1") { root.dataset.expert = "1"; $("expert").checked = true; }
  $("expert").addEventListener("change", (e) => { root.dataset.expert = e.target.checked ? "1" : "0"; });
  sysReduce.addEventListener?.("change", applyMotion);
  applyMotion();

  // ---- 数字を数える（transform も layout も触らない。文字の差し替えだけ） ----
  const tweens = new Map();
  let raf = 0;
  const fmt = (v, dec, sep) => { const s = v.toFixed(dec); return sep ? s.replace(/\B(?=(\d{3})+(?!\d))/g, ",") : s; };
  function count(id, to, { dec = 0, dur = 600, sep = false } = {}) {
    const el = $(id); if (!el) return;
    const from = el._v ?? to; el._v = to;
    if (from === to && el._set) return;
    el._set = true;
    if (reduced() || document.hidden || shot) { tweens.delete(el); el.textContent = fmt(to, dec, sep); return; }
    tweens.set(el, { from, to, dec, sep, dur, t0: performance.now() });
    if (!raf) raf = requestAnimationFrame(step);
  }
  function step(now) {
    raf = 0;
    for (const [el, t] of tweens) {
      const p = Math.min(1, (now - t.t0) / t.dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmt(t.from + (t.to - t.from) * e, t.dec, t.sep);
      if (p >= 1) tweens.delete(el);
    }
    if (tweens.size && !document.hidden) raf = requestAnimationFrame(step);
  }

  // ---- 細い線のグラフ: 新しい点は「横へ 1 コマ流れて」入る（path の形は変形させず、g を transform で動かす） ----
  const N = 40;
  function spark(id, values) {
    const svg = $(id); const g = svg.querySelector("g");
    const stepX = 100 / (N - 1);
    const pts = values.map((v, i) => [i * stepX, 28 - (Math.max(0, Math.min(100, v)) / 100) * 25]);
    const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join("");
    g.querySelector(".line").setAttribute("d", d);
    g.querySelector(".area").setAttribute("d", `${d}L100 30L0 30Z`);
    if (!reduced() && !document.hidden && !shot && g.animate) {
      g.animate([{ transform: `translateX(${stepX}px)` }, { transform: "translateX(0)" }], { duration: 500, easing: "cubic-bezier(.2,.8,.2,1)" });
    }
  }

  // ---- 作り物の値 ----
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const wob = (v, amp, lo, hi) => Math.max(lo, Math.min(hi, v + (rnd() - 0.5) * 2 * amp));
  const s = { gpu: 68, vram: 24.1, cpu: 23, ram: 41, tps: 74.2, slot: 2, ctx: 38, watt: 312, yen: 48, gtemp: 62, gfan: 1480, ctemp: 54, j1: 0.62, j2: 1204 };
  const hist = { cpu: [], ram: [] };
  for (let i = 0; i < N; i++) { hist.cpu.push(18 + Math.sin(i / 3) * 9 + rnd() * 9); hist.ram.push(38 + Math.sin(i / 9) * 3 + rnd() * 2); }
  let state = q.get("state") || "busy";     // busy = 生成中・要対応あり / ok = 生成中・要対応なし / idle = 待機
  let attention = state === "busy" ? 2 : 0;

  function render() {
    const idle = state === "idle";
    const card = $("gpu-card");
    card.dataset.load = s.gpu >= 55 ? "busy" : s.gpu >= 15 ? "mid" : "idle";   // 脈の速さは 3 段だけ（値ごとに作り直さない）
    $("arc-gpu").style.setProperty("--v", s.gpu.toFixed(1));
    $("arc-vram").style.setProperty("--v", ((s.vram / 32) * 100).toFixed(1));
    count("v-gpu", Math.round(s.gpu)); count("v-vram", s.vram, { dec: 1 }); count("v-tps", idle ? 0 : s.tps, { dec: 1 });
    count("v-slot", idle ? 0 : s.slot); count("v-gtemp", Math.round(s.gtemp)); count("v-gfan", Math.round(s.gfan / 10) * 10);
    $("v-ctx").textContent = `${Math.round(s.ctx)}k`; $("bar-ctx").style.setProperty("--p", (s.ctx / 256).toFixed(3));
    count("v-cpu", Math.round(s.cpu)); count("v-ram", Math.round(s.ram)); count("v-ctemp", Math.round(s.ctemp));
    count("v-watt", Math.round(s.watt)); count("f-watt", Math.round(s.watt)); count("v-yen", Math.round(s.yen)); count("f-yen", Math.round(s.yen));
    spark("sp-cpu", hist.cpu); spark("sp-ram", hist.ram);
    $("m-chip").classList.toggle("busy", !idle); $("m-chip-t").textContent = idle ? "待機中" : "生成中";
    $("m-dot").className = `dot ${idle ? "ok" : "busy"}`;
    $("f-llm").textContent = idle ? "待機中" : "生成中"; $("f-llm").previousElementSibling.className = `dot ${idle ? "ok" : "busy"}`;
    count("f-jobs", idle ? 0 : 3);
    $("j1-b").style.setProperty("--p", s.j1.toFixed(3)); count("j1-p", Math.round(s.j1 * 100));
    $("j1-s").textContent = Math.min(8, Math.max(1, Math.round(s.j1 * 8))); count("j2-s", Math.round(s.j2), { sep: true });
    home.dataset.state = attention > 0 ? "attention" : idle ? "idle" : "ok";
    $("hero-h").textContent = attention > 0 ? `要対応 ${attention} 件` : "すべて順調";
    $("hero-s").textContent = attention > 0 ? "ほかは順調に動いています" : idle ? "モデルは待機中です" : "ローカル LLM が生成しています";
    $("orb-n").textContent = attention || ""; $("att-n").textContent = attention || "";
    $("mb-state").textContent = attention > 0 ? "要対応あり" : idle ? "待機" : "順調";
  }

  function tick() {
    const idle = state === "idle";
    s.gpu = idle ? wob(4, 3, 1, 9) : wob(s.gpu, 9, 48, 97);
    s.cpu = wob(s.cpu, 7, 6, 64); s.ram = wob(s.ram, 0.8, 36, 48);
    s.tps = wob(s.tps, 4, 61, 82); s.slot = idle ? 0 : 1 + Math.round(rnd() * 2);
    s.vram = wob(s.vram, 0.15, 23.6, 24.8); s.ctx = idle ? s.ctx : Math.min(250, s.ctx + rnd() * 1.6);
    s.watt = idle ? wob(96, 5, 88, 110) : wob(s.watt, 14, 268, 356); s.yen += 0.02;
    s.gtemp = idle ? Math.max(41, s.gtemp - 0.8) : wob(s.gtemp, 1, 58, 71); s.gfan = idle ? 620 : wob(s.gfan, 40, 1320, 1680);
    s.ctemp = wob(s.ctemp, 1, 49, 61);
    s.j1 = s.j1 >= 1 ? 0.06 : Math.min(1, s.j1 + 0.07); s.j2 += 20 + rnd() * 40;
    hist.cpu.push(s.cpu); hist.cpu.shift(); hist.ram.push(s.ram); hist.ram.shift();
    render();
  }

  // ---- 小さな祝い: 要対応が 0 になった・ジョブが終わった時に 1 回だけ（10 秒に 1 回まで・最初の表示では出さない） ----
  let lastCheer = 0;
  function celebrate(force) {
    const now = Date.now();
    if (reduced() || document.hidden || (!force && now - lastCheer < 10_000)) return;
    lastCheer = now;
    const orb = $("orb"), burst = $("burst");
    orb.classList.remove("cheer"); void orb.offsetWidth; orb.classList.add("cheer");
    burst.textContent = "";
    const colors = ["var(--ok)", "var(--accent)", "var(--warn)", "var(--ram)"];
    for (let i = 0; i < 12; i++) {
      const p = document.createElement("i"), a = (i / 12) * Math.PI * 2 + rnd() * 0.4, r = 30 + rnd() * 26;
      p.style.setProperty("--dx", `${Math.cos(a) * r}px`); p.style.setProperty("--dy", `${Math.sin(a) * r}px`);
      p.style.setProperty("--c2", colors[i % colors.length]); p.style.animationDelay = `${Math.round(rnd() * 90)}ms`;
      burst.appendChild(p);
    }
    setTimeout(() => { burst.textContent = ""; }, 1100);
  }
  function resolveOne() {
    if (attention <= 0) return;
    const row = $("att-list").querySelector(".att-row:not(.leave)");
    if (row) row.classList.add("leave");
    setTimeout(() => {
      if (row) row.style.display = "none";
      attention -= 1; render();
      if (attention === 0) celebrate(true);
    }, reduced() ? 0 : 240);
  }
  function restoreAttention() {
    $("att-list").querySelectorAll(".att-row").forEach((r) => { r.classList.remove("leave"); r.style.display = ""; });
    attention = 2;
  }
  $("resolve").addEventListener("click", resolveOne);
  $("att-list").querySelectorAll(".act").forEach((a) => a.addEventListener("click", resolveOne));

  // ---- 見本の操作の帯 ----
  $("mockbar").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.do === "theme") root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    if (b.dataset.do === "motion") { motionChoice = motionChoice === "system" ? "calm" : motionChoice === "calm" ? "full" : "system"; applyMotion(); }
    if (b.dataset.do === "state") {
      if (attention > 0) { attention = 0; state = "ok"; $("att-list").querySelectorAll(".att-row").forEach((r) => { r.style.display = "none"; }); }
      else if (state !== "idle") state = "idle";
      else { state = "busy"; restoreAttention(); }
      render();
    }
    if (b.dataset.do === "celebrate") celebrate(true);
  });

  // ---- 画面が隠れたら止める（刻み・rAF・CSS の動き） ----
  let timer = 0;
  const start = () => { if (!timer && !shot) timer = setInterval(tick, 2500); };
  const stop = () => { clearInterval(timer); timer = 0; cancelAnimationFrame(raf); raf = 0; };
  document.addEventListener("visibilitychange", () => {
    root.dataset.paused = document.hidden ? "1" : "0";
    if (document.hidden) stop(); else { render(); start(); }
  });

  if (attention === 0) $("att-list").querySelectorAll(".att-row").forEach((r) => { r.style.display = "none"; });
  render();
  start();
})();
