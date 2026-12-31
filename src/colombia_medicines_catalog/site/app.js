// The search page: it shows what catalog.js finds, which is what
// `colmed search` finds, in the same order. The filters and the order of the
// page only narrow or rearrange those matches.

import * as catalog from "./catalog.js";
import { draw } from "./overview.js";
import { copy, dropdown, say } from "./portfolio.js";

const { column, FILTERS } = catalog;
const by = (id) => document.getElementById(id);

const form = by("search");
const input = by("text");
const status = by("status");
const results = by("results");
const more = by("more");
const message = by("message");
const list = by("suggestions");
const order = by("order");
const asWritten = by("as-written");

// What each filter is called, in the page and in its address.
const NAMES = {
  estadoregistro: { label: "Registration", key: "registration" },
  estadocum: { label: "CUM code", key: "cum" },
  forma: { label: "Dosage form", key: "form" },
  titulares: { label: "Holder", key: "holder" },
};
const LABELS = {
  producto: "Product",
  registrosanitario: "Registration number",
  principios: "Ingredients",
  forma: "Form",
  estadoregistro: "Registration",
  titulares: "Holder",
};
const SEARCHABLE = 12; // a filter with more values has its own search box
const LISTED = 50; // values that a filter lists at once
const INLINE = 2; // substances that a result shows without opening them
const FDA = "https://precision.fda.gov/uniisearch/srs/unii/";

const filters = Object.fromEntries(FILTERS.map((name) => [name, new Set()]));
const menus = {};
let query = "";
let matches = []; // the presentations that have the words
let all = 0; // the registrations of those presentations
let found = { presentations: 0, groups: [] }; // the same, after the filters
let shown = 0;
let timer = 0;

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

function button(className, text, action) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", () => action(node));
  return node;
}

function plural(count, one, many) {
  return `${count.toLocaleString("en-US")} ${count === 1 ? one : many}`;
}

function counted(presentations, registrations) {
  return `${plural(presentations, "presentation", "presentations")} in ` +
    plural(registrations, "registration", "registrations");
}

// The text with the searched words marked. They are compared without accents
// or case, so the place of each letter of the plain text is kept.
function marked(node, text) {
  let plain = "";
  const place = [];
  let at = 0;
  for (const letter of text) {
    const made = catalog.plain(letter);
    plain += made;
    for (let i = 0; i < made.length; i += 1) {
      place.push([at, at + letter.length]);
    }
    at += letter.length;
  }
  const on = new Array(text.length).fill(false);
  for (const word of catalog.words(query)) {
    for (let i = plain.indexOf(word); i >= 0; i = plain.indexOf(word, i + 1)) {
      on.fill(true, place[i][0], place[i + word.length - 1][1]);
    }
  }
  for (let from = 0; from < text.length;) {
    let to = from + 1;
    while (to < text.length && on[to] === on[from]) {
      to += 1;
    }
    const part = text.slice(from, to);
    node.append(on[from] ? element("mark", "", part) : part);
    from = to;
  }
  return node;
}

// Results.

function value(row, name) {
  return row[column[name]] ?? "—";
}

function badge(text, good) {
  return element("span", good ? "badge good" : "badge", text);
}

// The searchable text has more than the page shows, such as ATC codes and
// manufacturers. When a word was found only there, this says where.
function through(row) {
  const visible = ["producto", "registrosanitario", "cum", "principios", "titulares"]
    .map((name) => catalog.plain(row[column[name]] ?? "")).join(" | ");
  const missing = catalog.words(query).filter((word) => !visible.includes(word));
  const parts = row[column.texto].split(" | ");
  return [...new Set(missing.flatMap((word) =>
    parts.filter((part) => part.includes(word)).slice(0, 1)))];
}

// The substances of a registration: the name of each, its other names and its
// UNII, with a link to the FDA's page. Many are behind a button.
function substances(group) {
  const items = catalog.substancesOf(group).map((one) => {
    const node = element("li");
    node.append(marked(element("span", "substance"), one.name));
    if (one.others.length) {
      node.append(marked(element("span", "note", "also "), one.others.join(", ")));
    }
    if (one.unii) {
      const link = marked(element("a", "unii", "UNII "), one.unii);
      link.href = FDA + one.unii;
      node.append(link, element("span", "note",
        one.reviewed ? "code reviewed" : "code not reviewed"));
    } else {
      node.append(element("span", "note", "no UNII"));
    }
    return node;
  });
  if (!items.length) {
    return [];
  }
  const all = element("ul", "substances");
  all.append(...items);
  if (items.length <= INLINE) {
    return [all];
  }
  const details = element("details", "substances-block");
  details.append(
    element("summary", "button small arrow", `${items.length} substances and their UNII`),
    all,
  );
  return [details];
}

function registration(group) {
  const { shared, own } = catalog.split(group);
  const first = group[0];
  const number = first[column.registro];
  const has = (name) => shared.has(name);
  const text = (name) => shared.get(name) ?? "—";
  const expediente = first[column.cum].split("-")[0];
  const product = shared.get("producto") || `Expediente ${expediente}`;

  const node = element("li", "match");
  node.dataset.registro = number;
  const head = element("div", "registration");
  const title = marked(element("h2"), product);
  const facts = element("div", "facts");
  if (has("principios")) {
    facts.append(marked(element("p", "ingredients"), text("principios")));
  }
  facts.append(...substances(group));
  if (has("forma")) {
    facts.append(element("p", "", text("forma")));
  }
  if (has("titulares")) {
    facts.append(marked(element("p", "holders", "Holder: "), text("titulares")));
  }
  const matched = through(first);
  if (matched.length) {
    facts.append(marked(element("p", "through", "Found in: "), matched.join("; ")));
  }

  const names = onlyWritten() ? [] : catalog.foundBy(query, group);
  if (names.length) {
    facts.append(marked(element("p", "named", "Found by another name: "), names
      .map(({ text: name, of }) => (name === of ? name : `${name} (${of})`)).join(", ")));
  }

  const side = element("div", "side");
  if (has("estadoregistro")) {
    side.append(badge(text("estadoregistro"),
      shared.get("estadoregistro") === "Vigente"));
  }
  if (has("registrosanitario")) {
    side.append(marked(element("span", "number"), text("registrosanitario")));
  }
  const block = element("div", "presentations-block");
  block.id = `presentations-${number}`;
  block.hidden = true;
  const toggle = button(
    "button small arrow",
    plural(group.length, "presentation", "presentations"),
    () => open(node, block.hidden),
  );
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", block.id);
  toggle.append(element("span", "sr-only", ` of ${product}`));
  side.append(toggle);
  title.addEventListener("click", () => {
    // Selecting the name to copy it is not a click to open.
    if (String(getSelection()) === "") {
      open(node, block.hidden);
    }
  });

  // A registration can have hundreds: they are made when it opens.
  node.fill = () => {
    const actions = element("div", "row");
    if (has("registrosanitario")) {
      actions.append(button("button small", "Copy registration number",
        (one) => copy(one, text("registrosanitario"))));
    }
    actions.append(button("button small",
      group.length === 1 ? "Copy CUM code" : "Copy CUM codes",
      (one) => copy(one, group.map((row) => row[column.cum]).join("\n"))));
    const items = element("ul", "presentations");
    items.append(...group.map((row) => presentation(row, own)));
    block.append(actions, items);
    delete node.fill;
  };
  head.append(title, side, facts);
  node.append(head, block);
  return node;
}

function presentation(row, own) {
  const node = element("li", "presentation");
  node.dataset.cum = row[column.cum];
  node.append(
    marked(element("span", "cum", "CUM "), row[column.cum]),
    badge(value(row, "estadocum"), row[column.estadocum] === "Activo"),
    element("p", "package", value(row, "empaque")),
  );
  for (const name of own) {
    node.append(marked(element("p", "own", `${LABELS[name]}: `), value(row, name)));
  }
  return node;
}

function open(node, wanted) {
  if (wanted) {
    node.fill?.();
  }
  node.classList.toggle("open", wanted);
  node.querySelector(".presentations-block").hidden = !wanted;
  node.querySelector(".arrow").setAttribute("aria-expanded", String(wanted));
}

function allOpen() {
  return by("open-all").getAttribute("aria-pressed") === "true";
}

function setAllOpen(wanted) {
  by("open-all").setAttribute("aria-pressed", String(wanted));
  by("open-all").textContent = wanted ? "Close all" : "Open all";
}

function showMore() {
  const next = found.groups.slice(shown, shown + catalog.meta.limit);
  const nodes = next.map(registration);
  results.append(...nodes);
  // One result alone has nothing to compare with: show it whole.
  if (allOpen() || found.groups.length === 1) {
    nodes.forEach((node) => open(node, true));
  }
  shown += next.length;
  more.hidden = shown >= found.groups.length;
  return nodes;
}

function showing() {
  return shown < found.groups.length
    ? ` Showing the first ${shown} registrations.`
    : "";
}

function tell(text, action, does) {
  message.hidden = !text;
  message.classList.toggle("bad", document.body.dataset.state === "error");
  message.querySelector("p").textContent = text;
  const act = message.querySelector("button");
  act.hidden = !action;
  act.textContent = action ?? "";
  act.onclick = does;
}

// Searching.

function chosen() {
  return FILTERS.flatMap((name) => [...filters[name]].map((one) => [name, one]));
}

// What the page shows, in its address. The search alone is `?q=`, as before.
function address() {
  const parts = query ? [["q", query]] : [];
  if (query && onlyWritten()) {
    parts.push(["written", "1"]);
  }
  parts.push(...chosen().map(([name, one]) => [NAMES[name].key, one]));
  if (order.value && parts.length) {
    parts.push(["order", order.value]);
  }
  const text = parts.map(([key, one]) => `${key}=${encodeURIComponent(one)}`);
  return text.length ? `?${text.join("&")}` : location.pathname;
}

function onlyWritten() {
  return asWritten.getAttribute("aria-pressed") === "true";
}

function setOnlyWritten(wanted) {
  asWritten.setAttribute("aria-pressed", String(wanted));
}

// Searches the words. The filters stay: they are the reader's.
function run(text) {
  query = text.trim();
  matches = catalog.matching(query, onlyWritten());
  all = catalog.countRegistrations(matches);
  show();
  status.dataset.query = text;
}

// Shows the matches through the filters and the order.
function show() {
  const narrow = chosen().length > 0;
  const asked = query !== "" || narrow;
  // Grouped before the filters, so that they take presentations out and never
  // change the order of the registrations that stay.
  const groups = asked
    ? catalog.grouped(matches)
      .map((group) => catalog.filtered(group, filters))
      .filter((group) => group.length)
    : [];
  found = {
    presentations: groups.reduce((sum, group) => sum + group.length, 0),
    groups: catalog.sorted(groups, order.value),
    named: query ? groups.filter(catalog.byName(query)).length : 0,
  };
  shown = 0;
  results.replaceChildren();
  more.hidden = true;
  tell("");
  if (found.groups.length) {
    showMore();
  }
  status.textContent = sentence(asked, narrow);
  if (asked && !found.groups.length) {
    explain(narrow);
  }
  status.dataset.presentations = asked ? String(found.presentations) : "";
  status.dataset.named = asked ? String(found.named) : "";
  status.dataset.registrations = asked ? String(found.groups.length) : "";
  by("actions").hidden = !found.groups.length;
  place(asked);
  for (const name of FILTERS) {
    menus[name].refresh();
  }
  showChosen();
  history.replaceState(null, "", address());
}

// The catalog in numbers is there until something is asked.
function place(asked) {
  by("examples").hidden = asked;
  by("overview").hidden = asked;
  by("home").hidden = !asked;
}

function sentence(asked, narrow) {
  if (!asked) {
    return "Write at least one word, such as acetaminofen.";
  }
  const words = query ? ` “${query}”` : " the filters";
  if (!found.groups.length) {
    return `No presentation matches${words}${query && narrow ? " with these filters" : ""}.`;
  }
  const verb = found.presentations === 1 ? "matches" : "match";
  const counts = counted(found.presentations, found.groups.length);
  const out = query && narrow
    ? `, out of ${plural(all, "registration", "registrations")} without the filters`
    : "";
  const named = found.named
    ? ` ${plural(found.named, "registration", "registrations")} found by another ` +
      "name of an ingredient."
    : "";
  return `${counts} ${verb}${words}${out}.${named}${showing()}`;
}

function explain(narrow) {
  const more = onlyWritten() ? catalog.matching(query) : [];
  if (more.length) {
    tell(
      "INVIMA does not write it like that. With the other names there are " +
      `${counted(more.length, catalog.countRegistrations(more))}.`,
      "Search the other names", () => {
        setOnlyWritten(false);
        run(query);
        input.focus();
      },
    );
    return;
  }
  if (narrow && matches.length) {
    tell(
      `Without the filters there are ${counted(matches.length, all)}.`,
      "Clear the filters", clearFilters,
    );
  } else {
    tell(
      "The search compares words as INVIMA writes them, in Spanish. It knows " +
      "other names of some ingredients, such as “aspirina”, but it does not " +
      "fix spelling. Try one word, or a part of it.",
    );
  }
}

// Filters.

function choose(name, one, wanted) {
  filters[name][wanted ? "add" : "delete"](one);
  show();
}

function clearFilters() {
  for (const name of FILTERS) {
    filters[name].clear();
  }
  show();
  input.focus();
}

function showChosen() {
  const items = chosen().map(([name, one]) => {
    const remove = button("button small", one, () => {
      choose(name, one, false);
      menus[name].button.focus();
    });
    remove.setAttribute("aria-label", `Remove ${NAMES[name].label}: ${one}`);
    return remove;
  });
  if (items.length > 1) {
    items.push(button("button small plain", "Clear all", clearFilters));
  }
  by("chosen").hidden = !items.length;
  by("chosen").replaceChildren(...items.map((item) => {
    const node = element("li");
    node.append(item);
    return node;
  }));
}

// A button that opens the values of a column, with how many registrations of
// this search have each once the other filters are applied.
function filterMenu(root) {
  const name = root.dataset.filter;
  const { label } = NAMES[name];
  const opener = button("button arrow", label, () => {});
  const panel = element("div", "panel");
  panel.id = `filter-${name}`;
  panel.hidden = true;
  opener.setAttribute("aria-expanded", "false");
  opener.setAttribute("aria-controls", panel.id);
  root.append(opener, panel);

  function option({ value: one, count }) {
    const node = element("label", "option");
    const box = element("input");
    box.type = "checkbox";
    box.checked = filters[name].has(one);
    box.addEventListener("change", () => choose(name, one, box.checked));
    node.append(box, element("span", "", one),
      element("span", "count", count.toLocaleString("en-US")));
    return node;
  }

  dropdown(root, () => {
    const values = catalog.options(
      catalog.filtered(matches, filters, name), name,
    );
    // A chosen value stays in reach, even if this search does not have it.
    for (const one of filters[name]) {
      if (!values.some((item) => item.value === one)) {
        values.push({ value: one, count: 0 });
      }
    }
    values.sort((a, b) => filters[name].has(b.value) - filters[name].has(a.value));
    const items = element("div");
    items.setAttribute("role", "group");
    items.setAttribute("aria-label", label);
    const fill = (text) => {
      const wanted = catalog.words(text);
      const fits = values.filter((item) => {
        const plain = catalog.plain(item.value);
        return wanted.every((word) => plain.includes(word));
      });
      items.replaceChildren(...fits.slice(0, LISTED).map(option));
      if (!fits.length) {
        items.append(element("p", "note", "Nothing here with that name."));
      } else if (fits.length > LISTED) {
        items.append(element("p", "note",
          `${plural(fits.length - LISTED, "more", "more")}. Write to find one.`));
      }
    };
    panel.replaceChildren();
    if (values.length > SEARCHABLE) {
      const box = element("input", "field");
      box.type = "search";
      box.placeholder = `Find in ${values.length.toLocaleString("en-US")}`;
      box.setAttribute("aria-label", `Find: ${label}`);
      box.addEventListener("input", () => fill(box.value));
      panel.append(box);
    }
    panel.append(items);
    fill("");
  });

  return {
    button: opener,
    refresh() {
      const count = filters[name].size;
      opener.textContent = count ? `${label} (${count})` : label;
      opener.classList.toggle("used", count > 0);
    },
  };
}

// Suggestions: a list under the search box, as you type.

let active = -1;

function closeSuggestions() {
  list.hidden = true;
  active = -1;
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
}

function suggest() {
  const items = catalog.suggestions(input.value);
  closeSuggestions();
  list.replaceChildren(...items.map((item, index) => {
    const node = element("li", "option");
    node.id = `suggestion-${index}`;
    node.setAttribute("role", "option");
    node.setAttribute("aria-selected", "false");
    node.dataset.text = item.text;
    node.append(element("span", "kind", item.kind), element("span", "", item.text));
    if (item.same) {
      node.append(element("span", "note", `is ${item.same}`));
    }
    return node;
  }));
  list.hidden = !items.length;
  input.setAttribute("aria-expanded", String(items.length > 0));
}

function move(step) {
  const items = [...list.children];
  // One place more than the list: the text as it was written.
  active = (active + 1 + step + items.length + 1) % (items.length + 1) - 1;
  items.forEach((item, index) => {
    item.setAttribute("aria-selected", String(index === active));
  });
  if (active < 0) {
    input.removeAttribute("aria-activedescendant");
  } else {
    input.setAttribute("aria-activedescendant", items[active].id);
    items[active].scrollIntoView?.({ block: "nearest" });
  }
}

function search(text) {
  clearTimeout(timer);
  input.value = text;
  closeSuggestions();
  if (document.body.dataset.state === "ready") {
    run(text);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const picked = active < 0 ? null : list.children[active];
  search(picked ? picked.dataset.text : input.value);
});
input.addEventListener("input", () => {
  if (document.body.dataset.state !== "ready") {
    return; // it is searched when the data arrives
  }
  suggest();
  clearTimeout(timer);
  timer = setTimeout(() => run(input.value), 250);
});
input.addEventListener("keydown", (event) => {
  if (list.hidden) {
    return;
  }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    move(event.key === "ArrowDown" ? 1 : -1);
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeSuggestions();
  }
});
input.addEventListener("blur", closeSuggestions);
// The list must not take the focus from the box, or it would close first.
list.addEventListener("pointerdown", (event) => event.preventDefault());
list.addEventListener("click", (event) => {
  const item = event.target.closest("[role=option]");
  if (item) {
    search(item.dataset.text);
  }
});
for (const example of by("examples").querySelectorAll("button")) {
  example.addEventListener("click", () => search(example.textContent));
}

// The rest of the controls.

order.addEventListener("change", show);
asWritten.addEventListener("click", () => {
  setOnlyWritten(!onlyWritten());
  run(query);
});
more.addEventListener("click", () => {
  const [next] = showMore();
  status.textContent = status.textContent.replace(
    / Showing the first \d+ registrations\./,
    showing(),
  );
  // The button may be gone: go on from the first of the new results.
  next.querySelector(".arrow").focus();
});
by("open-all").addEventListener("click", () => {
  setAllOpen(!allOpen());
  for (const node of results.children) {
    open(node, allOpen());
  }
  say(allOpen() ? "All open" : "All closed");
});
by("copy-link").addEventListener("click", (event) => {
  copy(event.currentTarget, location.href);
});

function describe() {
  const { meta } = catalog;
  by("snapshot").textContent = meta.snapshot;
  by("release").textContent = `data-${meta.snapshot}`;
  by("release").href = meta.release_url;
  by("attribution").textContent = meta.attribution;
  by("license").textContent = meta.license.id;
  by("license").href = meta.license.url;
  by("repository").href = meta.repository;
  by("names-source").href = meta.substances.repository;
  by("names-license").textContent = meta.substances.license.id;
  by("names-license").href = meta.substances.license.url;
}

// Fills the page with what an address asks for. True if it asks something.
function read(address) {
  const asked = new URLSearchParams(address);
  if (asked.get("q")) {
    input.value = asked.get("q");
  }
  for (const name of FILTERS) {
    filters[name].clear();
    asked.getAll(NAMES[name].key).forEach((one) => filters[name].add(one));
  }
  setOnlyWritten(asked.get("written") === "1");
  order.value = asked.get("order") ?? "";
  if (order.selectedIndex < 0) {
    order.value = "";
  }
  return input.value.trim() !== "" || chosen().length > 0;
}

// Goes to an address of this page without loading the data again.
function visit(address) {
  clearTimeout(timer);
  closeSuggestions();
  input.value = "";
  place(read(address));
  if (document.body.dataset.state === "ready") {
    run(input.value);
  }
}

// The links of the catalog in numbers, and the one that comes back to it. The
// browser follows them itself when they are opened in another tab.
document.querySelector("main").addEventListener("click", (event) => {
  const link = event.target.closest("#home, #overview a[href^='?']");
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey) {
    return;
  }
  event.preventDefault();
  const href = link.getAttribute("href");
  history.pushState(null, "", href);
  visit(href.startsWith("?") ? href : "");
  status.focus({ preventScroll: true });
  by("tools").scrollIntoView?.({ block: "nearest" });
});
addEventListener("popstate", () => visit(location.search));

async function start() {
  const progress = by("progress");
  document.body.dataset.state = "loading";
  progress.hidden = false;
  tell("");
  status.textContent = "Loading the catalog…";
  try {
    await catalog.load((part) => {
      if (part === null) {
        progress.removeAttribute("value");
      } else {
        progress.value = part;
      }
    });
  } catch (error) {
    document.body.dataset.state = "error";
    progress.hidden = true;
    status.textContent = `The catalog could not be loaded: ${error.message}`;
    tell("Check your connection and try again.", "Try again", start);
    return;
  }
  describe();
  progress.hidden = true;
  by("tools").hidden = false;
  matches = catalog.matching("");
  all = catalog.countRegistrations(matches);
  status.textContent =
    `${counted(catalog.rows.length, catalog.meta.registrations)} loaded.`;
  document.body.dataset.state = "ready";
  if (input.value || chosen().length) {
    run(input.value);
  }
  if (document.activeElement === document.body) {
    input.focus({ preventScroll: true });
  }
}

for (const root of document.querySelectorAll("[data-filter]")) {
  menus[root.dataset.filter] = filterMenu(root);
}
place(read(location.search));
draw(by("overview"));
await start();
