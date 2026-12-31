// The catalog in numbers: what the page shows before a search. The counts come
// from data/overview.json, made with the rest of the data (see overview.py).
// A bar with a link opens the registrations that it counts.

import { say } from "./portfolio.js";

const VALID = "Vigente";
const LISTED = 6; // bars of a long list; its table has them all

// INVIMA writes the statuses in Spanish. A new one is shown without this.
const MEANING = {
  "Vigente": "valid",
  "Vencido": "expired",
  "Perdida Fuerza Ejec": "no longer enforceable",
  "Negado": "denied",
  "Temp. no comerc - Vigente": "valid, not marketed for now",
  "Cancelado": "cancelled",
  "Desistido": "withdrawn by the applicant",
  "Abandono": "abandoned",
  "Temp. no comercializado - En Trámite Renov": "in renewal, not marketed for now",
  "En tramite renov": "in renewal",
  "Suspendido": "suspended",
  "Comercializado solo por Exportacion": "for export only",
  "No Aplica Registro": "no registration needed",
  "Revocado": "revoked",
};

// The first letter of an ATC code, in plain words.
const GROUPS = {
  A: "Digestion and metabolism",
  B: "Blood",
  C: "Heart and circulation",
  D: "Skin",
  G: "Reproductive and urinary systems",
  H: "Hormones, except sex hormones and insulin",
  J: "Infections, vaccines included",
  L: "Cancer and immune system",
  M: "Muscles, bones and joints",
  N: "Nervous system, pain included",
  P: "Parasites",
  R: "Breathing and allergies",
  S: "Eyes and ears",
  V: "Other",
};

function element(tag, className, ...content) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  node.append(...content);
  return node;
}

function spanish(text) {
  const node = element("span", "", text);
  node.lang = "es";
  return node;
}

const number = (count) => count.toLocaleString("en-US");
const registrations = (count) =>
  `${number(count)} ${count === 1 ? "registration" : "registrations"}`;
const have = (count) => (count === 1 ? "has" : "have");

function share(count, whole) {
  const part = (100 * count) / whole;
  return part > 0 && part < 1 ? "under 1%" : `${Math.round(part)}%`;
}

function link(params) {
  const text = Object.entries(params)
    .flatMap(([key, all]) => [all].flat()
      .map((one) => `${key}=${encodeURIComponent(one)}`));
  return `?${text.join("&")}`;
}

// One bar: its name, its length out of `most` and its count. It is a link when
// it has an address, a button when it does something, and plain otherwise.
function bar({ name, meaning, count, href, action, strong = true }, most) {
  const node = element(href ? "a" : action ? "button" : "div",
    strong ? "bar" : "bar quiet");
  if (href) {
    node.href = href;
  }
  if (action) {
    node.type = "button";
    node.addEventListener("click", () => action(node));
  }
  const label = element("span", "bar-name", name);
  if (meaning) {
    label.append(" ", element("span", "meaning", meaning));
  }
  const track = element("span", "track", element("span", "fill"));
  track.firstChild.style.width = `${(100 * count) / most}%`;
  node.append(label, track, element("span", "bar-count", number(count)));
  node.dataset.count = count;
  return element("li", "", node);
}

function bars(items) {
  const most = Math.max(...items.map((item) => item.count));
  return element("ul", "bars", ...items.map((item) => bar(item, most)));
}

function table(caption, heads, rows) {
  const cells = (tag, row) => element("tr", "", ...row.map((cell, index) => {
    const node = element(tag, typeof cell === "number" ? "figure" : "");
    node.append(typeof cell === "number" ? number(cell) : cell);
    if (tag === "th") {
      node.scope = "col";
      node.classList.toggle("figure", typeof rows[0]?.[index] === "number");
    }
    return node;
  }));
  const body = element("table", "",
    element("caption", "sr-only", caption),
    element("thead", "", cells("th", heads)),
    element("tbody", "", ...rows.map((row) => cells("td", row))));
  return element("details", "as-table",
    element("summary", "button small arrow", "See as a table",
      element("span", "sr-only", `: ${caption}`)),
    element("div", "scroll", body));
}

function chart(name, title, text, ...content) {
  const node = element("section", `chart ${name}`,
    element("h3", "", title), element("p", "said", text), ...content);
  node.dataset.chart = name;
  return node;
}

function tiles(data) {
  const tile = (count, name, note) => element("div", "tile",
    element("dt", "", name), element("dd", "tile-count", number(count)),
    element("dd", "note", note));
  const all = [
    tile(data.registrations, "Registrations", "INVIMA files, in any status"),
    tile(data.presentations, "Presentations", "packages, each with a CUM code"),
    tile(data.valid, "Valid registrations",
      `${share(data.valid, data.registrations)} of the registrations`),
  ];
  if (data.changes) {
    all.push(tile(data.changes.new, "New registrations",
      `since the snapshot of ${data.changes.previous}`));
  }
  return element("dl", "tiles", ...all);
}

function status(data) {
  const { registrations: whole, valid } = data;
  const address = (value) => link({ registration: value });
  const items = data.status.slice(0, LISTED).map(({ value, count }) => ({
    name: spanish(value),
    meaning: MEANING[value],
    count,
    href: address(value),
    strong: value === VALID,
  }));
  const rest = data.status.slice(LISTED);
  const others = rest.reduce((sum, { count }) => sum + count, 0);
  const text = `${number(valid)} of ${registrations(whole)}, ` +
    `${share(valid, whole)}, ${have(valid)} the status Vigente. Select a ` +
    "status to see its registrations.";
  const rows = data.status.map(({ value, count }) => {
    const go = element("a", "", spanish(value));
    go.href = address(value);
    return [go, MEANING[value] ?? "", count, share(count, whole)];
  });
  return chart("status", "How many registrations are valid?", text,
    bars(items),
    ...(rest.length ? [element("p", "note",
      `${rest.length} more statuses, with ${registrations(others)}, are in the table.`)]
      : []),
    table("registrations by status",
      ["Status", "In English", "Registrations", "Share"], rows));
}

function changes({ snapshot, changes: { previous, gone, status: moves, ...rest } }) {
  const moved = moves.reduce((sum, { count }) => sum + count, 0);
  const text = `From ${previous} to ${snapshot}, ` +
    `${registrations(moved)} changed status, ${number(rest.new)} appeared and ` +
    `${number(gone)} disappeared.`;
  if (!moves.length) {
    return chart("changes", "What changed since the last snapshot?", text);
  }
  const top = moves.slice(0, LISTED);
  const others = moves.slice(LISTED);
  const left = others.reduce((sum, { count }) => sum + count, 0);
  const move = ({ before, after }) => {
    const to = element("span", "to", element("span", "sr-only", "to"));
    return element("span", "", spanish(before), " ", to, " ", spanish(after));
  };
  return chart("changes", "What changed since the last snapshot?", text,
    bars(top.map((item) => ({ name: move(item), count: item.count }))),
    ...(others.length ? [element("p", "note",
      `${others.length} more kinds of change, with ${registrations(left)}, ` +
      "are in the table.")] : []),
    table("changes of status", ["Before", "After", "Registrations"],
      moves.map(({ before, after, count }) =>
        [spanish(before), spanish(after), count])));
}

function groupName(letter) {
  return GROUPS[letter] ?? `ATC group ${letter}`;
}

function press(buttons, wanted) {
  for (const one of buttons) {
    one.setAttribute("aria-pressed", String(one === wanted));
  }
}

// Bars that each fill the panel beside them, with the first one chosen.
function explorer(items, fill) {
  const detail = element("div", "detail");
  const list = bars(items.map((item) => ({
    ...item,
    action: (node) => {
      choose(item, node);
      say(`Details of ${node.querySelector(".bar-name").textContent}`);
      // On a narrow screen the panel is below the list.
      detail.scrollIntoView?.({ block: "nearest" });
    },
  })));
  function choose(item, node) {
    press(list.querySelectorAll("button"), node);
    detail.replaceChildren(...fill(item));
  }
  choose(items[0], list.querySelector("button"));
  return element("div", "pair", list, detail);
}

const ROLES = {
  holder: { name: "Holder", one: "holder", many: "holders" },
  manufacturer: { name: "Manufacturer", one: "manufacturer", many: "manufacturers" },
  importer: { name: "Importer", one: "importer", many: "importers" },
};

function companies({ since, rankings, profiles }) {
  const views = {
    recent: { name: `Issued since ${since}`, of: `registrations issued since ${since}` },
    valid: { name: "Valid now", of: "valid registrations" },
    all: { name: "All, in any status", of: "registrations in any status" },
  };
  let role = "holder";
  let view = "recent";
  const body = element("div");
  const text = element("p", "said");
  text.setAttribute("role", "status");

  // What a company does, in numbers, and what for.
  function profile({ company }) {
    const { spellings, counts, groups: kinds, holder_values: values } =
      profiles[company];
    const grid = table(`registrations of ${company}`,
      ["As", `Since ${since}`, "Valid", "All"],
      Object.entries(ROLES).map(([key, { name }]) =>
        [name, counts[key].recent, counts[key].valid, counts[key].all]));
    const out = [element("h4", "", spanish(company)),
      element("div", "as-table", grid.querySelector("table"))];
    if (kinds[role].length) {
      out.push(element("p", "note",
        `What its valid registrations as ${ROLES[role].one} are for:`),
      bars(kinds[role].map(({ letter, count }) =>
        ({ name: groupName(letter), count }))));
    }
    if (counts.holder.valid) {
      const go = element("a", "button small",
        `See the ${number(counts.holder.valid)} valid that it holds`);
      go.href = link({ registration: VALID, holder: values });
      go.dataset.count = counts.holder.valid;
      out.push(go);
    }
    if (spellings > 1) {
      out.push(element("p", "note",
        `Its name is written in ${spellings} ways in the source.`));
    }
    return out;
  }

  function show() {
    const { companies: many, registrations: whole, in_top: inTop, top } =
      rankings[role][view];
    if (!top.length) {
      text.textContent = "No company to show here.";
      body.replaceChildren();
      return;
    }
    // Every registration has a holder, and not every one names the others.
    const named = role === "holder" ? "" : ` that name ${role === "importer" ? "an" : "a"} ${role}`;
    const these = top.length === 1
      ? `This company is the ${ROLES[role].one}`
      : `These ${top.length}, out of ${number(many)} companies, are the ${ROLES[role].many}`;
    text.textContent = `${these} of ${number(inTop)} of the ${number(whole)} ` +
      `${views[view].of}${named} (${share(inTop, whole)}).`;
    body.replaceChildren(
      explorer(top.map(({ name, count }) =>
        ({ name: spanish(name), company: name, count })), profile),
      table(`${ROLES[role].name}: ${views[view].name}`,
        ["Company", "Registrations"],
        top.map(({ name, count }) => [spanish(name), count])));
  }

  // Two rows of buttons: what the company does, and which registrations.
  function choice(label, options, current, set) {
    const row = element("div", "row choice", element("span", "", label));
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", label);
    const buttons = Object.entries(options).map(([key, { name }]) => {
      const node = element("button", "button small", name);
      node.type = "button";
      node.dataset.choice = key;
      node.addEventListener("click", () => {
        press(buttons, node);
        set(key);
        show();
      });
      return node;
    });
    press(buttons, buttons.find((node) => node.dataset.choice === current));
    row.append(...buttons);
    return row;
  }

  const node = element("section", "chart companies",
    element("h3", "", "Which companies have the most registrations?"),
    choice("Company as", ROLES, role, (key) => { role = key; }),
    choice("Registrations", views, view, (key) => { view = key; }),
    text, body,
    element("p", "note", "INVIMA gives no identifier for a company. Names that " +
      "differ only in accents, punctuation, spaces, legal form (S.A., S.A.S., " +
      "Ltda.) or plant count as one. Subsidiaries and misspelled names stay " +
      "apart. A registration counts for the companies it has now, and for each " +
      "one when it has several. This says nothing about sales."));
  node.dataset.chart = "companies";
  show();
  return node;
}

function groups({ groups: all, valid, companies: { groups: holders } }) {
  function codes(group) {
    return [
      element("h4", "", groupName(group.letter)),
      element("p", "note",
        `Its most frequent ATC codes, out of ${registrations(group.count)}. ` +
        "Select one to see its registrations."),
      bars(group.codes.map((code) => ({
        name: element("span", "", element("strong", "", code.code), " ",
          spanish(code.name ?? "")),
        count: code.count,
        href: link({ q: code.code, registration: VALID }),
      }))),
      element("p", "note", "The companies that hold most of them:"),
      bars((holders[group.letter] ?? []).map(({ name, count }) =>
        ({ name: spanish(name), count }))),
    ];
  }

  const twice = all.reduce((sum, { count }) => sum + count, 0) > valid;
  return chart("groups", "What are the valid registrations for?",
    "By the first letter of the ATC codes that INVIMA gives them. Select a " +
    "group to see its most frequent codes and companies.",
    explorer(all.map((group) => ({ ...group, name: groupName(group.letter) })), codes),
    element("p", "note", "The code says what the ingredient is generally used " +
      "for, not what each registration is approved for." +
      (twice ? " A registration with codes of two groups counts in both." : "")),
    table("valid registrations by ATC group",
      ["Group", "Letter", "Registrations", "Share"],
      all.map(({ letter, count }) =>
        [groupName(letter), letter, count, share(count, valid)])));
}

// A step for the lines behind the columns: 1, 2 or 5 and zeros.
function step(most) {
  const rough = Math.max(most / 4, 1);
  const zeros = 10 ** Math.floor(Math.log10(rough));
  return zeros * [1, 2, 5, 10].find((one) => one * zeros >= rough);
}

function years({ years: all, undated, snapshot }) {
  const each = step(Math.max(...all.map(({ count }) => count)));
  const top = Math.ceil(Math.max(...all.map(({ count }) => count)) / each) * each;
  const reading = element("p", "reading");
  const plot = element("div", "plot");
  for (let line = 0; line <= top; line += each) {
    const node = element("span", "line", element("span", "", number(line)));
    node.style.bottom = `${(100 * line) / top}%`;
    plot.append(node);
  }
  const columns = element("div", "columns", ...all.map(({ year, count }) => {
    const fill = element("span", "column-fill");
    fill.style.height = `${(100 * count) / top}%`;
    const node = element("span", "column", fill);
    if (year % 5 === 0) {
      node.append(element("span", "year", String(year)));
    }
    return node;
  }));
  // The columns are read one at a time, with the pointer or the arrow keys.
  columns.tabIndex = 0;
  columns.setAttribute("role", "slider");
  columns.setAttribute("aria-label", "Year of issue");
  columns.setAttribute("aria-valuemin", all[0].year);
  columns.setAttribute("aria-valuemax", all.at(-1).year);
  let at = 0;
  function read(index) {
    columns.children[at].classList.remove("on");
    at = Math.min(Math.max(index, 0), all.length - 1);
    columns.children[at].classList.add("on");
    const { year, count } = all[at];
    reading.replaceChildren(element("strong", "", String(year)),
      ` ${registrations(count)}`);
    columns.setAttribute("aria-valuenow", year);
    columns.setAttribute("aria-valuetext", `${year}: ${registrations(count)}`);
  }
  const point = (event) => {
    const box = columns.getBoundingClientRect();
    read(Math.floor(((event.clientX - box.left) / box.width) * all.length));
  };
  columns.addEventListener("pointermove", point);
  columns.addEventListener("pointerdown", point);
  columns.addEventListener("keydown", (event) => {
    const to = {
      ArrowLeft: at - 1, ArrowDown: at - 1, ArrowRight: at + 1, ArrowUp: at + 1,
      Home: 0, End: all.length - 1,
    }[event.key];
    if (to !== undefined) {
      event.preventDefault();
      read(to);
    }
  });
  read(all.reduce((best, { count }, index) =>
    (count > all[best].count ? index : best), 0));
  plot.append(columns);

  const left = [];
  if (undated.migration) {
    left.push(`${number(undated.migration)} dated 1999-01-01, which probably ` +
      "marks when records were loaded");
  }
  if (undated.empty) {
    left.push(`${number(undated.empty)} without a date`);
  }
  return chart("years", "When were the valid registrations issued?",
    "By the year of issue that INVIMA publishes. This is not how many were " +
    "issued each year: those that are no longer valid are not here.",
    reading, plot,
    element("p", "note", `${all.at(-1).year} goes up to the snapshot of ${snapshot}.` +
      (left.length ? ` Left out: ${left.join(", and ")}.` : "")),
    table("valid registrations by year of issue", ["Year", "Registrations"],
      all.map(({ year, count }) => [String(year), count])));
}

// Draws the overview in `root`, which stays empty when its data cannot be read:
// the search works without it.
export async function draw(root) {
  let data;
  try {
    const response = await fetch("data/overview.json");
    if (!response.ok) {
      return;
    }
    data = await response.json();
  } catch {
    return;
  }
  const source = element("a", "", "These numbers as data");
  source.href = "data/overview.json";
  root.replaceChildren(
    element("h2", "", "The catalog in numbers"),
    element("p", "note", "Counted from the snapshot of " +
      `${data.snapshot} of the CUM that INVIMA publishes on datos.gov.co. ` +
      "Every chart counts registrations. Valid means the status Vigente."),
    tiles(data),
    element("div", "charts",
      status(data),
      ...(data.changes ? [changes(data)] : []),
      companies(data.companies),
      ...(data.groups.length ? [groups(data)] : []),
      ...(data.years.length ? [years(data)] : [])),
    element("p", "note", source),
  );
}
