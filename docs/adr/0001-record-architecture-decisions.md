# ADR-0001: Record architecture decisions

- Status: accepted
- Date: 2026-11-29

## Context
late-sync is built in the open with Claude Code. Decisions made in chat are lost, and decisions made quietly in code are hard to review or explain.

## Options considered
1. **ADRs in the repo**, reviewed in pull requests: a small cost per decision, a durable record.
2. **PR descriptions only:** no extra files, but scattered.
3. **One design doc kept current:** one place to read, but the history of changed minds is lost.

## Decision
Every decision that would be expensive to reverse gets a short ADR in `docs/adr/`, using the headings here.

## Why
Reviewers and later sessions need to see why, not just what.

## Consequences
An ADR is written as accepted in the PR that adds it; merging is the acceptance. A merged ADR's decision isn't rewritten: a new ADR supersedes it. Typos and links can be fixed in place.
