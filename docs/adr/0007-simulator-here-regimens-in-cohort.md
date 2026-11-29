# ADR-0007: The simulator lives here; who uses which inhaler lives in synthetic-cohort

- Status: accepted
- Date: 2026-11-29

## Context
synthetic-cohort holds prescriptions but no inhaler use, no schedules that can be relied on, and too few patients with both a controller and a rescue inhaler a sensor fits (spec §5.1). Its spec excludes project-specific data, failure behaviour and volume.

## Options considered
1. **Everything here:** one repo to change, but Respiratory view couldn't share the inhaler assignments.
2. **Everything in synthetic-cohort, events included:** pushes delivery faults and volume into a repo that excludes them.
3. **Assignments and schedules in the cohort; sensors, events and faults here.**
4. **Use only the patients whose prescriptions already fit:** nothing invented, far too few people.

## Decision
Option 3. synthetic-cohort adds inhalers and schedules in a new version, marked as from Synthea or assigned. late-sync pins that tag and generates events itself.

## Why
Facts about the people belong with the people and can be shared; how a simulated sensor misbehaves is this project's business.

## Consequences
A change in another repo comes first (spec §11, slice 0). Adding a separate file keeps existing consumers' data byte-identical. The assigned inhalers are not in the FHIR bundles, so this project's FHIR output has to carry them.
