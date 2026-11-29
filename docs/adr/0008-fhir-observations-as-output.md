# ADR-0008: Publish adherence as FHIR R4 resources

- Status: accepted
- Date: 2026-11-29

## Context
Respiratory view is planned as a SMART on FHIR app showing controller and rescue use. The SMART Health IT launcher's hosted patients aren't this cohort.

## Options considered
1. **FHIR Observations loaded into a FHIR server holding the cohort:** the app reads one standard API; the mapping takes care.
2. **A custom REST API:** simpler, and the app would need two APIs.
3. **The app reads Postgres or Parquet:** couples it to this project's internals.

## Decision
Option 1: per-day Observations whose `status` carries the day's certainty, plus a Device per sensor, loaded into HAPI.

## Why
It is the standard shape, and `preliminary`, `final` and `amended` say what this pipeline needs to say.

## Consequences
Respiratory view launches against a server holding this data, not the public launcher's patients. Its planning must check how SMART authorization sits in front of it. Puff counts may need a local code system.
