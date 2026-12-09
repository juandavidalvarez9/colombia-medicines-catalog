// The search demo: finds presentations in the browser, as `colmed search` does.
//
// data/presentaciones.ndjson.gz has one JSON array per presentation, already
// in the order of the search, with `texto`, the searchable text in lower case
// and without accents. A presentation matches when its text contains every
// word of the search; the page shows the first matches, in file order.

const form = document.getElementById("search");
const input = document.getElementById("text");
const button = form.querySelector("button");
const status = document.getElementById("status");
const results = document.getElementById("results");
const more = document.getElementById("more");

const column = {};
let meta = null;
let rows = [];
let matches = [];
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
}

function find(text) {
  const wanted = words(text);
  const texto = column.texto;
  return rows.filter(
    (row) => row[texto] !== null && wanted.every((word) => row[texto].includes(word)),
  );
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

function item(row) {
  const node = element("li", "match");
  node.dataset.cum = row[column.cum];
  node.append(
    element("h2", "", value(row, "producto")),
    element("p", "package", value(row, "empaque")),
    element(
      "p",
      "ingredients",
      `${value(row, "principios")} · ${value(row, "forma")}`,
    ),
  );
  const codes = element("p", "codes");
  codes.append(
    element("span", "", `CUM ${row[column.cum]}`),
    element("span", "", value(row, "registrosanitario")),
    badge("Registration", value(row, "estadoregistro"),
      row[column.estadoregistro] === "Vigente"),
    badge("CUM", value(row, "estadocum"), row[column.estadocum] === "Activo"),
  );
  node.append(codes, element("p", "holders", `Holder: ${value(row, "titulares")}`));
  return node;
}

function showMore() {
  const next = matches.slice(shown, shown + meta.limit);
  results.append(...next.map(item));
  shown += next.length;
  more.hidden = shown >= matches.length;
}

function plural(count, one, many) {
  return `${count.toLocaleString("en-US")} ${count === 1 ? one : many}`;
}

function run(text) {
  const query = text.trim();
  results.replaceChildren();
  more.hidden = true;
  matches = query ? find(query) : [];
  shown = 0;
  if (!query) {
    status.textContent = "Write at least one word, such as acetaminofen.";
  } else if (matches.length === 0) {
    status.textContent = `No presentation matches “${query}”.`;
  } else {
    showMore();
    const found = plural(matches.length, "presentation matches", "presentations match");
    const first = matches.length > shown ? ` Showing the first ${shown}.` : "";
    status.textContent = `${found} “${query}”.${first}`;
  }
  status.dataset.query = text;
  status.dataset.total = query ? String(matches.length) : "";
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
    /Showing the first \d+\./,
    more.hidden ? "" : `Showing the first ${shown}.`,
  ).trim();
});

try {
  await load();
  describe();
  input.disabled = false;
  button.disabled = false;
  status.textContent = `${plural(rows.length, "presentation", "presentations")} loaded.`;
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
