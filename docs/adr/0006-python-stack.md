# ADR-0006: Python for everything

- Status: accepted
- Date: 2026-11-29

## Context
Dan wants much more Python work. The pipeline has no part that needs another language.

## Options considered
1. **Python throughout:** one toolchain; consumers are slower than on the JVM.
2. **Java or Scala:** Kafka's native ground; Dan doesn't want Java.
3. **Python with a Go or TypeScript part:** more breadth, no need for it.

## Decision
Option 1: Python 3.12 with uv, ruff, strict mypy, pytest and Hypothesis.

## Why
The volume is small, and the interesting part is correctness.

## Consequences
Kafka Streams isn't available. Throughput claims shouldn't be made without measuring.
