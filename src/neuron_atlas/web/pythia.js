const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const experiment = params.get("view") === "experiment";
const api = "/api/v1/susceptibility/";
let run,
  query,
  rows = [],
  selected = [],
  timer;
function node(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function fail(error) {
  $("error").textContent = error.message;
}
async function request(path, download = false) {
  const key = sessionStorage.getItem("pythiaKey");
  const res = await fetch(api + path, {
    headers: key ? { "X-API-Key": key } : {},
  });
  if (res.status === 401) {
    $("auth").hidden = false;
    throw Error("API-Schlüssel erforderlich");
  }
  if (!res.ok)
    throw Error((await res.json()).detail || "Abfrage fehlgeschlagen");
  return download ? res.blob() : res.json();
}
$("auth").onsubmit = (e) => {
  e.preventDefault();
  sessionStorage.setItem("pythiaKey", $("key").value);
  location.reload();
};
async function copy(value) {
  try {
    await navigator.clipboard.writeText(value);
    $("notice").textContent = "Kopiert";
    clearTimeout(timer);
    timer = setTimeout(() => ($("notice").textContent = ""), 1800);
  } catch {
    window.prompt("Zum Kopieren auswählen", value);
  }
}
const visible = (t) =>
  t.replaceAll(" ", "␣").replaceAll("\t", "⇥").replaceAll("\n", "↵");
const share = (r) =>
  (r.count / r.size).toLocaleString("de-DE", {
    style: "percent",
    minimumFractionDigits: 1,
  });
function token(r) {
  const b = node("button", visible(r.token), "token");
  b.title = "Originaltoken kopieren";
  b.onclick = () => copy(r.token);
  return b;
}
function link(id) {
  const url = new URLSearchParams(query);
  url.set("clusters", id);
  const a = node("a", "C" + id);
  a.href = "/pythia?" + url;
  return a;
}
function updateURL() {
  const url = new URLSearchParams(query);
  if (selected.length) url.set("clusters", selected.join(","));
  history.replaceState(null, "", "/pythia?" + url);
}
function showResults() {
  $("hits").textContent = rows.length + " Treffer";
  $("results").replaceChildren();
  for (const r of rows) {
    const tr = $("results").insertRow();
    const label = node("label", "");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = selected.includes(r.cluster);
    cb.setAttribute("aria-label", "C" + r.cluster + " vergleichen");
    cb.onchange = () => {
      selected = cb.checked
        ? [...selected, r.cluster].slice(-2)
        : selected.filter((id) => id !== r.cluster);
      updateURL();
      showResults();
      details().catch(fail);
    };
    label.append(cb);
    tr.insertCell().append(label);
    tr.insertCell().append(token(r));
    tr.insertCell().append(link(r.cluster));
    tr.insertCell().textContent = r.count;
    tr.insertCell().textContent = r.size;
    const bar = document.createElement("progress");
    bar.max = r.size;
    bar.value = r.count;
    tr.insertCell().append(bar, share(r));
  }
}
let generation = 0,
  detailRows = [];
async function details() {
  const current = ++generation;
  $("detail").replaceChildren();
  detailRows = [];
  if (!selected.length) return;
  const keys = new URLSearchParams({ run: run.run, version: run.version });
  const groups =
    selected.length === 2
      ? await request(
          "compare?" + keys + "&left=" + selected[0] + "&right=" + selected[1],
        )
      : [await request("clusters/" + selected[0] + "?" + keys)];
  if (current !== generation) return;
  detailRows = groups.flat();
  for (const group of groups) {
    const r = group[0],
      card = node("article", "", "panel");
    card.append(
      node("small", run.kind + " · Cluster"),
      node("h2", "C" + r.cluster),
    );
    for (const entry of group) {
      const p = node("p", "");
      p.append(
        token(entry),
        entry.count + " von " + entry.size + " Vorkommen · " + share(entry),
      );
      card.append(p);
    }
    const a = node("a", "Originalansicht");
    const source = new URL(r.source);
    source.searchParams.set("c", r.cluster);
    a.href = source;
    card.append(a);
    $("detail").append(card);
  }
}
async function search() {
  $("error").textContent = "";
  query = new URLSearchParams({
    run: run.run,
    version: run.version,
    q: $("q").value,
    mode: $("mode").value,
    minimum: $("minimum").value,
    case: $("sensitive").checked,
  });
  updateURL();
  const current = query;
  rows = [];
  showResults();
  $("detail").replaceChildren();
  detailRows = [];
  ++generation;
  const data = await request("search?" + query);
  if (query !== current) return;
  rows = data;
  showResults();
  await details();
}
function renderRun(item) {
  run = item;
  $("kind").textContent =
    item.kind === "GT"
      ? item.version === "example-2026-12-21"
        ? "4.5M · GT · Messung"
        : "GT · Messung"
      : "Aux · Vorhersage";
  $("kind").className = item.kind === "GT" ? "" : "aux";
  $("coverage").textContent =
    item.local +
    " Cluster lokal" +
    (item.total
      ? " · " +
        item.total.toLocaleString("de-DE") +
        " im damaligen " +
        item.kind +
        "-Lauf"
      : "");
  $("provenance").textContent = [
    item.coverage,
    item.source,
    "Revision: " + item.revision,
    "Lizenz: " + item.license,
    "Abruf: " + item.retrieved,
    "SHA-256: " + item.sha256,
  ].join("\n");
  return search();
}
function report(md) {
  if (!run) return "";
  const list = detailRows.length ? detailRows : rows;
  const title =
    run.model + " · " + run.kind + " · " + run.run + " · " + run.version;
  return [
    (md ? "## " : "") + title,
    ...list.map(
      (r) =>
        (md ? "- " : "") +
        "C" +
        r.cluster +
        " · " +
        visible(r.token) +
        " · " +
        r.count +
        "/" +
        r.size +
        " · " +
        share(r),
    ),
    run.source,
    run.coverage,
    "SHA-256: " + run.sha256,
  ].join("\n");
}
$("copy").onclick = () => copy(report(false));
$("md").onclick = () => copy(report(true));
$("print").onclick = () => {
  $("provenance").parentElement.open = true;
  window.print();
};
$("download").onchange = async (e) => {
  const format = e.target.value.toLowerCase();
  e.target.value = "";
  if (!format) return;
  try {
    const blob = await request("export?" + query + "&format=" + format, true);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "pythia." + format;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) {
    fail(err);
  }
};
function table(id, headers, data) {
  if (!data.length) {
    $(id).textContent = "Keine passenden lokalen Daten.";
    return;
  }
  const table = node("table", "");
  const head = table.createTHead().insertRow();
  for (const h of headers) head.append(node("th", h));
  const body = table.createTBody();
  for (const row of data) {
    const tr = body.insertRow();
    for (const v of row) tr.insertCell().textContent = v ?? "–";
  }
  $(id).replaceChildren(table);
}
async function start() {
  $(experiment ? "lab" : "browse").className = "active";
  $("research").hidden = experiment;
  $("experiment").hidden = !experiment;
  if (experiment) {
    const { masks = [], grids = [] } = await request("experiments");
    const update = () =>
      table(
        "masks",
        [
          "Modell",
          "Code",
          "Modus",
          "Maske",
          "Bits",
          "k",
          "p",
          "Masse",
          "Sicher",
          "Δp",
        ],
        masks
          .filter((r) => !$("safe").checked || r.safe)
          .sort((a, b) => a.mask - b.mask)
          .map((r) => [
            r.model,
            r.code,
            r.mode,
            r.mask,
            r.neighbors,
            r.k,
            r.p,
            r.mass,
            r.safe == null ? null : r.safe ? "ja" : "nein",
            r.delta?.toFixed(6),
          ]),
      );
    $("safe").onchange = update;
    update();
    table(
      "grids",
      ["Verlauf", "Erster Umlauf", "Stopp", "Δt"],
      grids.map((r) => [r.id, r.first ?? "nie", r.stop, r.delta]),
    );
    return;
  }
  const runs = await request("runs");
  if (!runs.length) {
    $("filters").style.display = "none";
    $("download").disabled = true;
    throw Error(
      "Kein lokaler Lauf. Beispiel laden mit neuron-atlas susceptibility import-example",
    );
  }
  runs.forEach((r, i) =>
    $("run").add(
      new Option(
        (r.model === r.run ? "" : r.model + " · ") +
          r.kind +
          " · " +
          r.run +
          " / " +
          r.version,
        i,
      ),
    ),
  );
  const index = params.has("run")
    ? runs.findIndex(
        (r) =>
          r.run === params.get("run") && r.version === params.get("version"),
      )
    : 0;
  $("run").onchange = () => {
    selected = [];
    renderRun(runs[$("run").value]).catch(fail);
  };
  $("filters").onsubmit = (e) => {
    e.preventDefault();
    selected = [];
    search().catch(fail);
  };
  $("run").selectedIndex = index;
  if (index < 0) throw Error("Lauf oder Version nicht lokal vorhanden");
  for (const id of ["q", "mode", "minimum"])
    if (params.has(id)) $(id).value = params.get(id);
  $("sensitive").checked = params.get("case") === "true";
  if (params.has("clusters"))
    selected = params.get("clusters").split(",").slice(0, 2).map(Number);
  await renderRun(runs[index]);
}
start().catch(fail);
