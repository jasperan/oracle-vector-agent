"use strict";
const { text: TEXT, samples: SAMPLES } = window.OVA;
const ROW = 20;
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
const make = (tag, className, words) => {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (words !== undefined) el.textContent = words;
  return el;
};
const number = (n) => n.toLocaleString("en-US");

/** A tool result that closes around the lines the engine chose, and opens again where you ask. */
class Fold {
  constructor(root) {
    this.root = root;
    this.names = root.dataset.samples.split(" ");
    this.source = this.names[0] === "report" ? "report" : "log";
    this.lines = TEXT[this.source];
    this.open = new Set();
    this.cuts = [];
    this.at = new Map(this.lines.map((_, i) => [i + 1, 0]));

    const bar = make("div", "bar");
    this.command = make("span", "", "$ " + SAMPLES[this.names[0]].command);
    this.count = make("span", "count");
    bar.append(this.command, this.count);
    this.view = make("div", "view");
    this.view.tabIndex = 0;
    this.view.setAttribute("role", "region");
    this.view.setAttribute("aria-label", "What the model reads. Tab to the first gap, then use the arrow keys.");
    this.rows = make("div", "rows");
    this.view.append(this.rows);
    this.map = make("canvas");
    this.map.setAttribute("aria-hidden", "true");
    const side = make("div", "map");
    side.append(this.map);
    const body = make("div", "body");
    body.append(this.view, side);
    this.foot = make("div", "foot");
    this.foot.setAttribute("aria-live", "polite");
    root.replaceChildren(bar, body, this.foot);

    this.els = this.lines.map((line) => make("div", "row", line));
    if ("scores" in root.dataset) this.els.forEach((el) => el.append(make("i")));
    this.rows.append(...this.els);
    this.rows.addEventListener("keydown", (event) => {
      const at = this.cuts.indexOf(event.target);
      const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: this.cuts.length - 1 }[event.key];
      if (at < 0 || !this.cuts[to]) return;
      event.preventDefault();
      event.target.tabIndex = -1;
      this.cuts[to].tabIndex = 0;
      this.cuts[to].focus();
    });
    this.map.title = "Every line of the original. Click to read a part back.";
    this.map.addEventListener("click", (event) => {
      const box = this.map.getBoundingClientRect();
      this.reveal(1 + Math.floor(((event.clientY - box.top) / box.height) * this.lines.length));
    });
    new ResizeObserver(() => this.draw()).observe(this.map);
  }

  kind(n, line, score) {
    if (this.source === "report") return /FAILED|^E +AssertionError| failed, /.test(line) ? "rule" : "near";
    if (/ ERROR /.test(line)) return "rule";
    return score >= 0.5 ? "answer" : "near";
  }

  show(name) {
    this.sample = SAMPLES[name];
    this.open.clear();
    this.kept = new Map();
    for (const item of this.sample.items) {
      if (item > 0) this.kept.set(item, this.kind(item, this.lines[item - 1], this.sample.scores?.[item - 1]));
    }
    for (const cut of this.cuts) cut.remove();
    this.cuts = this.sample.items.filter(Array.isArray).map(([from, to, words], i) => {
      const cut = make("button", "cut");
      cut.type = "button";
      Object.assign(cut, { from, to, words });
      cut.style.opacity = 0;
      cut.style.transform = `translateY(${this.at.get(from)}px)`; // travels with the lines it stands for
      cut.tabIndex = i ? -1 : 0; // one tab stop; the arrow keys go on from there
      cut.addEventListener("click", () => this.toggle(cut));
      this.els[from - 1].before(cut);
      return cut;
    });
    if (this.sample.scores) this.els.forEach((el, i) => (el.lastChild.textContent = this.sample.scores[i].toFixed(2)));
    this.rows.offsetHeight; // new markers fade in from where they stand
    this.layout();
    this.say();
  }

  /** The whole result, squeezed into the window. */
  squeeze() {
    const height = this.view.clientHeight || 500;
    const pitch = height / this.lines.length;
    this.rows.style.height = height + "px";
    this.els.forEach((el, i) => {
      this.at.set(i + 1, i * pitch);
      el.className = `row stripe ${this.kind(i + 1, this.lines[i], 0)}${i % 4 === 3 ? " thin" : ""}`;
      el.style.setProperty("--w", Math.min(94, this.lines[i].length * 1.15) + "%");
      el.style.transform = `translateY(${i * pitch}px) scaleY(${(pitch / ROW) * 0.7})`;
    });
    this.foot.textContent = `The report, all ${this.lines.length} lines of it.`;
    this.count.textContent = `${number(this.sample?.chars ?? SAMPLES[this.names[0]].chars)} characters`;
  }

  toggle(cut) {
    this.open.has(cut) ? this.open.delete(cut) : this.open.add(cut);
    this.layout();
    this.say(cut);
  }

  reveal(n) {
    const cut = this.cuts.find((c) => c.from <= n && n <= c.to);
    if (cut && !this.open.has(cut)) this.toggle(cut);
    const target = cut ? cut.from : n;
    this.view.scrollTo({ top: Math.max(0, this.at.get(target) - 60), behavior: still ? "auto" : "smooth" });
  }

  layout() {
    let y = 12;
    this.at = new Map();
    const cuts = new Map(this.cuts.map((cut) => [cut.from, cut]));
    const place = (n, folded, name) => {
      const el = this.els[n - 1];
      el.className = "row " + name;
      el.style.transform = `translateY(${y}px) scaleY(${folded ? 0 : 1})`;
      el.style.opacity = folded ? 0 : 1;
      el.setAttribute("aria-hidden", folded);
      this.at.set(n, y);
      if (!folded) y += ROW;
    };
    let last = 0;
    for (const item of this.sample.items) {
      if (item === 0) { y += ROW; continue; }
      if (item > 0) {
        for (let n = last + 1; n < item; n++) place(n, true, "");
        place(item, false, this.kept.get(item));
        last = item;
        continue;
      }
      const cut = cuts.get(item[0]);
      const open = this.open.has(cut);
      cut.style.transform = `translateY(${y}px)`;
      cut.style.opacity = 1;
      cut.setAttribute("aria-expanded", open);
      cut.textContent = open ? `− lines ${cut.from}-${cut.to}, read back` : `… [lines ${cut.from}-${cut.to} omitted${cut.words && ": " + cut.words}]`;
      y += ROW;
      for (let n = cut.from; n <= cut.to; n++) place(n, !open, open ? (n === this.sample.missed ? "wanted" : "back") : "");
      last = cut.to;
    }
    for (let n = last + 1; n <= this.lines.length; n++) place(n, true, "");
    this.rows.style.height = y + 12 + "px";
    this.draw();
  }

  say(cut) {
    const { chars, out_chars, missed } = this.sample;
    const back = [...this.open].reduce((sum, c) => sum + this.lines.slice(c.from - 1, c.to).reduce((n, line) => n + line.length + 1, 0), 0);
    this.count.replaceChildren(`${number(chars)} to `, make("b", "", number(out_chars)), " characters");
    if (back) this.count.append(", ", make("u", "", `${number(back)} read back`));
    if (cut && this.open.has(cut)) {
      const lines = cut.to - cut.from + 1;
      const found = cut.from <= missed && missed <= cut.to;
      this.foot.replaceChildren("The model reads ", make("code", "", `local://000001.log:${cut.from}-${cut.to}`), `, and Oracle returns ${lines === 1 ? "that line" : `those ${lines} lines`}.${found ? " There it is." : ""}`);
      if (found && innerWidth <= 960) this.root.scrollIntoView({ block: "end", behavior: still ? "auto" : "smooth" });
      if (found) this.view.scrollTo({ top: this.at.get(missed) - 200, behavior: still ? "auto" : "smooth" });
    } else if (missed) {
      const hole = this.cuts.find((c) => c.from <= missed && missed <= c.to);
      const go = make("button", "", `Open lines ${hole.from}-${hole.to}`);
      go.type = "button";
      go.addEventListener("click", () => { this.toggle(hole); this.view.focus({ preventScroll: true }); });
      this.foot.replaceChildren("A miss. “Certificate renewed” shares no word with the question, so it was cut. ", go, " to find it.");
    } else {
      this.foot.textContent = `The model reads ${this.kept.size} of ${this.lines.length} lines. Open a gap to read the rest back.`;
    }
  }

  draw() {
    const { width, height } = this.map.getBoundingClientRect();
    if (!width) return;
    const scale = devicePixelRatio || 1;
    this.map.width = width * scale;
    this.map.height = height * scale;
    const ink = this.map.getContext("2d");
    ink.scale(scale, scale);
    const pitch = height / this.lines.length;
    const widest = this.source === "report" ? 90 : 62;
    const back = new Set([...this.open].flatMap((c) => Array.from({ length: c.to - c.from + 1 }, (_, i) => c.from + i)));
    const colors = { answer: "#ebca97", rule: "#f0745f", near: "#b9c3c4" };
    this.lines.forEach((line, i) => {
      const kind = this.kept?.get(i + 1);
      ink.fillStyle = back.has(i + 1) ? "#74b6cd" : colors[kind] ?? "#74b6cd4d";
      ink.fillRect(0, i * pitch, Math.min(1, line.length / widest) * width, Math.max(kind ? 1 : 0.5, pitch * 0.7));
    });
  }
}

for (const root of document.querySelectorAll(".fold")) {
  const fold = new Fold(root);
  const begin = () => requestAnimationFrame(() => { root.classList.add("live"); fold.show(fold.names[0]); setTimeout(() => root.classList.remove("slow"), 1400); });
  if ("intro" in root.dataset && !still) {
    root.classList.add("slow");
    fold.squeeze();
    fold.draw();
    setTimeout(begin, 900);
  } else {
    fold.show(fold.names[0]);
    requestAnimationFrame(() => root.classList.add("live"));
  }
  if (fold.names.length > 1) {
    const group = document.querySelector(".questions");
    const buttons = fold.names.map((name) => {
      const button = make("button", "", SAMPLES[name].question);
      button.type = "button";
      button.setAttribute("aria-pressed", name === fold.names[0]);
      button.addEventListener("click", () => {
        buttons.forEach((b) => b.setAttribute("aria-pressed", b === button));
        fold.view.scrollTo({ top: 0 });
        fold.show(name);
        document.querySelector(".key .wanted").hidden = !SAMPLES[name].missed;
        if (innerWidth <= 960) root.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
      });
      return button;
    });
    group.append(...buttons);
  }
}

const PROMPT = '"$(curl -fsSL https://raw.githubusercontent.com/jasperan/oracle-vector-agent/main/prompt.md)"';
const AGENTS = { "Claude Code": "claude", Codex: "codex", "Gemini CLI": "gemini -i", "Qwen Code": "qwen -i", Cline: "cline -i", pi: "pi", omp: "omp", OpenCode: "opencode --prompt" };
const command = document.querySelector("#command");
const picks = Object.entries(AGENTS).map(([name, start]) => {
  const button = make("button", "", name);
  button.type = "button";
  button.setAttribute("aria-pressed", start === "claude");
  button.addEventListener("click", () => {
    picks.forEach((b) => b.setAttribute("aria-pressed", b === button));
    command.textContent = `${start} ${PROMPT}`;
  });
  return button;
});
document.querySelector(".pick").append(...picks);
document.querySelector("#copy").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  try {
    await navigator.clipboard.writeText(command.textContent);
    button.textContent = "Copied";
  } catch {
    getSelection().selectAllChildren(command);
    button.textContent = "Selected";
  }
  setTimeout(() => (button.textContent = "Copy"), 1600);
});

for (const row of document.querySelectorAll(".bars div")) {
  const track = make("i");
  row.querySelector("dt").after(track);
}

const film = document.querySelector("#film");
const video = film.querySelector("video");
const play = (event) => { event?.preventDefault(); film.showModal(); video.play().catch(() => {}); };
document.querySelector("#watch").addEventListener("click", play);
film.addEventListener("close", () => {
  video.pause();
  if (location.hash === "#film") history.replaceState(null, "", location.pathname);
});
film.addEventListener("click", (event) => event.target === film && film.close());
if (location.hash === "#film") play();
