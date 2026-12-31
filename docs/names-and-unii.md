# Other names and UNII

INVIMA writes one substance in many ways. The search joins them, so `aspirina`
also finds the registrations that say `ACIDO ACETIL SALICILICO`, and shows the
UNII of each substance: the code that the FDA gives it.

The names and the codes come from the
[Colombian medicines normalizer](https://github.com/juandavidalvarez9/colombia-medicines-normalizer),
whose [data card](https://github.com/juandavidalvarez9/colombia-medicines-normalizer/blob/main/docs/data-card.md)
says how each one was found. This project has a copy of the part it needs, in
`src/colombia_medicines_catalog/ingredients/`. Its terms are in
[LICENSE-DATA.md](../LICENSE-DATA.md).

## What the search does with them

- Words of the search that are a whole name of a substance, or its UNII, match
  every presentation with that substance. The other words must still be there:
  `aspirina 100` asks for 100 too.
- Only whole names count. `niacina` does not find niacinamida, which is
  another substance, and `vitamina` finds only what says it.
- Accents, case, spaces and hyphens do not matter.
- It only adds matches. `--as-written`, or "Only as written" on the page, leaves
  them out.
- Each registration that only another name found says which one.

## The files

| File | What it has |
| --- | --- |
| `texts.csv` | 20,314 texts of the CUM, in lower case and without accents, each with its substance. A text that names several substances, or none, is not there |
| `substances.csv` | 3,505 substances: name in Spanish, other names, UNII and whether a person reviewed the code. 140 have another name and 2,102 have a UNII |
| `source.json` | The version of the normalizer they were copied from, and the SHA-256 of each file read |

## What is not copied

- **A misspelling is not a name.** `KETONAZOL` leads to ketoconazole, so
  `ketoconazol` finds it, but it is not shown as a name.
- **A name with a salt or an ester is not a name of the base.** `tenofovir` finds
  every tenofovir. `tenofovir disoproxilo` does not find tenofovir alafenamide.
- **Four names that say something else alone.** The normalizer joins "Isosorbide",
  "Isorbide" and "Isosorbide-5" to isosorbide mononitrate because of the rest of
  their texts, and "N imino ácido diacético" to etifenin. Alone, they name other
  substances.
- The same words in another order, such as "Mefenámico ácido".
- CAS numbers, structures and codes of other systems are not in the normalizer,
  and are not here.

## How good they are

**Most have not been reviewed.** A person reviewed 86 of the codes, and the page
says of each code whether it is one of them. Nobody has reviewed which names go
together. The normalizer measured its lists with samples: 195 of 200 texts led to
the right ingredient, and 99 of 100 codes were right.

Measured on the snapshot of 2026-12-16:

| What | Result |
| --- | --- |
| Registrations with a substance of the list | 36,180 of 36,267 (99.8%) |
| Registrations that show a UNII | 34,982 (96.5%) |
| Names that find more registrations than before | 653 of 3,685 |
| Registrations that a name added without its substance | 0 |
| 62 searches with real products, ingredients, companies and codes | None lost a match or changed its order |
| 60 pairs of a name and a text it now finds, drawn at random and read one by one while building this | All of the same substance |

| Search | Registrations before | Now |
| --- | --- | --- |
| `aspirina` | 19 | 123 |
| `clorfenamina` | 51 | 225 |
| `adrenalina` | 29 | 75 |
| `dextrosa` | 238 | 342 |
| `paracetamol` | 1,012 | 1,122 |
| `dipirona` | 138 | 141 |

The gain is small when the name is the one of the ATC code, as in `paracetamol`:
the search already read the names of those codes.

## How to read a UNII

- It is the code of the base, without the water or the salt that the product
  declares: losartan, not losartan potassium.
- A few codes belong to more than one substance here, such as dimethicone and
  simethicone.
- One substance does not mean that two medicines can replace each other.
- The link of each code goes to the FDA's page, which does not always open.

## What it does not do

- It has names in Spanish, as the CUM writes them. `acetaminophen` finds nothing.
- It does not fix the spelling of a search.
- A text that INVIMA writes for the first time in a later snapshot is not in the
  copy. It is found as it is written, and shows no UNII. `colmed demo` prints the
  part of the presentations that have a substance of the list.

## How to refresh it

Change `COMMIT` in `scripts/copy_substances.py` to a newer version of the
normalizer, run it and review the changes:

```sh
uv run python scripts/copy_substances.py
```
