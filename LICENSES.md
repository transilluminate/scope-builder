# Licences

This repository mixes code, our own content, and data from other organisations. Each has its own terms.

| What | Where | Licence |
|---|---|---|
| **Code** | `build.py`, `src/`, `tools/`, `tests/`, `.github/` | [MIT](LICENSE) |
| **Our own content**: menus, profiles, route mappings, documentation and the explanatory text in the built pages | `data/trusts/*/menu.csv`, `profiles.csv`, `profiles/`, `trust.csv`, `data/legal/routes.csv`, `data/frozen_ids.csv`, `*.md` | [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/) |
| **Legislation**: the Misuse of Drugs Regulations 2001 and the named lists transcribed from it | `data/legal/cd_named.csv`, `data/legal/professions.csv`, `data/legal/sources.csv` | Crown copyright, [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) |
| **dm+d**: medicine codes and names, controlled-drug schedules, from the NHS Dictionary of Medicines and Devices | dm+d columns of `data/medicines.csv`, `data/dmd/` | NHSBSA via NHS TRUD, under the [Open Government Licence for TRUD](https://isd.digital.nhs.uk/trud/users/guest/filters/0/licence/1) |
| **Formulary statuses** | `data/formularies/*/formulary.csv` | Belong to each formulary's owner. See below. |

## Attribution

If you reuse the data, keep this statement:

> Contains public sector information licensed under the Open Government Licence v3.0. Medicine data from the NHS Dictionary of Medicines and Devices (dm+d), NHS Business Services Authority, via NHS TRUD. Legislation: Misuse of Drugs Regulations 2001, legislation.gov.uk.

CC BY 4.0 content should be credited to "Prescribing Scope Builder contributors", with a link to this repository.

## Shared look

`src/core/` holds copies of the colours, buttons, fields and dialogs that Casebook, Casebook Media and this project share, from [casebook-core](https://github.com/transilluminate/casebook-core). Each file names the version it came from.

## Icons

The icons in the bar at the top of each page are from [Lucide](https://lucide.dev/), under the [ISC License](https://lucide.dev/license).

## Fonts

The pages embed Casebook's typefaces, so they look the same as Casebook and still make no network requests. The latin subsets come from the Fontsource packages:

- **Atkinson Hyperlegible Next** and **Atkinson Hyperlegible Mono**, from the Braille Institute of America
- **Source Serif 4**, from Adobe

All three are under the [SIL Open Font License 1.1](https://openfontlicense.org/). Each one's licence text is in `src/fonts/`.

## Not included

No drug classification is used. The dm+d supplementary file (BNF and ATC codes) isn't downloaded:

- **BNF:** In December 2026 Pharmaceutical Press told us that linking to the BNF, from inside the NHS or outside it, and using the BNF's hierarchy (the order and structure of its chapters) each need a licence. Each licence normally costs £15,450 a year, £30,900 for both, before any NHS discount. We have neither. Nothing in the builder groups, sorts or labels medicines by BNF chapter or code, and nothing links to bnf.nice.org.uk. The BNF is only named, as a reference to check.
- **ATC:** the builder doesn't need it, and the codes carry the WHO Collaborating Centre's own copyright terms.

Medicines are grouped by the clinical areas in each Trust's own menu (`system` in `menu.csv`).


## AI summaries

`data/one_liners.csv` holds one-line medicine summaries written by an AI model. No clinician has checked them. There are two kinds:

- **From product information:** written from the manufacturer's EU or US text, paraphrased, labelled EU or US, credited and linked.
  - **European Medicines Agency:** reuse is allowed if EMA is acknowledged as the source ([legal notice](https://www.ema.europa.eu/en/about-us/legal-notice)). The product information itself is the marketing-authorisation holder's text, so it is paraphrased, not copied.
  - **US FDA labels, via openFDA:** public domain (CC0) unless noted ([terms](https://open.fda.gov/terms/)). Text that a manufacturer supplied to the FDA is excluded, so it is paraphrased with the same care.
  - The AI agents that wrote and reviewed these lines were given only the EMA or FDA text, not the BNF. That is evidence of how they were made, not proof that an AI model never saw BNF text in training.
- **From general knowledge:** written by the AI model with no source, and labelled that way beside the text. Nobody can say where the model learned them.

## Links to emc (SPCs and leaflets)

Datapharm, which runs the [electronic medicines compendium](https://www.medicines.org.uk/emc), gave permission in December 2026 for non-commercial links from the builder. Each medicine card has an "SPC ↗" link that opens emc's own search for the medicine's name, where the reader picks the current SPC or patient leaflet. The builder:

- copies no emc content;
- never fetches, scrapes or checks emc pages, by script or by hand in bulk, and keeps no list of emc product pages;
- only builds a search link from the medicine's name when someone clicks it.

## Formulary data

Formulary statuses come from reports that a person saved from the formulary's public website. The import script never fetches anything itself.

**What we use is deliberately small.** For each medicine in `data/medicines.csv` (331 for SWL) we keep one thing: whether the formulary lists it, as Y, or blank for not found. The build refuses anything more in `formulary.csv`. A second file, `names.csv`, is our own hand-made mapping for the 17 medicines listed under a different name (Entonox as nitrous oxide).

We do not copy or show restrictions, guidance, traffic-light ratings, links, its full list or any other content. The entries we saved hold no dm+d codes, so we match by name; the codes in this repository come from NHS dm+d, not from any formulary. The import also produces a full list of the saved reports and what each medicine matched, for checking. That stays on the importer's own computer (`.cache/`, which git ignores) and is never committed or published. Versions of this repository before 28 December 2026 also held the matched entry names, a restricted flag and links; those remain in its git history.

Each formulary records its licence and permission status in its `about.csv`, and the About page of every Trust using it shows them.

| Formulary | Used by | Licence | Permission |
|---|---|---|---|
| South West London Joint Medicines Formulary (`swl`) | KRFT | Not established: a publicly available website with no licence information found | Requested 28 Nov 2026 via KRFT pharmacy; awaiting reply |

Whoever adds a formulary should confirm that the formulary's owner is happy for the statuses to be republished before the repository or site is public.

## No warranty

None of this is clinical advice or prescribing authority. The [MIT licence](LICENSE) and CC BY 4.0 both exclude warranties, and the disclaimer in the built pages applies.
