# ADR-0011: How adherence days map to FHIR, and how the cohort is loaded so its ids survive

- Status: accepted
- Date: 2026-12-06

## Context
ADR 0008 chose FHIR R4 `Observation`s per patient, day and role, with a `Device` per sensor, loaded into HAPI beside the cohort. Slice 6 builds it and has to settle what ADR 0008 left open (spec §12 Q1, Q5, Q7): what a day with no proof is exported as, whether the cohort's patient ids survive loading, and which code a puff count gets.

The cohort's bundles are Synthea transactions: every entry is a `POST` with a `urn:uuid` full URL, so HAPI assigns new ids on load. An app that knows a patient by the cohort's id would not find them.

## Options considered
For days with no proof:
1. **Leave them out.** An absent Observation looks the same as "no data to show"; it is the silence this project says is not zero.
2. **Export them**, status `registered`, with `dataAbsentReason` and no value.

For ids:
3. **Load the bundles as they are** and map ids afterwards: ids differ from the cohort's.
4. **Convert the bundles on load to `PUT {Type}/{id}`** and rewrite `urn:uuid` references to `{Type}/{id}`. Conditional references (`Practitioner?identifier=…`) are left alone and resolve against the shared hospital and practitioner bundles, loaded first.

For the code:
5. **A standard code.** A LOINC search on 2026-12-06 found only an ordinal Asthma Control Test item about how often a rescue inhaler was used (82672-7), not a daily puff count.
6. **A local code system** under the reserved `example.org` domain.

## Decision
Options 2, 4 and 6.
- One `Observation` per patient, role and day of the period, id `adh-{role}-{patient_id}-{day}`, so exporting again updates rather than duplicates. Status: `final` for `confirmed`, `preliminary` for `provisional`, `amended` if a confirmed day was ever replaced, `registered` for a day with no stored row.
- A number only where one may be given (invariant 4): exact on `final` (zero included), `valueQuantity` with `comparator: ">="` on a provisional day that saw puffs, and `dataAbsentReason: temp-unknown` otherwise.
- `effectivePeriod` is the local day's real start and end (25 hours on 2026-11-01). Every Observation carries "Synthetic data. Not a medical device; gives no clinical advice."
- The `Device` carries the assigned regimen, labelled as assigned by the synthetic cohort (spec §6).
- The cohort is loaded for the 20 patients that have inhalers, after the two shared bundles, as PUTs with their own ids. HAPI accepted this on 2026-12-06 and kept the ids (HAPI 9.0.0).

## Why
Saying "nothing proven about this day" is the point of the project, so it is exported, not implied. `>=` stops a reader taking "at least 3" for "3". Keeping the cohort's ids lets Respiratory view use one id for a patient across the cohort and the adherence data.

## Consequences
- Up to 91 Observations per patient and role are exported, most of them `final`; unknown days add volume (225 of 3,640 for seed 1).
- The loader changes how the cohort's bundles are loaded, not the bundles; synthetic-cohort is untouched.
- The local code system is not a standard; if a suitable standard code appears, a new ADR can supersede this choice.
- HAPI reuses a cached search for a minute, so the check asks with `Cache-Control: no-cache`; without it the check read stale counts in the first run of the test.
- HAPI's image has no shell, so Compose has no healthcheck for it; `late-sync fhir` waits for `/fhir/metadata` itself.
