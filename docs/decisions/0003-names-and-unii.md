# 3. How the names and the UNII reach the search

- **Date:** 2026-12-31
- **Status:** accepted

## Context

The search compared words as INVIMA writes them. The Colombian medicines
normalizer already knows which texts of the CUM name one substance, its other
names and its UNII. `colmed search` must work with one command and without
other downloads than the release, and the page must find the same.

## Decision

1. **A copy inside the package.** `scripts/copy_substances.py` takes the part that
   the search needs from one version of the normalizer, and writes it with that
   version and the SHA-256 of what it read. A change is a pull request that
   shows which names and codes change.
2. **Whole names only.** A part of a name would find other substances: `niacina`
   is a part of niacinamida, and `500` could be a part of any name with a number.
3. **The names add and never take away.** What was found before is still found, in
   the same order, and an option leaves the names out.
4. **The data keeps its license.** It is CC BY-SA 4.0 and the code is MIT.

## What was not chosen

| Option | Why not |
| --- | --- |
| Depend on the normalizer's package | It is not on PyPI yet, and PyPI does not accept a package that depends on a repository. It also takes its lists from the releases of this one, so each would wait for the other |
| Download the lists when the page is built | The command would need them too, and a change there would change the search here without a review |
| Add the names to the searchable text | A part of a name would match, and the page could not say why it found something |
| Publish them as a table of each data release | It is what INVIMA publishes, and these are proposals that most have not been reviewed |

## Consequences

- The copy gets old. A new text of the CUM has no name until someone runs the
  script again.
- The package grows by about 0.3 MB and the page downloads 4% more.
