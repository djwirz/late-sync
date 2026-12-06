# Simulator parameters: invented or sourced

Spec §8 says each simulator parameter is written down as invented or sourced from public material. This is that list. Every value in `Settings` and the constants in `src/late_sync/simulate.py` appears here, and a test checks it.

**Almost everything is invented.** The public sources below support that a kind of fault happens. None of them gives a rate that fits this simulator, so no value here is taken from a study. Where a source backs the existence of a fault, the *value* is still invented. Nothing comes from memory of any company's product or data. Synthetic data only; not a medical device.

## Sources read (2026-12-07)
- **Novartis, statistical analysis plan for ClinicalTrials.gov NCT03379233**, draft dated 18 March 2018 (a 24-week COPD trial with a connected inhaler). It says the inhaler's clock showed an "abnormally high rate" of internal real-time clock resets, that the time of each reset is unknown, that actual time and day of inhalations could not be determined after a reset, and that the study was terminated early (7 of 52 enrolled subjects were randomised). No rate or size of the resets is given. Basis for the clock resets in slice 4.
- **Kuipers et al., "Self-Management Maintenance Inhalation Therapy With eHealth (SELFIE)", J Med Internet Res 2019;21(5):e13551.** 32 patients, 932 doses checked against patient reports with one electronic inhaler monitor: about 85% of registrations matched, about 3.5% were recorded without a matching patient report, and 11.1% of patient-reported inhalations were not recorded. Some patients reported technical problems and delayed synchronisation with the phone. It supports both missing records and delayed syncs. Patient reports are self-reported, so the figures are rough.
- **HL7 FHIR Personal Health Device implementation guide (v2.0.1), "Consuming the PHD Profile FHIR Resources".** Devices that send stored data must include timestamps; the gateway may correct a device's times and flags a time fault; Observation identifiers exist to prevent duplicates on upload. It does **not** describe devices re-uploading old records, so duplicates here rest on the spec's own lost-acknowledgement story, not on this guide.

Not found: a source for a daylight-saving clock shift in an inhaler monitor, or for a share of monitors failing before upload. An earlier research note mentioned both; neither is claimed here.

## Parameters
| Parameter | Value | Basis |
|---|---|---|
| `near_chance` | 0.5 to 0.95 per patient | invented |
| `sync_hours` | 6 to 23 local | invented |
| `gap_chance_per_day`, `gap_days` | 0.02, 3 to 21 days | invented. Delayed syncs are reported in SELFIE; the size is not |
| `lost_sensor_chance` | 0.10 | invented |
| `withhold_chance` | 0.02 | invented |
| `resend_chance` | 0.10 | invented. A lost acknowledgement is the spec's story (§1), not found in a source |
| `shuffle` | on | invented |
| `malformed`, `unknown_sensor`, `conflicting` | 3 each (counts) | invented, to exercise the dead letters |
| `controller_steady_share` | 0.7 | invented |
| `controller_steady_rate` | 0.93 to 1.0 | invented |
| `controller_lapsing_rate` | 0.5 to 0.85 | invented |
| `spell_chance_per_day`, `spell_days`, `spell_take_chance` | 0.02, 3 to 10 days, 0.15 | invented |
| `clock_offset_s` | up to 120 s | invented |
| `drift_ppm`, `wobble_ppm` | 100, 30 | invented, loosely a cheap quartz clock |
| `reset_chance` | 0.10, a jump of 1 hour to 40 days | **fault sourced, value invented.** Clock resets with unknown timing are in the Novartis plan; its rate is not given |
| `edge_uses` | on | invented. The 25-hour day on 2026-11-01 is a calendar fact, not a sensor behaviour |
| `settle_days` | from `config.py` | invented |
| `CONTROLLER_DOSE_TIMES` | 08:00 and 20:00 | invented |
| `PUFF_GAP_SECONDS` | 30 | invented |
| `RESCUE_DAY_CHANCE`, `RESCUE_WINDOW_START_HOURS`, `RESCUE_WINDOW_HOURS` | 0.12, 07:00, 16 hours | invented |
| Regimens (puffs per dose, doses per day) | per patient | from `synthetic-cohort` v0.3.0, where each is marked assigned or from Synthea |

## A fault the simulator does not model
SELFIE found that about 11% of patient-reported inhalations were never recorded by the monitor. In late-sync a sensor's counter only counts the puffs it recorded, so a puff the sensor never recorded leaves no gap to see. A `confirmed` day could then be missing a puff and still be proven complete. The simulator makes no such puff, so invariant 3 holds in the checker for the faults it does inject. It is a limit of any completeness proof built on a sensor's own counter, and no claim here covers it. Modelling it would be a new ADR.
