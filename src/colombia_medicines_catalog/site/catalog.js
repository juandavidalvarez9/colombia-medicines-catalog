// The data of the search page and what can be asked of it. Nothing here
// touches the page.
//
// data/presentaciones.ndjson.gz has one JSON array per presentation, already
// in the order of the search, with `registro`, a number that the presentations
// of one registration share, and `texto`, the searchable text in lower case
// and without accents. A presentation matches when its text contains every
// word of the search. Words that are a whole name of one of its substances, or
// its UNII, match it too. `sustancias` says which they are, by their place in
// data/substances.json. The matches are grouped by registration, in the order
// they first give them, as `colmed search` does.

export const column = {};
export let meta = null;
export const rows = [];
export const substances = [];
const names = new Map(); // the substances that have each name, and each UNII

// The columns that a filter can choose from.
export const FILTERS = ["estadoregistro", "estadocum", "forma", "titulares"];

// A text made comparable as the search makes its own with
// lower(strip_accents(text)): accents first, then case. "ñ" becomes "n".
export function plain(text) {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

// The letters and numbers of a text: spaces and hyphens do not tell two names
// apart.
function squeezed(text) {
  return plain(text).replace(/[^a-z0-9]/g, "");
}

export function words(text) {
  return text.split(/\s+/).filter(Boolean).map(plain);
}

async function fetchOk(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`${url}: HTTP ${response.status}`);
  }
  return response;
}

// The bytes of a response, telling how much has arrived. The part is null
// when the server does not say the size.
async function bytesOf(response, progress) {
  const size = Number(response.headers.get("content-length"));
  const chunks = [];
  let got = 0;
  const reader = response.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    chunks.push(value);
    got += value.length;
    progress(size ? Math.min(got / size, 1) : null);
  }
  return new Blob(chunks);
}

export async function load(progress = () => {}) {
  rows.length = 0;
  meta = await (await fetchOk("data/meta.json")).json();
  const known = await (await fetchOk("data/substances.json")).json();
  substances.splice(0, substances.length, ...known.map(
    ([name, others, unii, reviewed]) => ({ name, others, unii, reviewed }),
  ));
  names.clear();
  substances.forEach(({ name, others, unii }, place) => {
    for (const text of [name, ...others, unii].filter(Boolean)) {
      const key = squeezed(text);
      const item = { text, of: name, place, code: text === unii };
      names.set(key, [...names.get(key) ?? [], item]);
    }
  });
  meta.columns.forEach((name, index) => {
    column[name] = index;
  });
  const data = await bytesOf(
    await fetchOk("data/presentaciones.ndjson.gz"), progress,
  );
  let stream = data.stream();
  // A server may send the file already unpacked; packed data starts 1f 8b.
  const start = new Uint8Array(await data.slice(0, 2).arrayBuffer());
  if (start[0] === 0x1f && start[1] === 0x8b) {
    stream = stream.pipeThrough(new DecompressionStream("gzip"));
  }
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  // Many values repeat (form, status, holder): keep one copy of each, which
  // saves memory. The searchable text is nearly always unique.
  const seen = new Map();
  const share = (cell, index) => {
    const list = Array.isArray(cell);
    if ((typeof cell !== "string" && !list) || index === column.texto) {
      return cell;
    }
    const key = list ? `[${cell}]` : cell;
    const kept = seen.get(key);
    if (kept !== undefined) {
      return kept;
    }
    seen.set(key, cell);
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
  const registrations = countRegistrations(rows);
  if (registrations !== meta.registrations) {
    throw new Error(
      `the data has ${registrations} registrations, not ${meta.registrations}`,
    );
  }
}

export function countRegistrations(some) {
  return new Set(some.map((row) => row[column.registro])).size;
}

// The whole names that a search has, such as "vitamina c" in "vitamina c 500".
// A name inside a longer one does not count: "alcohol isopropílico" does not
// mention alcohol.
function mentions(wanted) {
  const found = [];
  for (let size = wanted.length; size > 0; size -= 1) {
    for (let start = 0; start + size <= wanted.length; start += 1) {
      const stop = start + size;
      const inside = found.some((one) => one.start <= start && stop <= one.stop);
      const has = names.get(squeezed(wanted.slice(start, stop).join("")));
      if (has && !inside) {
        found.push({ start, stop, names: has });
      }
    }
  }
  return found.sort((a, b) => a.start - b.start);
}

// Each word of a search, with the places of the substances that it can stand
// for: as part of a name or as a UNII. `asWritten` leaves both out.
function asked(text, asWritten = false) {
  const wanted = words(text);
  const found = asWritten ? [] : mentions(wanted);
  return wanted.map((word, at) => {
    const items = found
      .filter((one) => one.start <= at && at < one.stop)
      .flatMap((one) => one.names);
    return {
      word,
      any: new Set(items.map((item) => item.place)),
      code: new Set(items.filter((item) => item.code).map((item) => item.place)),
    };
  });
}

const has = (row, places) =>
  places.size > 0 && row[column.sustancias].some((place) => places.has(place));

const written = (row, { word, code }) =>
  row[column.texto].includes(word) || has(row, code);

// The presentations that have every word. `asWritten` leaves out the other
// names and the UNII.
export function matching(text, asWritten = false) {
  const wanted = asked(text, asWritten);
  return rows.filter((row) =>
    row[column.texto] !== null &&
    wanted.every(({ word, any }) => row[column.texto].includes(word) || has(row, any)));
}

// Whether only another name found a registration: none of its presentations
// that match has every word written.
export function byName(text) {
  const wanted = asked(text);
  return (group) =>
    !group.some((row) => wanted.every((one) => written(row, one)));
}

// The names that found it, as `colmed search` tells them.
export function foundBy(text, group) {
  if (!byName(text)(group)) {
    return [];
  }
  const [first] = group;
  const missing = asked(text).map((one) => !written(first, one));
  return mentions(words(text))
    .filter(({ start, stop }) => missing.slice(start, stop).includes(true))
    .flatMap((one) => one.names)
    .filter((item) => first[column.sustancias].includes(item.place));
}

// The substances of a registration, in the order its presentations give them.
export function substancesOf(group) {
  return [...new Set(group.flatMap((row) => row[column.sustancias]))]
    .map((place) => substances[place]);
}

// `filters` has a Set of values for each column; an empty one asks nothing.
export function filtered(some, filters, except = null) {
  const asked = FILTERS
    .filter((name) => name !== except && filters[name].size)
    .map((name) => [column[name], filters[name]]);
  return asked.length
    ? some.filter((row) => asked.every(([index, values]) => values.has(row[index])))
    : some;
}

// The presentations grouped by registration, in the order they first give them.
export function grouped(some) {
  const groups = new Map();
  for (const row of some) {
    const key = row[column.registro];
    const group = groups.get(key);
    if (group) {
      group.push(row);
    } else {
      groups.set(key, [row]);
    }
  }
  return [...groups.values()];
}

// The values of a column and how many registrations have each, most first.
export function options(some, name) {
  const found = new Map();
  for (const row of some) {
    const value = row[column[name]];
    if (value === null) {
      continue;
    }
    if (!found.has(value)) {
      found.set(value, new Set());
    }
    found.get(value).add(row[column.registro]);
  }
  return [...found]
    .map(([value, registrations]) => ({ value, count: registrations.size }))
    .sort((a, b) => b.count - a.count || (a.value < b.value ? -1 : 1));
}

const compare = new Intl.Collator("es", { numeric: true }).compare;

// The first order is the one of `colmed search`: valid registrations first.
export function sorted(groups, order) {
  const name = (group) => group[0][column.producto] ?? "";
  const ways = {
    az: (a, b) => compare(name(a), name(b)),
    za: (a, b) => compare(name(b), name(a)),
    most: (a, b) => b.length - a.length,
  };
  return ways[order] ? [...groups].sort(ways[order]) : groups;
}

// What all the presentations of a registration have alike is shown once;
// a field that differs between them is shown on each, as `colmed search` does.
export function split(group) {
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

// What the search box can suggest: the ingredients, companies and products of
// the data, those with most registrations first. Made once, when needed. Two
// spellings that the search takes as one, with and without accents, are one.
// An ingredient that is another name of a substance says of which.
const KINDS = [
  { kind: "Ingredient", name: "principios", join: " + ", most: 3 },
  { kind: "Company", name: "titulares", join: " / ", most: 2 },
  { kind: "Product", name: "producto", join: null, most: 8 },
];
const LONGEST = 80; // some ingredients carry their whole composition text
let known = null;

function learn() {
  const firsts = grouped(rows).map((group) => group[0]);
  const used = new Map();
  for (const row of firsts) {
    for (const place of row[column.sustancias]) {
      used.set(place, (used.get(place) ?? 0) + 1);
    }
  }
  return KINDS.map(({ kind, name, join, most }) => {
    const items = new Map();
    for (const row of firsts) {
      const cell = row[column[name]] ?? "";
      for (const text of new Set(join ? cell.split(join) : [cell])) {
        if (text && text.length <= LONGEST) {
          const key = plain(text);
          const item = items.get(key) ?? { kind, text, plain: key, count: 0 };
          item.count += 1;
          items.set(key, item);
        }
      }
    }
    if (kind === "Ingredient") {
      for (const [place, count] of used) {
        const { name, others } = substances[place];
        for (const text of [name, ...others]) {
          const key = plain(text);
          const item = items.get(key) ?? { kind, text, plain: key, count };
          if (text !== name) {
            item.same = name;
          }
          items.set(key, item);
        }
      }
    }
    return {
      items: [...items.values()].sort((a, b) =>
        b.count - a.count || (a.plain < b.plain ? -1 : 1)),
      most,
    };
  });
}

export function suggestions(text, limit = 8) {
  const wanted = words(text);
  if (wanted.join("").length < 2) {
    return [];
  }
  known ??= learn();
  const typed = wanted.join(" ");
  const found = [];
  for (const { items, most } of known) {
    const fits = items.filter((item) =>
      item.plain !== typed && wanted.every((word) => item.plain.includes(word)));
    // Those that start as the search does come first, each part by count.
    const starts = (item) => item.plain.startsWith(wanted[0]);
    const best = [...fits.filter(starts), ...fits.filter((item) => !starts(item))];
    found.push(...best.slice(0, Math.min(most, limit - found.length)));
  }
  return found;
}
