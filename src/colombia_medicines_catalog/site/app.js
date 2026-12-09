// The search demo: finds presentations in the browser, as `colmed search` does.
//
// data/presentaciones.ndjson.gz has one JSON array per presentation, already
// in the order of the search, with `registro`, a number that the presentations
// of one registration share, and `texto`, the searchable text in lower case
// and without accents. A presentation matches when its text contains every
// word of the search. The page groups the matches by registration, in the
// order it first meets them, and shows the first registrations.

const form = document.getElementById("search");
const input = document.getElementById("text");
const button = form.querySelector("button");
const status = document.getElementById("status");
const results = document.getElementById("results");
const more = document.getElementById("more");

const column = {};
let meta = null;
let rows = [];
let found = { presentations: 0, groups: [] };
let shown = 0;
let timer = 0;

// The words of a search, made comparable as the search makes them with
// lower(strip_accents(word)): accents first, then case. "ñ" becomes "n".
function words(text) {
  return text
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => word.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase());
}

async function fetchOk(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`${url}: HTTP ${response.status}`);
  }
  return response;
}

async function load() {
  meta = await (await fetchOk("data/meta.json")).json();
  meta.columns.forEach((name, index) => {
    column[name] = index;
  });
  const bytes = new Uint8Array(
    await (await fetchOk("data/presentaciones.ndjson.gz")).arrayBuffer(),
  );
  let stream = new Blob([bytes]).stream();
  // A server may send the file already unpacked; packed data starts 1f 8b.
  if (bytes[0] === 0x1f && bytes[1] === 0x8b) {
    stream = stream.pipeThrough(new DecompressionStream("gzip"));
  }
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  // Many values repeat (form, status, holder): keep one copy of each, which
  // saves memory. The searchable text is nearly always unique.
  const seen = new Map();
  const share = (cell, index) => {
    if (typeof cell !== "string" || index === column.texto) {
      return cell;
    }
    const kept = seen.get(cell);
    if (kept !== undefined) {
      return kept;
    }
    seen.set(cell, cell);
    return cell;
  };
  const add = (line) => rows.push(JSON.parse(line).map(share));
  let rest = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    const lines = (rest + value).split("\n");
    rest = lines.pop();
    for (const line of lines) {
      if (line) {
        add(line);
      }
    }
  }
  if (rest) {
    add(rest);
  }
  if (rows.length !== meta.presentations) {
    throw new Error(
      `the data has ${rows.length} presentations, not ${meta.presentations}`,
    );
  }
  const registrations = new Set(rows.map((row) => row[column.registro])).size;
  if (registrations !== meta.registrations) {
    throw new Error(
      `the data has ${registrations} registrations, not ${meta.registrations}`,
    );
  }
}

// The matches, grouped by registration in the order the rows first give them.
function find(text) {
  const wanted = words(text);
  const texto = column.texto;
  const groups = new Map();
  let presentations = 0;
  for (const row of rows) {
    if (row[texto] !== null && wanted.every((word) => row[texto].includes(word))) {
      presentations += 1;
      const key = row[column.registro];
      const group = groups.get(key);
      if (group) {
        group.push(row);
      } else {
        groups.set(key, [row]);
      }
    }
  }
  return { presentations, groups: [...groups.values()] };
}

// What all the presentations of a registration have alike is shown once;
// a field that differs between them is shown on each, as `colmed search` does.
function split(group) {
  const shared = new Map();
  const own = [];
  for (const name of meta.registration_fields) {
    const index = column[name];
    const first = group[0][index];
    if (group.every((row) => row[index] === first)) {
      shared.set(name, first);
    } else {
      own.push(name);
    }
  }
  return { shared, own };
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function value(row, name) {
  return row[column[name]] ?? "—";
}

function badge(label, text, good) {
  return element("span", good ? "badge good" : "badge", `${label}: ${text}`);
}

const LABELS = {
  producto: "Product",
  registrosanitario: "Registration number",
  principios: "Ingredients",
  forma: "Form",
  estadoregistro: "Registration",
  titulares: "Holder",
};

function registration(group) {
  const { shared, own } = split(group);
  const first = group[0];
  const has = (name) => shared.has(name);
  const text = (name) => shared.get(name) ?? "—";
  const head = element("div", "registration");
  const expediente = first[column.cum].split("-")[0];
  head.append(element("h2", "", shared.get("producto") || `Expediente ${expediente}`));
  const about = ["principios", "forma"].filter(has).map(text);
  if (about.length) {
    head.append(element("p", "ingredients", about.join(" · ")));
  }
  const codes = element("p", "codes");
  if (has("registrosanitario")) {
    codes.append(element("span", "", text("registrosanitario")));
  }
  if (has("estadoregistro")) {
    codes.append(badge("Registration", text("estadoregistro"),
      shared.get("estadoregistro") === "Vigente"));
  }
  if (codes.childElementCount) {
    head.append(codes);
  }
  if (has("titulares")) {
    head.append(element("p", "holders", `Holder: ${text("titulares")}`));
  }
  const list = element("ul", "presentations");
  list.append(...group.map((row) => presentation(row, own)));
  const node = element("li", "match");
  node.dataset.registro = first[column.registro];
  node.append(head, list);
  return node;
}

function presentation(row, own) {
  const node = element("li", "presentation");
  node.dataset.cum = row[column.cum];
  const codes = element("p", "codes");
  codes.append(
    element("span", "", `CUM ${row[column.cum]}`),
    badge("CUM", value(row, "estadocum"), row[column.estadocum] === "Activo"),
  );
  node.append(codes, element("p", "package", value(row, "empaque")));
  for (const name of own) {
    node.append(element("p", "own", `${LABELS[name]}: ${value(row, name)}`));
  }
  return node;
}

function showMore() {
  const next = found.groups.slice(shown, shown + meta.limit);
  results.append(...next.map(registration));
  shown += next.length;
  more.hidden = shown >= found.groups.length;
}

function plural(count, one, many) {
  return `${count.toLocaleString("en-US")} ${count === 1 ? one : many}`;
}

function counted(presentations, registrations) {
  return `${plural(presentations, "presentation", "presentations")} in ` +
    plural(registrations, "registration", "registrations");
}

function showing() {
  return shown < found.groups.length
    ? ` Showing the first ${shown} registrations.`
    : "";
}

function run(text) {
  const query = text.trim();
  results.replaceChildren();
  more.hidden = true;
  found = query ? find(query) : { presentations: 0, groups: [] };
  shown = 0;
  if (!query) {
    status.textContent = "Write at least one word, such as acetaminofen.";
  } else if (found.presentations === 0) {
    status.textContent = `No presentation matches “${query}”.`;
  } else {
    showMore();
    const verb = found.presentations === 1 ? "matches" : "match";
    const counts = counted(found.presentations, found.groups.length);
    status.textContent = `${counts} ${verb} “${query}”.${showing()}`;
  }
  status.dataset.query = text;
  status.dataset.presentations = query ? String(found.presentations) : "";
  status.dataset.registrations = query ? String(found.groups.length) : "";
  const url = query ? `?q=${encodeURIComponent(query)}` : location.pathname;
  history.replaceState(null, "", url);
}

function describe() {
  document.getElementById("snapshot").textContent = meta.snapshot;
  const release = document.getElementById("release");
  release.textContent = `data-${meta.snapshot}`;
  release.href = meta.release_url;
  document.getElementById("attribution").textContent = meta.attribution;
  const license = document.getElementById("license");
  license.textContent = meta.license.id;
  license.href = meta.license.url;
  document.getElementById("repository").href = meta.repository;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  clearTimeout(timer);
  run(input.value);
});
input.addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(() => run(input.value), 250);
});
more.addEventListener("click", () => {
  showMore();
  status.textContent = status.textContent.replace(
    / Showing the first \d+ registrations\./,
    showing(),
  );
});

try {
  await load();
  describe();
  input.disabled = false;
  button.disabled = false;
  status.textContent = `${counted(rows.length, meta.registrations)} loaded.`;
  document.body.dataset.state = "ready";
  const asked = new URLSearchParams(location.search).get("q");
  if (asked) {
    input.value = asked;
    run(asked);
  }
  input.focus();
} catch (error) {
  status.textContent = `The catalog could not be loaded: ${error.message}`;
  document.body.dataset.state = "error";
}
