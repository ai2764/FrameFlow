const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);

const pad = (n) => String(n).padStart(2, "0");
const tc = (n) =>
  [Math.floor(n / 1440), Math.floor(n / 24) % 60, Math.floor(n) % 24]
    .map(pad)
    .join(":");
const id = () => crypto.randomUUID().replaceAll("-", "");
const total = () => s.shots.reduce((a, c) => a + c.frames, 0);
const begin = (i) => s.shots.slice(0, i).reduce((a, c) => a + c.frames, 0);
const asset = (k) => s.assets.find((r) => r.id === k);
const firstImage = () => s.assets.find((a) => a.kind !== "voices")?.id;
const media = (k) => "/api/media/" + pid + "/" + k;
const snap = (n) =>
  Math.max(22, Math.min(362, 5 + 17 * Math.round((n - 5) / 17)));
let pid,
  s,
  config,
  track = 0,
  pos = 0,
  selected,
  tab = "shot",
  busy = false,
  playing = false;
let dragged,
  zoom = 1,
  history = [],
  future = [],
  saves = Promise.resolve(),
  dirty = 0,
  epoch = 0;
function el(tag, cls = "", text = "") {
  const e = document.createElement(tag);
  e.className = cls;
  e.textContent = text;
  return e;
}
function button(text, fn, cls = "") {
  const b = el("button", cls, text);
  b.onclick = fn;
  return b;
}
function img(k) {
  const im = el("img");
  im.src = media(k) + "?thumb";
  im.draggable = false;
  im.loading = "lazy";
  return im;
}
function status(message, error = false) {
  $("status").textContent = message;
  $("status").title = message;
  $("light").className = error ? "error" : busy ? "busy" : "";
}
function error(e) {
  status(e.message || String(e), true);
}
async function api(path, body) {
  const options =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "X-FrameFlow": "1",
            "Content-Type":
              body instanceof File ? body.type : "application/json",
          },
          body: body instanceof File ? body : JSON.stringify(body),
        };
  const res = await fetch("/api/" + path, { ...options, cache: "no-store" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw Error(err.error || "HTTP " + res.status);
  }
  return res.json();
}
function projectPath() {
  return "project/" + pid;
}
function notify() {
  document.title = s.title + " · FrameFlow";
  const option = [...$("projects").options].find((o) => o.value === pid);
  if (option) option.textContent = s.title;
}
function save() {
  const data = structuredClone(s),
    version = ++dirty;
  status("Saving…");
  saves = saves
    .catch(() => {})
    .then(async () => {
      data.revision = s.revision;
      const saved = await api(projectPath() + "/save", data);
      s.revision = saved.revision;
      if (version === dirty) {
        s.film = saved.film;
        takes = saved.takes || {}; preview();
        status("Saved");
        notify();
        controls();
      }
    });
  saves.catch(error);
  return saves;
}
function remember() {
  history.push(structuredClone(s));
  if (history.length > 40) history.shift();
  future = [];
}
function edit(fn, refresh = true) {
  if (busy) return;
  pause();
  remember();
  fn();

  // A continuation belongs to one particular cut, even after a reorder.
  for (const [i, c] of s.shots.entries()) {
    if (c.motion_from && c.motion_from !== s.shots[i - 1]?.id) delete c.motion_from;
  }
  s.film = false;
  save();
  if (refresh) draw();
  else controls();
}
function undo(from, to) {
  if (!from.length || busy) return;
  to.push(structuredClone(s));
  const old = from.pop();
  old.film = false;
  old.revision = s.revision;
  s = old;
  save();
  draw();
}
const beatFields = ["opening", "middle", "ending", "sound"];
const ready = (c) => beatFields.every((k) => c[k]?.trim());
const blankBeats = () => Object.fromEntries(beatFields.map((k) => [k, ""]));
function controls() {
  $("modelName").textContent = config.model || "Configure LLM";
  const count = s.assets.filter((a) => a.kind === "keys").length;
  const used = new Set(s.shots.flatMap((c) => c.keys));
  const unused = count - used.size;
  const missing = s.shots.filter((c) => !ready(c)).length;
  $("keyframe").hidden = !config.image_lab;
  $("imageSettings").hidden = !config.image_lab;
  $("append").hidden = !s.shots.length || !unused;
  $("append").textContent = "Append " + unused + " unused";
  $("append").disabled = busy;
  $("plan").disabled = busy || !count;
  $("plan").lastChild.textContent = s.shots.length
    ? "Replan all"
    : "Plan timeline";
  $("write").textContent = missing
    ? "Write prompts · " + missing
    : "Write prompts";
  $("write").disabled = busy || !missing;
  const conflict = s.shots.findIndex(motionConflict);
  $("render").disabled = busy || !s.shots.length || !!missing || conflict >= 0;
  $("render").title = conflict >= 0 ? motionHint(conflict) : missing
    ? "Write the remaining prompts first"
    : "Render missing shots and assemble the film";
  for (const [i, clip] of [...document.querySelectorAll(".clip")].entries()) {
    if (s.shots[i]) clip.classList.toggle("pending", !ready(s.shots[i]));
  }
  const previewButton = $("previewPrompt");
  if (previewButton && s.shots[track]) {
    const complete = ready(s.shots[track]);
    previewButton.disabled = !complete;
    $("writeShot").textContent = complete ? "Rewrite shot" : "Write shot";
    previewButton.hidden = !complete;
  }
  $("undo").disabled = busy || !history.length;
  $("redo").disabled = busy || !future.length;
  paintTools();
  $("movie").disabled = !s.shots.length;
  $("render").hidden = s.film;
  $("play").disabled =
    $("next").disabled =
    $("back").disabled =
      !s.shots.length;
  $("download").hidden = !s.film;
  $("download").href = media("film") + "?v=" + s.revision;
  $("stop").hidden = !busy;
  $("projects").disabled = $("new").disabled = $("provider").disabled = busy;
  $("startImport").disabled = busy;
  $("keyframe").disabled = busy;
  for (const key of ["bin", "fields", "tracks"]) $(key).inert = busy;
}
async function setProjects() {
  config = await api("projects");
  $("projects").replaceChildren(
    ...config.projects.map((p) => new Option(p.title, p.id)),
  );
  $("modelName").textContent = config.model || "Configure LLM";
}
async function openProject(k) {
  pause();
  await saves.catch(() => {});
  const data = await api("project/" + k);
  pid = k;
  loopShot = false;
  boardsOnly = !Object.keys(data.takes || {}).length;
  s = data.state;
  takes = data.takes || {};
  track = pos = 0;
  epoch++;
  selected = firstImage();
  $("projects").value = k;
  history = [];
  future = [];
  tab = s.shots.length ? "shot" : "brief";
  window.history.replaceState(null, "", "?id=" + pid);
  $("video").pause();
  notify();
  observe(data.job);
}
async function newProject() {
  await saves;
  const k = (await api("projects", {})).id;
  await setProjects();
  await openProject(k);
}
function observe(job) {
  busy = !!job.busy;
  draw();
  status(job.message || "Saved", job.error);
  if (job.candidate && config.image_lab) reviewFrame(job.candidate);
  if (busy) {
    const active = epoch;
    const poll = async () => {
      if (epoch !== active) return;
      try {
        const data = await api(projectPath());
        if (epoch !== active) return;
        if (data.job.busy) {
          status(data.job.message);
          setTimeout(poll, 1600);
          return;
        }
        if (s.revision !== data.state.revision) remember();
        s = data.state;
        takes = data.takes || {};
        tab = s.shots.length ? "shot" : "brief";
        track = data.job.index ?? track;
        pos = begin(track);
        if (!data.job.error && ["render", "render-shot"].includes(data.job.action)) boardsOnly = false;
        observe(data.job);
        followPlayhead();
      } catch (e) {
        error(e);
        setTimeout(poll, 3500);
      }
    };
    setTimeout(poll, 1000);
  }
}
async function run(action) {
  if (busy) return;
  if (!["render","render-shot"].includes(action) && !config.model) {
    $("provider").click();
    return;
  }
  if (
    action === "plan" &&
    s.shots.length &&
    !confirm("Replace the current cut with a fresh agent plan?")
  )
    return;
  if (
    action === "direct" &&
    beatFields.some((k) => s.shots[track][k].trim()) &&
    !confirm(
      "Rewrite just this shot’s motion and sound? Its timing and images stay fixed.",
    )
  )
    return;
  pause();
  busy = true;
  controls();
  $("stop").hidden = true;
  try {
    await saves;
    const job = await api(projectPath() + "/" + action, {
      revision: s.revision,
      index: track,
    });
    observe(job);
  } catch (e) {
    busy = false;
    controls();
    error(e);
  }
}
const droppedPath = new WeakMap();
const filePath = (f) => droppedPath.get(f) || f.webkitRelativePath || f.name;
const isImage = (f) => /\.(webp|png|jpe?g)$/i.test(f.name);

async function readFolder(entries) {
  const images = [];
  for (const entry of entries) {
    if (entry.isDirectory) {
      const reader = entry.createReader();
      // Chromium may return only 100 children in one call.
      for (;;) {
        const page = await new Promise((ok, fail) => reader.readEntries(ok, fail));
        if (!page.length) break;
        images.push(...(await readFolder(page)));
      }
    } else if (entry.isFile && isImage(entry)) {
      const file = await new Promise((ok, fail) => entry.file(ok, fail));
      droppedPath.set(file, entry.fullPath);
      images.push(file);
    }
  }
  return images;
}

async function upload(files, kind, entries) {
  if (busy) return;
  pause();
  busy = true;
  controls();
  $("stop").hidden = true;
  try {
    if (entries) {
      status("Reading folder…");
      try {
        files = await readFolder(entries);
      } catch {
        throw Error("Could not read the entire folder. Try Import folder.");
      }
    }
    const voices = kind === "voices";
    const list = Array.from(files)
      .filter((f) => voices ? /\.wav$/i.test(f.name) : isImage(f))
      .sort((a, b) => a.name.localeCompare(b.name, "en", { numeric: true }) ||
        filePath(a).localeCompare(filePath(b), "en", { numeric: true }));
    if (!list.length)
      throw Error(voices ? "Choose a WAV file named for a speaker" :
        "No PNG, JPEG or WebP files found. For folders, try Import folder.");
    await saves;
    history = [];
    future = [];
    for (const [i, f] of list.entries()) {
      status("Importing " + (i + 1) + " / " + list.length);
      const group =
        kind ||
        (/(?:^|\/)(references|refs)\//i.test(filePath(f)) ? "refs" : "keys");
      const q = new URLSearchParams({
        revision: s.revision,
        name: f.name,
        kind: group,
      });
      try {
        s = await api(projectPath() + "/upload?" + q, f);
        takes = s.takes || {}; delete s.takes;
      } catch (e) {
        throw Error("Imported " + i + "/" + list.length + " · " + filePath(f) + " · " + e.message);
      }
    }
    if (voices) {
      status(
        "Voice references saved · Matching dialogue uses the speaker’s WAV",
      );
      $("library").scrollTop = 0;
    } else {
      status("Imported " + list.length + " images");
      selected = s.assets[s.assets.length - list.length].id;
      tab = "asset";
    }
  } catch (e) {
    error(e);
  } finally {
    $("projects").disabled = $("new").disabled = false;
    busy = false;
    draw();
  }
}
function dropZone(node, fn) {
  node.ondragover = (e) => {
    e.preventDefault();
    node.classList.add("over");
  };
  node.ondragleave = () => node.classList.remove("over");
  node.ondrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    node.classList.remove("over");
    if (!busy) fn(e.dataTransfer.files.length ? null : dragged, e);
    dragged = null;
  };
}
function draggable(node, value) {
  node.draggable = true;
  node.ondragstart = (e) => {
    dragged = value;
    e.dataTransfer.setData("text/plain", JSON.stringify(value));
  };
  node.ondragend = () => {
    dragged = null;
    document
      .querySelectorAll(".over")
      .forEach((e) => e.classList.remove("over"));
  };
}
let voicePlayer;
$("voiceFiles").onchange = (event) => {
  upload([...event.target.files], "voices");
  event.target.value = "";
};
function voiceLibrary() {
  const group = el("div"),
    title = el("div", "binTitle");
  group.id = "voices";
  const voices = s.assets.filter((a) => a.kind === "voices");
  const add = button("+ Add", () => $("voiceFiles").click());
  add.id = "addVoice";
  add.title = "Add a WAV named for a speaker, such as Alex.wav";
  title.append(
    el("b", "", "Voice references"),
    el("span", "", voices.length),
    el("div", "space"),
    add,
  );
  group.append(title);
  dropZone(group, (d, e) => {
    if (!d) upload(e.dataTransfer.files, "voices");
  });
  if (!voices.length) {
    group.append(
      button(
        "Drop a WAV · e.g. Alex.wav",
        () => $("voiceFiles").click(),
        "drop",
      ),
    );
  }
  for (const a of voices) {
    const row = el("div", "voiceRow");
    const play = button(
      "▶",
      async () => {
        if (voicePlayer && !voicePlayer.paused) {
          const current =
            voicePlayer.src === new URL(media(a.id), location).href;
          voicePlayer.pause();
          if (current) return;
        }
        pause();
        $("video").pause();
        const player = new Audio(media(a.id));
        voicePlayer = player;
        player.onplay = () => (play.textContent = "Ⅱ");
        player.onpause = player.onended = () => (play.textContent = "▶");
        try {
          await player.play();
        } catch (e) {
          error(e);
        }
      },
      "playVoice",
    );
    play.title = "Preview " + a.name;
    play.setAttribute("aria-label", "Preview voice for " + a.label);
    const input = el("input");
    input.value = a.label;
    input.maxLength = 64;
    input.setAttribute("aria-label", "Speaker for " + a.name);
    input.title = "Match the speaker in the dialogue · " + a.name;
    input.onchange = () => {
      const name = input.value.trim();
      if (
        !/^[\p{L}\p{N}_][\p{L}\p{N}_’'-]*$/u.test(name) ||
        voices.some(
          (v) => v !== a && v.label.toLowerCase() === name.toLowerCase(),
        )
      ) {
        input.value = a.label;
        return status("Use one unique speaker name per WAV", true);
      }
      edit(() => (a.label = name));
    };
    const remove = button(
      "×",
      () => edit(() => (s.assets = s.assets.filter((v) => v.id !== a.id))),
      "removeVoice",
    );
    remove.title = "Remove voice for " + a.label;
    remove.setAttribute("aria-label", remove.title);
    row.append(play, input, el("span", "", "WAV"), remove);
    group.append(row);
  }
  return group;
}
function library() {
  voicePlayer?.pause();
  const lib = $("library");
  lib.replaceChildren(voiceLibrary());
  for (const kind of ["keys", "refs"]) {
    const group = el("div"),
      title = el("div", "binTitle"),
      tiles = el("div", "tiles");
    group.id = kind;
    const items = s.assets.filter((a) => a.kind === kind);
    const add = () => {
      $("files").dataset.kind = kind;
      $("files").click();
    };
    title.append(
      el("b", "", kind === "keys" ? "Keyframes" : "References"),
      el("span", "", items.length),
      el("div", "space"),
      button("+ Add", add),
    );
    if (!items.length)
      tiles.append(
        button(
          "Drop " +
            (kind === "keys" ? "keyframes" : "reference sheets") +
            " here",
          add,
          "drop",
        ),
      );
    for (const [i, a] of items.entries()) {
      const tile = button(
        "",
        () => {
          pause();
          selected = a.id;
          tab = "asset";
          library();
          inspector();
          preview();
        },
        "tile" + (a.id === selected ? " selected" : ""),
      );
      tile.title = a.name;
      tile.dataset.k = a.id;
      tile.append(img(a.id), el("span", "", a.label));
      if (kind === "keys" || a.pin)
        tile.append(el("em", "", kind === "keys" ? pad(i + 1) : "All"));
      draggable(tile, { asset: a.id });
      dropZone(tile, (d, e) => {
        if (!d) return upload(e.dataTransfer.files, kind);
        if (!d.asset || asset(d.asset).kind !== kind || d.asset === a.id)
          return;
        edit(() =>
          move(s.assets, s.assets.indexOf(asset(d.asset)), s.assets.indexOf(a)),
        );
      });
      tiles.append(tile);
    }
    group.append(title, tiles);
    lib.append(group);
    dropZone(group, (d, e) => {
      if (!d) upload(e.dataTransfer.files, kind);
    });
  }
}
function move(arr, from, to) {
  arr.splice(to, 0, ...arr.splice(from, 1));
}
function sharedOpening(i, keys) {
  return i > 0 && keys.length > 1 && s.shots[i - 1].keys.at(-1) === keys[0];
}
function storyKeys(i, keys) {
  return sharedOpening(i, keys) ? keys.slice(1) : keys;
}
function voiceForShot(i, keys) {
  const speaker = storyKeys(i, keys)
    .map(
      (k) =>
        asset(k).label.normalize("NFKC").match(
          /([\p{L}\p{N}_’'-]+)\s+(?:says|asks|shouts|yells|whispers)[,:]?\s*[“"]/u,
        )?.[1],
    )
    .find(Boolean);
  if (speaker) {
    const match = s.assets.find(
      (a) =>
        a.kind === "voices" && a.label.toLowerCase() === speaker.toLowerCase(),
    );

    return { speaker, match };
  }
  return {};
}
// A WAV can arrive after a motion link was enabled. Keep the link editable.
function motionConflict(c, i) {
  return !!(c?.motion_from && voiceForShot(i, c.keys).match);
}
function motionHint(i) {
  return "Turn off Motion Context for shot " + pad(i + 1);
}
function voiceCell(i, keys) {
  const { speaker, match } = voiceForShot(i, keys);
  const cell = el("div", "voiceCell");
  if (match) {
    cell.classList.add("matched");
    const wave = el("span", "wave");
    wave.setAttribute("aria-hidden", "true");
    for (const height of [5, 11, 16, 8, 13, 5]) {
      const bar = el("i");
      bar.style.height = height + "px";
      wave.append(bar);
    }
    cell.append(wave, el("span", "voiceName", match.label));
    cell.title = "Voice reference · " + match.label + " · " + match.name;
  } else {
    if (speaker) cell.classList.add("missing");
    const hint = speaker ? speaker + " · No WAV" : "No dialogue";
    cell.append(el("span", "voiceName", hint));
    cell.title = speaker ? "Add a matching WAV for " + speaker : hint;
  }
  cell.setAttribute("aria-label", "Shot " + (i + 1) + " · " + cell.title);
  return cell;
}
function multipleLines(i, keys) {
  return (
    storyKeys(i, keys).filter((k) => /["“]/.test(asset(k).label)).length > 1
  );
}
function attach(i, k, first = false) {
  const c = s.shots[i],
    kind = asset(k).kind;
  if (c[kind].includes(k)) return;
  if (
    kind === "keys" &&
    multipleLines(i, first ? [k, ...c.keys] : [...c.keys, k])
  ) {
    status("Keep dialogue on separate shots", true);
    return;
  }
  if (
    (kind === "keys" && c.keys.length === 3) ||
    c.keys.length + c.refs.length === 9
  ) {
    status("Limit per shot · 3 keyframes / 9 images total", true);
    return;
  }
  if (kind === "keys" && !approveReset(c)) return;
  edit(() => {
    if (kind === "keys") Object.assign(c, blankBeats());
    if (first && kind === "keys") c.keys.unshift(k);
    else c[kind].push(k);
    track = i;
    tab = "shot";
    pos = begin(i);
  });
}
function newShot(k) {
  if (asset(k).kind !== "keys") return;
  edit(() => {
    track = s.shots.length;
    pos = total();
    tab = "shot";
    s.shots.push({
      id: id(),
      keys: [k],
      refs: s.assets
        .filter((a) => a.kind === "refs" && a.pin)
        .slice(0, 8)
        .map((a) => a.id),
      camera: "Manual shot",
      frames: 90,
      ...blankBeats(),
    });
  });
}
function field(title, value, rows, fn, limit = 800) {
  const label = el("label", "", title);
  const input = el(rows ? "textarea" : "input");
  if (rows) input.rows = rows;
  input.maxLength = limit;
  input.value = value;
  input.onchange = () => {
    if (
      /[<>]/.test(input.value) ||
      (!input.value.trim() &&
        ["Name", "Rough idea + dialogue", "Project name"].includes(title))
    ) {
      status("Use plain text without angle brackets", true);
      input.value = value;
      return;
    }
    fn(input.value.trim());
    value = input.value;
  };
  label.append(input);
  return label;
}
function approveReset(...cuts) {
  return (
    !cuts.some((c) => beatFields.some((k) => c[k].trim())) ||
    confirm(
      "This changes the shot layout. Clear its motion and sound so you can write it again?",
    )
  );
}
function mergeNext() {
  const a = s.shots[track],
    b = s.shots[track + 1];
  if (!b) return;
  const keys = [...new Set([...a.keys, ...b.keys])],
    refs = [...new Set([...a.refs, ...b.refs])];
  if (keys.length > 3 || keys.length + refs.length > 9)
    return status("Too many images to merge", true);
  if (multipleLines(track, keys))
    return status("Keep dialogue on separate shots", true);
  if (!approveReset(a, b)) return;
  edit(() => {
    Object.assign(a, {
      keys,
      refs,
      frames: snap(a.frames + b.frames),
      ...blankBeats(),
      camera: "Connect the layouts in a single continuous take.",
    });
    s.shots.splice(track + 1, 1);
    pos = begin(track);
  });
}
function splitLast() {
  const c = s.shots[track];
  if (c.keys.length < 2 || !approveReset(c)) return;
  edit(() => {
    const n = c.keys.length,
      frames = snap(c.frames / n);
    const other = {
      ...structuredClone(c),
      id: id(),
      keys: [c.keys.pop()],
      frames,
      camera: "Develop this layout as its own shot.",
    };
    c.frames = snap(c.frames - frames);
    Object.assign(other, blankBeats());
    Object.assign(c, blankBeats());
    c.camera = "Follow the selected layouts.";
    s.shots.splice(track + 1, 0, other);
    pos = begin(track);
  });
}
async function promptPreview() {
  await saves;
  const data = await api(projectPath() + "/prompt", {
    index: track,
    revision: s.revision,
  });
  const box = el("dialog");
  box.style.width = "min(720px,90vw)";
  box.append(el("h2", "", "Shot " + pad(track + 1) + " · H3 prompt"));
  for (const [k, v] of Object.entries(data.prompt)) {
    box.append(el("b", "", k.replaceAll("_", " ")), el("p", "", v));
  }
  box.append(button("Close", () => box.close()));
  box.onclose = () => box.remove();
  document.body.append(box);
  box.showModal();
  box.scrollTop = 0;
}
function inspector() {
  const area = $("fields");
  area.replaceChildren();
  area.scrollTop = 0;
  for (const k of ["shot", "asset", "brief"])
    $(k + "Tab").classList.toggle("active", tab === k);
  if (tab === "brief") {
    area.append(
      field(
        "Project name",
        s.title,
        0,
        (v) => edit(() => (s.title = v), false),
        100,
      ),
      field(
        "Director’s brief",
        s.brief,
        6,
        (v) => edit(() => (s.brief = v), false),
        2000,
      ),
      el(
        "small",
        "",
        "Set the story and style for the whole project.",
      ),
    );
    return;
  }
  if (tab === "asset") {
    const a = asset(selected);
    if (!a) {
      area.append(el("small", "", "Choose an image in the media bin."));
      return;
    }
    const ref = a.kind === "refs";
    area.append(
      field(
        ref ? "Name" : "Rough idea + dialogue",
        a.label,
        ref ? 0 : 4,
        (v) => {
          edit(() => (a.label = v), false);
          library();
          timeline();
          preview();
        },
        ref ? 64 : 1000,
      ),
    );
    if (ref)
      area.append(
        button(
          a.pin ? "✓ Pinned to every new shot" : "Pin to all on next plan",
          () => edit(() => (a.pin = !a.pin)),
        ),
        el(
          "p",
          "",
          "The agent compares the first three sheets visually. Name other references in the idea or pin them for new shots.",
        ),
      );
    else
      area.append(
        button("＋ New shot", () => newShot(a.id)),
      );
    if (s.shots.length)
      area.append(
        button("Add to shot " + pad(track + 1), () => attach(track, a.id)),
      );
    if (!ref && s.shots.length && !s.shots[track].keys.includes(a.id)) {
      area.append(button("Use as opening", () => attach(track, a.id, true)));
    }
    if (a.generation) {
      const detail = el("details");
      detail.append(
        el("summary", "", "Image prompt"),
        el("p", "", a.generation.reason),
        el("p", "", a.generation.prompt),
      );
      area.append(detail);
    }
    const remove = button(
      "Remove from bin",
      () =>
        edit(() => {
          s.assets = s.assets.filter((x) => x !== a);
          selected = firstImage();
        }),
      "danger",
    );
    remove.disabled = s.shots.some((c) => c[a.kind].includes(a.id));
    remove.title = "Remove from shots first";
    area.append(el("p"), remove);
    return;
  }
  const c = s.shots[track];
  if (!c) {
    area.append(
      el("small", "", "Plan the timeline or select a keyframe to add a shot."),
    );
    return;
  }
  const row = el("div", "row shotHeading");
  const tools = el("div", "row");
  const remove = button("Remove shot", () => edit(() => {
    s.shots.splice(track, 1);
    pos = begin(track);
  }), "danger");
  const disclosure = (title) => {
    const pane = el("details", "shotPane");
    pane.append(el("summary", "", title));
    pane.ontoggle = () => {
      if (!pane.open) return;
      for (const other of area.querySelectorAll(".shotPane")) {
        if (other !== pane) other.open = false;
      }
      area.scrollTop += pane.getBoundingClientRect().top - area.getBoundingClientRect().top;
    };
    return pane;
  };
  const promptPane = el("section");
  promptPane.id = "shotPrompt";
  promptPane.setAttribute("aria-label", "H3 prompt");
  const refsPane = disclosure("References · " + c.refs.length);
  const toolsPane = disclosure("Shot tools");
  const shotTitle = el("b", "", "Shot " + pad(track + 1));
  row.append(shotTitle, el("div", "space"));
  const duration = field(
    "Seconds",
    (c.frames / 24).toFixed(2),
    0,
    (v) => {
      if (!Number.isFinite(+v) || +v <= 0) {
        inspector();
        return;
      }
      edit(() => {
        c.frames = snap(+v * 24);
        pos = begin(track);
      });
    },
  );
  duration.lastChild.type = "number";
  duration.lastChild.step = "0.1";
  duration.className = "timeField";
  duration.title = c.frames + " frames at 24 fps";
  row.append(duration);
  const edits = el("div", "row");
  const merge = button("Merge next", mergeNext),
    split = button("Split last", splitLast);
  merge.disabled = track + 1 >= s.shots.length;
  split.disabled = c.keys.length < 2;
  const previewButton = button("Full H3 prompt ↗", () => promptPreview().catch(error));
  previewButton.id = "previewPrompt";
  previewButton.disabled = previewButton.hidden = !ready(c);
  const direct = button(
    ready(c) ? "Rewrite shot" : "Write shot",
    () => run("direct"),
    "primary",
  );
  direct.id = "writeShot";
  direct.title = "Write only this shot using adjacent frames for continuity";
  tools.append(merge, split, remove);
  toolsPane.append(tools);
  edits.classList.add("promptActions");
  edits.append(el("b", "", "H3 prompt"), el("div", "space"), direct);
  area.append(row);
  const idea = el(
    "div",
    "idea",
    storyKeys(track, c.keys)
      .map((k) => asset(k).label)
      .join("  →  "),
  );
  idea.title = idea.textContent;
  area.append(idea);
  const anchors = el("div", "anchors");
  area.append(anchors);
  const { speaker, match } = voiceForShot(track, c.keys);
  if (speaker) {
    const tag = el(
      "small",
      "voiceTag",
      match
        ? "Voice reference · " + match.label
        : "Voice · " + speaker + " · No WAV",
    );
    tag.title = match ? match.name : "Add a matching WAV in Voice references";
    refsPane.append(tag);
  }
  const shared = sharedOpening(track, c.keys);
  for (const kind of ["keys", "refs"]) {
    const chips = el("div", "row");
    for (const [i, k] of c[kind].entries()) {
      const b = button(
        "",
        () => {
          if (kind === "refs" || (c.keys.length > 1 && approveReset(c)))
            edit(() => {
              c[kind].splice(i, 1);
              if (kind === "keys") Object.assign(c, blankBeats());
            });
        },
        "chip",
      );
      const removable = kind === "refs" || c.keys.length > 1;
      b.title = asset(k).label + (removable ? " · Remove" : "");
      b.append(
        img(k),
        el(
          "span",
          "",
          (kind === "keys"
            ? shared && !i
              ? "Shared"
              : c.keys.length === 1 ? "Frame" : !i ? "Start" : i === c.keys.length - 1 ? "End" : "Mid"
            : asset(k).label) + (removable ? " ×" : ""),
        ),
      );
      chips.append(b);
    }
    if (!chips.children.length)
      chips.append(el("small", "", "Drop a reference onto the Images track"));
    if (kind === "keys") {
      chips.setAttribute("aria-label", "Keyframes");
      anchors.prepend(chips);
    } else refsPane.prepend(chips);
  }
  area.append(promptPane, refsPane, toolsPane);
  toolsPane.prepend(
    field(
      "Camera · shot direction",
      c.camera,
      3,
      (v) => edit(() => (c.camera = v), false),
      600,
    ),
  );
  const sections = el("div", "tabs");
  promptPane.append(edits, sections);
  const names = { opening: "Opening", middle: "Action", ending: "Ending", sound: "Sound" };
  const selectBeat = (k) => {
    for (const item of sections.children) {
      const selected = item.dataset.beat === k;
      item.classList.toggle("active", selected);
      item.setAttribute("aria-pressed", String(selected));
      $(item.getAttribute("aria-controls")).hidden = !selected;
    }
  };
  for (const k of beatFields) {
    const input = field(names[k], c[k], 5, (v) =>
      edit(() => (c[k] = v), false),
    ).lastChild;
    input.id = "prompt-" + k;
    input.setAttribute("aria-label", names[k] + " prompt");
    input.placeholder = "Write this shot with the agent or enter your own " + names[k].toLowerCase() + " here.";
    const choose = button(names[k], () => selectBeat(k));
    choose.dataset.beat = k;
    choose.setAttribute("aria-controls", input.id);
    sections.append(choose);
    promptPane.append(input);
  }
  selectBeat("middle");
  promptPane.append(previewButton);
}

function showJoin(i, trigger) {
  pause();
  const dialog = $("junction"), left = s.shots[i - 1], right = s.shots[i];
  const last = left.keys.at(-1), active = !!right.motion_from;
  const { match } = voiceForShot(i, right.keys);
  const tile = (shot, number) => {
    const panel = el("div"), strip = el("div", "ends");
    strip.append(img(shot.keys[0]));
    if (shot.keys.length > 1) strip.append(img(shot.keys.at(-1)));
    panel.append(strip, el("b", "", "Shot " + pad(number)));
    return panel;
  };
  $("pair").replaceChildren(tile(left, i), el("span", "", "→"), tile(right, i + 1));
  const toggle = $("motion");
  toggle.setAttribute("aria-checked", String(active));
  toggle.disabled = !!match && !active;
  $("motionHelp").textContent = match
    ? "This shot has a voice reference. Tela cannot use both."
    : "Continue the movement from shot " + pad(i) + " into shot " + pad(i + 1) + ".";
  toggle.onclick = () => {
    dialog.close();
    edit(() => {
      if (active) delete right.motion_from;
      else right.motion_from = left.id;
    });
  };
  const reuse = $("reuse");
  reuse.hidden = right.keys.includes(last);
  reuse.disabled = right.keys.length >= 3 || right.keys.length + right.refs.length >= 9;
  reuse.textContent = "Start " + pad(i+1) + " with the last frame of " + pad(i);
  reuse.onclick = () => {
    dialog.close();
    attach(i, last, true);
  };
  const rect = trigger.getBoundingClientRect();
  dialog.showModal();
  dialog.style.left = Math.max(8, Math.min(innerWidth-dialog.offsetWidth-8,
    rect.left + (rect.width-dialog.offsetWidth)/2)) + "px";
  dialog.style.top = Math.max(8, rect.top-dialog.offsetHeight-9) + "px";
}
$("junction").onclick = (e) => {
  const d = e.currentTarget, r = d.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
    d.close();
};
function junction(i, c) {
  const active = !!c.motion_from;
  const conflict = motionConflict(c, i);
  const seam = el("div", "seam");
  const name = "Shot " + pad(i) + " → " + pad(i+1);
  const label = active ? "Motion →" : "Cut";
  const link = button(conflict ? "Check link" : label, () => showJoin(i, link));
  link.title = name + " · Motion Context " + (active ? "on" : "off");
  link.setAttribute("aria-haspopup", "dialog");
  link.setAttribute("aria-label", link.title);
  link.className = conflict ? "conflict" : active ? "linked" : "";
  seam.append(link);
  return seam;
}
function timeline() {
  const rail = $("rail"),
    n = total(),
    viewport = $("scroll");
  const shortest = s.shots.reduce((min, c) => Math.min(min, c.frames), Infinity);
  const px = Math.max((n * 96) / shortest, Math.max(viewport.clientWidth - 1, n * 0.65) * zoom);
  $("tracks").classList.toggle("hasShots", n > 0);
  $("imageLabel").textContent = n ? "Images" : "Refs";
  rail.replaceChildren();
  rail.style.width = px + "px";
  $("stats").textContent =
    s.shots.length +
    (s.shots.length === 1 ? " shot · " : " shots · ") +
    (n / 24).toFixed(1) +
    " s";
  $("length").textContent = tc(n);
  const ruler = el("div", "ruler"),
    clips = el("div"),
    links = el("div");
  clips.id = "clips";
  links.id = "links";
  const voices = el("div");
  voices.id = "voiceLinks";
  rail.append(ruler, clips, links, voices);
  const tick =
    [1, 2, 5, 10, 15, 30, 60].find((t) => (t * 24 * px) / n > 48) || 120;
  ruler.style.setProperty("--tick", (tick * 24 * px) / n / 5 + "px");
  for (let j = 0; j < n; j += tick * 24) {
    const t = el("span", "", tc(j).slice(0, 5));
    t.style.left = (j / n) * 100 + "%";
    ruler.append(t);
  }
  ruler.onpointerdown = (e) => {
    e.preventDefault();
    pause();
    ruler.setPointerCapture(e.pointerId);
    const scrub = (ev) => {
      const frame = Math.floor(
        ((ev.clientX - rail.getBoundingClientRect().left) * n) / px,
      );
      seek(frame);
    };
    ruler.onpointermove = scrub;
    ruler.onlostpointercapture = () => (ruler.onpointermove = null);
    scrub(e);
  };
  if (n === 0) {
    const hint = el("span", "", "Drop a keyframe here or choose Plan timeline");
    hint.id = "hint";
    clips.append(hint);
  }
  dropZone(clips, (d) => {
    if (d?.asset) newShot(d.asset);
  });
  for (const [i, c] of s.shots.entries()) {
    const clip = el(
        "div",
        "clip" + (track === i ? " active" : "") + (ready(c) ? "" : " pending"),
      ),
      link = el("div", "link"),
      voice = voiceCell(i, c.keys);
    clip.style.width = link.style.width = voice.style.width = (100 * c.frames) / n + "%";
    const strip = el("div", "strip"),
      legend = el("div", "legend"),
      handle = el("div", "handle");
    c.keys.forEach((k) => strip.append(img(k)));
    const shotLabel = asset(storyKeys(i, c.keys)[0]).label;
    legend.append(
      el("span", "", shotLabel),
      el("strong", "", (c.frames / 24).toFixed(1) + "s"),
    );
    clip.append(strip, el("em", "", pad(i + 1)), legend, handle);
    if (i) clips.append(junction(i, c));
    clip.title = (c.motion_from ? "Motion context from shot " + pad(i) + " · " : "") + c.camera;
    const choose = () => {
      pause();
      seek(begin(i));
      $("fields").scrollTop = 0;
    };
    clip.onclick = link.onclick = voice.onclick = choose;
    clip.tabIndex = 0;
    clip.setAttribute("role", "button");
    clip.setAttribute("aria-label", "Shot " + (i + 1) + " · " + shotLabel);
    clip.onkeydown = (e) => {
      if (e.key === "Enter") choose();
    };
    handle.title = "Drag to change duration";
    for (const k of c.refs) link.append(img(k), el("span", "", asset(k).label));
    link.title =
      c.refs.map((k) => asset(k).label).join(", ") || "Drop a reference here";
    if (!c.refs.length) {
      link.classList.add("noImages");
      link.append(el("span", "", "No image refs"));
    }
    clip.setAttribute("aria-label", clip.getAttribute("aria-label") +
      " · Images · " + (c.refs.length ? link.title : "None") + " · " + voice.title);
    voices.append(voice);
    clips.append(clip);
    links.append(link);
    draggable(clip, { shot: i });
    for (const node of [clip, link])
      dropZone(node, (d, e) => {
        const rect = node.getBoundingClientRect();
        if (d?.asset)
          attach(i, d.asset, e.clientX - rect.left < rect.width / 2);
        else if (d?.shot !== undefined && d.shot !== i)
          edit(() => {
            move(s.shots, d.shot, i);
            track = i;
            pos = begin(i);
            tab = "shot";
          });
      });
    handle.onclick = (e) => e.stopPropagation();
    handle.onpointerdown = (e) => {
      pause();
      e.stopPropagation();
      e.preventDefault();
      clip.draggable = false;
      const start = e.clientX;
      let frames = c.frames;
      handle.setPointerCapture(e.pointerId);
      handle.onpointermove = (ev) => {
        frames = snap(c.frames + ((ev.clientX - start) * n) / px);
        clip.style.width = link.style.width = voice.style.width = (100 * frames) / n + "%";
        legend.lastChild.textContent = (frames / 24).toFixed(1) + "s";
      };
      handle.onlostpointercapture = () => {
        clip.draggable = true;
        handle.onpointermove = null;
        if (frames !== c.frames)
          edit(() => {
            c.frames = frames;
            track = i;
            pos = begin(i);
            tab = "shot";
          });
      };
    };
  }
  const head = el("div");
  head.id = "head";
  head.hidden = !n;
  rail.append(head);
  pointer();
  followPlayhead();
}
function pointer() {
  $("clock").textContent = tc(pos);
  if ($("head"))
    $("head").style.left = (total() ? (pos / total()) * 100 : 0) + "%";
}
// The playhead is always in project frames. Each take has its own local clock.
let takes = {}, boardsOnly = true, loopShot = false;
let monitorKey = "", generation = 0, raf = 0;
const inAsset = () => tab === "asset";
const inTimeline = () => !inAsset() && !boardsOnly;
function paintTools() {
  const c = s.shots[track], info = takes[c?.id];
  $("loopShot").hidden = !c || inAsset();
  $("loopShot").setAttribute("aria-pressed", String(loopShot));
  const list = $("takeList");
  list.hidden = !inTimeline() || !info || info.options.length < 2;
  list.disabled = busy;
  if (!list.hidden && list._info !== info) {
    list.replaceChildren(...info.options.map(t => new Option("Take " + pad(t.number), t.key)));
    list.value = info.current;
    list._info = info;
  }
  const render = $("renderShot");
  render.hidden = !c || inAsset() || (boardsOnly && !!info);
  const conflict = motionConflict(c, track);
  render.disabled = busy || !c || !ready(c) || conflict || !!(c.motion_from && !takes[c.motion_from]);
  render.textContent = info ? "+ New take" : "Render shot";
  render.title = conflict ? motionHint(track) :
    !c || !ready(c) ? "Write this shot’s prompt first" :
    c.motion_from && !takes[c.motion_from] ? "Render shot " + pad(track) + " first" :
    info ? "Render a new version of this shot" : "Render only this shot";
  for (const [i, e] of document.querySelectorAll(".clip").entries()) {
    e.classList.toggle("hasVideo", !!takes[s.shots[i]?.id]);
  }
}
function preview() {
  const c = s.shots[track], key = inTimeline() && takes[c?.id]?.current;
  const k = inAsset() ? selected : c?.keys[Math.min(c.keys.length-1,
    Math.floor(Math.max(0, pos-begin(track)) * c.keys.length / c.frames))] || selected;
  const clip = key ? "take-" + key : "";
  const title = inAsset() && asset(k) ? asset(k).label :
    c ? "Shot " + pad(track+1) + (inTimeline() && !key ? " · Pending" : "") : s.title;
  $("monitorTitle").textContent = title;
  $("monitorTitle").title = c?.camera || title;
  document.querySelectorAll(".tile").forEach(t => t.classList.toggle("selected", t.dataset.k === k));
  for (const [id, on] of [["movie",inTimeline()],["source",!inTimeline()]]) {
    $(id).classList.toggle("active",on);
    $(id).setAttribute("aria-pressed",String(on));
  }
  $("empty").hidden = !!clip || !!k;
  const still = $("still"), v = $("video");
  const url = clip ? media(clip) : "";
  if (monitorKey !== url) {
    monitorKey = url;
    v.pause();
    // Keep the outgoing frame visible while the browser loads the next take.
    if (url && !v.hidden && v.readyState >= 2) {
      const frame = document.createElement("canvas");
      frame.width = v.videoWidth;
      frame.height = v.videoHeight;
      frame.getContext("2d").drawImage(v, 0, 0);
      v.poster = frame.toDataURL("image/jpeg", 0.93);
    } else if (!url || v.hidden) {
      v.removeAttribute("poster");
    }
    if (url) v.src = url;
    else { v.removeAttribute("src"); v.load(); }
  }
  v.hidden = !url;
  v.controls = false;
  v.loop = loopShot && !!key;
  still.hidden = !!clip || !k;
  if (!still.hidden && still.getAttribute("src") !== media(k)) still.src = media(k);
  if (url && !playing) v.currentTime = Math.max(0,pos-begin(track))/24;
  const refs = $("boardRefs");
  refs.replaceChildren();
  refs.hidden = !boardsOnly || !c || inAsset();
  if (!refs.hidden) {
    const description = el("span","boardCamera",c.camera || asset(k)?.label);
    description.title = description.textContent;
    refs.append(description);
    for (const id of c.refs) {
      const ref = img(id);
      ref.title = ref.alt = asset(id)?.label || "Reference";
      refs.append(ref);
    }
  }
  paintTools();
  pointer();
}
function seek(n) {
  if (!total()) return;
  pos = Math.min(total()-1,Math.max(0,n));
  const i = s.shots.findIndex((c,i) => begin(i)+c.frames>pos);
  if (i !== track || tab !== "shot") {
    track=i;
    tab="shot";
    inspector();
    $("fields").scrollTop=0;
    document.querySelectorAll(".clip").forEach((e,j)=>e.classList.toggle("active",j===i));
  }
  preview();
  followPlayhead();
}

function followPlayhead() {
  if ($("head") && total()) {
    const x = $("head").offsetLeft,
      scroll = $("scroll");
    if (x > scroll.scrollLeft + scroll.clientWidth - 4 || x < scroll.scrollLeft)
      scroll.scrollLeft = Math.max(0, x - 40);
  }
}
function draw() {
  track = Math.min(track, Math.max(0, s.shots.length - 1));
  pos = Math.max(0, Math.min(total() - 1, pos));
  if (!asset(selected)) selected = firstImage();
  if (
    s.shots.length &&
    (pos < begin(track) || pos >= begin(track) + s.shots[track].frames)
  )
    pos = begin(track);
  library();
  inspector();
  timeline();
  preview();
  controls();
}
function pause() {
  generation++;
  cancelAnimationFrame(raf);
  if (playing && !$("video").hidden && s?.shots[track]) {
    pos=begin(track)+Math.min(s.shots[track].frames-1, Math.floor($("video").currentTime*24));
    pointer();
  }
  playing=false;
  $("play").textContent="▶";
  $("video").pause();
}
function switchMode(mode) {
  pause();
  boardsOnly = mode === "board";
  if (total()) seek(pos); else preview();
}
function advance() {
  if (!playing) return;
  const target = loopShot ? begin(track) : begin(track)+s.shots[track].frames;
  pause();
  if (target>=total()) { seek(total()-1); return; }
  seek(target);
  play();
}
function play() {
  if (!total()) return;
  voicePlayer?.pause();
  const v=$("video");

  if (playing) {pause();return;}
  if (pos>=total()-1) seek(loopShot ? begin(track) : 0);
  if (inAsset()) switchMode(boardsOnly ? "board" : "film");
  const c=s.shots[track], offset=begin(track);
  const serial=++generation, start=performance.now(), from=pos;
  playing=true;
  $("play").textContent="Ⅱ";
  const video=!v.hidden;
  if(video) v.play().catch(e=>{
    if(serial===generation) { pause(); error(e); }
  });
  function tick(now) {
    if(serial!==generation || !playing) return;
    const next=video ? offset+Math.min(c.frames-1,Math.floor(v.currentTime*24)) :
      from+Math.max(0,Math.floor((now-start)*.024));
    if(next>=offset+c.frames) {advance();return;}
    if(next!==pos) {
      const after=Math.floor((next-offset)*c.keys.length/c.frames);
      const before=Math.floor((pos-offset)*c.keys.length/c.frames);
      pos=next;
      if(!video && after!==before) preview(); else pointer();
      followPlayhead();
    }
    raf=requestAnimationFrame(tick);
  }
  raf=requestAnimationFrame(tick);
}
$("video").onloadeddata = () => {
  const video = $("video");
  video.removeAttribute("poster");
  // Seeking to the first frame dismisses the poster even in a paused player.
  if (!playing && video.currentTime === 0) video.currentTime = 0;
};
$("video").onended = advance;
$("video").onerror=()=>{ if (monitorKey && $("video").error) {pause();status("This video could not be played. Try rendering the shot again.",true);} };
$("play").onclick=play;
$("source").onclick=()=>switchMode("board");
$("movie").onclick=()=>switchMode("film");
$("loopShot").onclick=()=>{
  loopShot=!loopShot;
  $("video").loop=loopShot && inTimeline() && !$("video").hidden;
  paintTools();
};
$("renderShot").onclick = () => run("render-shot");
$("takeList").onchange = async (event) => {
  if (busy) return;
  const key = event.target.value, index = track, c = s.shots[index];
  const next = s.shots[index+1];
  const wasLinked = next?.motion_from === c.id && !!takes[next.id];
  const focused = event.target === document.activeElement;
  pause();
  busy = true;
  controls();
  try {
    await saves;
    const saved = await api(projectPath()+"/use-take", {revision:s.revision, index, key});
    takes = saved.takes;
    delete saved.takes;
    s = saved;
    status(wasLinked && !takes[next.id]
      ? "Motion changed. Render shot " + pad(index + 2) + " again or switch back to restore it."
      : "Shot " + pad(index+1) + " updated in Film");
  } catch(e) {
    event.target.value = takes[c.id]?.current || "";
    error(e);
  } finally {
    busy = false;
    draw();
    if (focused && document.activeElement === document.body)
      $("takeList").focus({preventScroll:true});
  }
};
function jump(i) {
  pause();
  seek(begin(i));
}
$("next").onclick=()=>jump(Math.min(s.shots.length-1,track+1));
$("back").onclick=()=>jump(Math.max(0,track-1));

$("undo").onclick = () => undo(history, future);
$("redo").onclick = () => undo(future, history);
$("zoom").oninput = (e) => {
  zoom = +e.target.value;
  timeline();
};
let review;
function frameDialog(
  defaultIdea = "",
  at = Math.min(track + 1, s.shots.length),
) {
  if (busy) return;
  if (!config.model || !config.image_url || !config.image_model) {
    $("provider").click();
    return;
  }
  pause();
  $("position").replaceChildren(
    new Option("Start of timeline", "0"),
    ...s.shots.map(
      (c, i) =>
        new Option(
          "After shot " +
            pad(i + 1) +
            " · " +
            asset(c.keys[0]).label.slice(0, 44),
          String(i + 1),
        ),
    ),
  );
  $("position").value = String(at);
  $("idea").value = defaultIdea;
  $("agentNote").textContent =
    config.model +
    " will choose up to three sources and write the prompt for " +
    config.image_model +
    ".";
  showNeighbours();
  $("createFrame").showModal();
  $("idea").focus();
}
function showNeighbours() {
  const i = +$("position").value;
  const area = $("neighbours");
  area.replaceChildren();
  function thumb(key, title) {
    const wrap = el("div");
    wrap.append(img(key), el("span", "", title));
    area.append(wrap);
  }
  if (i) thumb(s.shots[i - 1].keys.at(-1), "Before");
  area.append(el("div", "slot", "New frame"));
  if (i < s.shots.length) thumb(s.shots[i].keys[0], "After");
}
$("position").onchange = showNeighbours;
$("keyframe").onclick = () => frameDialog();
$("cancelFrame").onclick = () => $("createFrame").close();
$("frameForm").onsubmit = async (e) => {
  e.preventDefault();
  const idea = $("idea").value.trim();
  if (!idea || /[<>]/.test(idea)) {
    $("agentNote").textContent = "Enter a scene without angle brackets.";
    return;
  }
  $("createFrame").close();
  busy = true;
  controls();
  $("stop").hidden = true;
  try {
    await saves;
    observe(
      await api(projectPath() + "/keyframe", {
        revision: s.revision,
        index: +$("position").value,
        idea,
      }),
    );
  } catch (e) {
    busy = false;
    controls();
    error(e);
  }
};
function reviewFrame(row) {
  review = row;
  const g = row.generation;
  $("result").src = media(row.id);
  $("reason").textContent = g.reason;
  $("promptText").textContent = g.prompt;
  $("picked").replaceChildren();
  if (!g.sources.length) $("picked").append(el("span", "", "Text only"));
  for (const [i, k] of g.sources.entries()) {
    const block = el("span", "chip");
    block.append(img(k), el("span", "", i + 1 + " · " + asset(k).label));
    block.title = asset(k).label;
    $("picked").append(block);
  }
  $("candidate").querySelector("details").open = false;
  $("candidate").showModal();
  $("candidate").scrollTop = 0;
}
$("candidate").oncancel = (e) => e.preventDefault();
async function resolveFrame(action) {
  if (!review) return;
  const row = review;
  review = null;
  try {
    const saved = await api(
      projectPath() + "/" + (action === "accept" ? "accept" : "discard"),
      { revision: s.revision, id: row.id },
    );
    $("candidate").close();
    if (action === "retry")
      return frameDialog(row.generation.idea, row.generation.position);
    if (action === "accept") {
      remember();
      s = saved; takes=s.takes || {}; delete s.takes;
      track = row.generation.position;
      pos = begin(track);
      selected = row.id;
      tab = "shot";
      draw();
      status("Keyframe added · Direct shot to refine motion and sound");
      document
        .querySelector(".clip.active")
        ?.scrollIntoView({ block: "nearest", inline: "nearest" });
    } else status("Preview discarded");
  } catch (e) {
    $("candidate").close();
    error(e);
  }
}
for (const action of ["accept", "discard", "retry"])
  $(action).onclick = () => resolveFrame(action);

$("startImport").onclick = () => {
  $("files").dataset.kind = "keys";
  $("files").click();
};
// Directory drops anywhere in Media or Preview take precedence over the
// individual picture / voice targets. Capture entries before the drop returns.
for (const panel of [$("bin"), $("monitor")]) {
  panel.addEventListener("dragover", (e) => {
    if (e.dataTransfer.types.includes("Files")) e.preventDefault();
  });
  panel.addEventListener("drop", (e) => {
    const dt=e.dataTransfer;
    if (!dt.types.includes("Files") && !dt.files.length) return;
    e.preventDefault();
    e.stopPropagation();
    document.querySelectorAll(".over").forEach((node) => node.classList.remove("over"));
    if (busy) return;
    const items=Array.from(dt.items || []).filter((item) => item.kind==="file");
    const entries=items.map((item) => item.webkitGetAsEntry?.());
    if (entries.some((entry) => entry?.isDirectory)) {
      if (entries.some((entry) => !entry)) {
        status("Could not read all items. Try Import folder.",true);
        return;
      }
      upload([],undefined,entries);
    } else {
      const kind=e.target.closest("#voices, #refs, #keys")?.id;
      upload(Array.from(dt.files), kind);
    }
  },true);
}
dropZone($("screen"), () => {});
function bundledTela() {
  return config.bundled_tela && !$("externalTela").checked;
}
function externalAddress() {
  return config.server || "http://127.0.0.1:8766";
}
function telaFields() {
  const local = !!bundledTela();
  $("externalOption").hidden = !config.bundled_tela;
  $("localTela").hidden = $("localHint").hidden = !local;
  $("telaServer").hidden = $("externalHint").hidden = local;
  $("tela").disabled = local;
  $("telaModels").disabled = !local;
}
function connectionMessage(message, failed = false) {
  $("connectionStatus").textContent = message;
  $("connectionStatus").classList.toggle("error", failed);
}
$("externalTela").onchange = telaFields;
$("settings").oninput = () => connectionMessage("");
$("provider").onclick = () => {
  $("endpoint").value = config.endpoint;
  $("model").value = config.model;
  $("mode").value = config.mode;
  $("planningLimit").value = config.planning_limit ?? 9;
  $("tela").value = externalAddress();
  $("externalTela").checked = config.tela_mode === "external";
  $("telaModels").value = config.tela_models || "";
  telaFields();
  $("imageUrl").value = config.image_url || "";
  $("imageModel").value = config.image_model || "";
  connectionMessage(config.auth ? "API key from the launcher" : "");
  $("info").showModal();
};
function settings() {
  return {
    base_url: $("endpoint").value.trim(),
    model: $("model").value.trim(),
    mode: $("mode").value,
    planning_limit: $("planningLimit").valueAsNumber,
    tela: bundledTela() ? externalAddress() : $("tela").value.trim(),
    ...(config.bundled_tela && {
      tela_mode: bundledTela() ? "bundled" : "external",
      tela_models: $("telaModels").value.trim().replace(/^"(.*)"$/, "$1"),
    }),
    image_url: $("imageUrl").value.trim(),
    image_model: $("imageModel").value.trim(),
  };
}
$("cancel").onclick = () => $("info").close();
$("info").oncancel = (e) => {
  if ($("test").disabled) e.preventDefault();
};
async function connectionAction(message, action) {
  if ($("test").disabled) return;
  const active = document.activeElement;
  const enabled = [...$("settings").elements].filter(e => !e.disabled && e.tagName !== "OUTPUT");
  for (const control of enabled) control.disabled = true;
  connectionMessage(message);
  try {
    await action();
  } catch (e) {
    connectionMessage(e.message, true);
  } finally {
    for (const control of enabled) control.disabled = false;
    if ($("info").open) active?.focus({ preventScroll: true });
  }
}
$("browseTela").onclick = () => connectionAction("Choose your H3 models folder…", async () => {
  const folder = await api("tela/browse", {});
  if (folder?.path) $("telaModels").value = folder.path;
  connectionMessage(folder?.message || "");
});
$("test").onclick = () => {
  if (!$("settings").reportValidity()) return;
  return connectionAction("Checking connections…", async () => {
    const result = await api("connections/test", settings());
    connectionMessage(result.message, result.ok === false);
  });
};
$("settings").onsubmit = (e) => {
  e.preventDefault();
  return connectionAction("Saving connections…", async () => {
    const result = await api("connections/save", settings());
    if (result.ok === false) throw Error(result.message || "Could not save connections");
    await setProjects();
    $("projects").value = pid;
    $("info").close();
    controls();
    status(result.message || "Connections saved");
  });
};
$("projects").onchange = (e) => openProject(e.target.value).catch(error);
$("new").onclick = () => newProject().catch(error);
for (const k of ["shot", "asset", "brief"])
  $(k + "Tab").onclick = () => {
    tab = k;
    inspector();
    if (k === "asset") pause();
    preview();
  };
for (const k of ["plan", "append", "write", "render"])
  $(k).onclick = () => run(k);
$("stop").onclick = async () => {
  try {
    const job = await api(projectPath() + "/stop", {});
    status(job.message);
  } catch (e) {
    error(e);
  }
};
$("folder").onclick = () => $("directory").click();
for (const k of ["files", "directory"])
  $(k).onchange = (e) => {
    upload([...e.target.files], e.target.dataset.kind);
    e.target.value = "";
  };
document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]")) return;
  if (
    ["INPUT", "TEXTAREA", "SELECT", "BUTTON", "VIDEO"].includes(
      e.target.tagName,
    )
  )
    return;
  if (e.code === "Space") {
    e.preventDefault();
    play();
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    $(e.shiftKey ? "redo" : "undo").click();
  }
});
window.addEventListener("resize", () => {
  if (s) timeline();
});
try {
  await setProjects();
  const start =
    config.projects.find((x) => x.id === params.get("id"))?.id ||
    config.projects[0]?.id;
  if (start) await openProject(start);
  else await newProject();
} catch (e) {
  error(e);
}

// H3 weights belong to the renderer. The planning endpoint has its own model.
{
  const panel = $("weightsPanel"), root = $("weightRoot"), start = $("fetchWeights");
  const status = $("weightStatus"), use = $("useWeights");
  let timer, busy = false, running = false, checked = "";
  function gb(n) { return (n / 1e9).toFixed(1) + " GB"; }
  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle("error", error);
  }
  function reset() {
    clearTimeout(timer);
    checked = "";
    $("weightFiles").replaceChildren();
    $("countWeights").textContent = "Check the selected folder";
    $("diskWeights").textContent = "";
    $("weightProgress").value = 0;
    use.hidden = true;
    start.hidden = false;
    start.disabled = true;
    message("");
  }
  function display(data) {
    const list = $("weightFiles"), total = data.files.reduce((sum,r)=>sum+r.size,0);
    const found = data.files.filter(row=>row.state === "Found").length;
    const complete = found === data.files.length;
    const conflict = data.files.some(row=>row.state.startsWith("Check"));
    running = !!data.active;
    checked = root.value = data.path;
    list.replaceChildren();
    for (const row of data.files) {
      const a = document.createElement("a"), cell = document.createElement("div");
      a.href = row.source; a.rel = "noopener noreferrer"; a.target = "_blank";
      for (const [tag,value] of [["strong",row.label],["small",row.name]]) {
        const node = document.createElement(tag); node.textContent = value; cell.append(node);
      }
      const size = document.createElement("span"), state = document.createElement("em");
      size.textContent = gb(row.size);
      state.textContent = row.state;
      if (row.state === "Found") state.className = "found";
      else if (row.label === data.active) state.textContent = row.have === row.size ? "Verifying" : Math.floor(row.have/row.size * 100) + "%";
      a.append(cell,size,state); list.append(a);
    }
    $("countWeights").textContent = found + " of " + data.files.length + " found";
    $("diskWeights").textContent = gb(data.remaining) + " needed · " + gb(data.free) + " free";
    $("weightProgress").value = (total-data.remaining)/total;
    const low = !complete && data.free < data.remaining + 64*1024**2;
    use.hidden = !complete || running;
    start.hidden = !use.hidden;
    start.textContent = running ? "Pause" : "Download missing";
    start.disabled = !running && (conflict || low);
    message(running ? "Downloading and verifying · " + data.active :
      conflict ? "Check the marked files. Existing weights will not be overwritten." :
      low ? "Choose a folder on a drive with more free space." :
      complete ? "All six files are present. Use this folder, then test connections." :
      data.message || "Only missing files will be downloaded.", !running && (conflict || low || !!data.message && !complete));
  }
  async function update(op) {
    if (busy) return;
    clearTimeout(timer);
    busy = true;
    root.disabled = $("weightBrowse").disabled = $("weightScan").disabled = true;
    start.disabled = true;
    try {
      const data = await api("tela/weights/" + op, {path:root.value});
      display(data);
    } catch (e) {
      running = false; reset(); message(e.message, true);
    } finally {
      busy = false;
      root.disabled = $("weightBrowse").disabled = $("weightScan").disabled = running;
      if (running && panel.open) timer = setTimeout(()=>update("status"), 950);
    }
  }
  $("manageWeights").onclick = () => {
    reset(); root.value = $("telaModels").value;
    panel.showModal(); update("check");
  };
  root.oninput = reset;
  root.onkeydown = e => { if(e.key === "Enter") update("check"); };
  $("weightScan").onclick = () => update("check");
  $("weightBrowse").onclick = async () => {
    try {
      const data = await api("tela/browse", {});
      if (data.path) { root.value = data.path; reset(); update("check"); }
    } catch (e) { message(e.message,true); }
  };
  start.onclick = () => update(running ? "pause" : "download");
  $("weightClose").onclick = () => panel.close();
  panel.onclose = () => { clearTimeout(timer); if (running) $("telaModels").value = checked; };
  use.onclick = () => {
    if (!checked || checked !== root.value) return;
    $("telaModels").value = checked; panel.close(); connectionMessage("H3 files found. Test connections to start Tela.");
  };
}
