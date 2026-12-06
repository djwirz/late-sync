# The late-data study

**A method demonstration on synthetic data, not a finding.** Every setting swept is invented ([simulator-parameters.md](simulator-parameters.md)), so nothing here says how real patients or real sensors behave. Not a medical device; gives no clinical advice.

## The question
Sensors reach a phone late. If you read adherence from whatever has arrived, how wrong is it, and what changes if you only report days the pipeline can prove complete?

## The method
`uv run late-sync study` runs the seeded simulator in memory (no Kafka, no Postgres) for the cohort's 20 controller sensors over three seeds. For each of four invented "how often is the phone near" settings it reads controller adherence (doses taken over doses scheduled) at 0, 3, 7, 14 and 28 days after the period ends, using only the records that had arrived by then. Two readings:

- **Naive:** every received puff counted on the day of its raw sensor time, and every day counted, so a day with no data counts as zero doses.
- **Aware:** `confirmed` days only, using the pipeline's own day logic (`days.role_days`, which the adherence worker also calls). The days it leaves out are counted, not guessed.

Both are compared with the simulator's truth. The study reads the truth the way the checker does, which is why `study.py` is on the truth-reader list ([ADR 0014](adr/0014-study-shares-the-day-logic.md)).

![Naive and aware controller adherence by how late you look](late-data-study.svg)

## What it shows (in this simulation)
- **The true figure is about 80%.** The invented behaviour was set that way.
- **The naive figure reads low, by about 6 to 15 points.** Silence counts as zero. With the phone almost always near it is still about 6 points low a month after the period ends. That gap does not close by waiting, because it comes from sensors that stopped and puffs that never arrive. With the phone rarely near it starts about 15 points low and is still about 7 points low after four weeks.
- **The aware figure equals the truth on every day it reports.** Off by zero doses in all 20 settings, which is invariant 3 holding under the faults the simulator injects.
- **What it costs is coverage.** It reports about 91 to 96 percent of days in most settings. With the phone rarely near, only about 77 percent at the period's end, rising to about 92 percent after four weeks. A day it can't prove is left out, and the figure says how many.

## Limits of the comparison
- **The aware figure matching the truth overall is partly the simulator's doing.** Days that go unconfirmed look like confirmed days here, because who stops syncing doesn't depend on how well they take their doses. In real data a patient who disengages might do both, and the aware figure could then be biased. This study cannot say.
- **It is also blind to puffs a sensor never recorded** ([simulator-parameters.md](simulator-parameters.md)). Those leave no gap in the counter, so no completeness proof catches them.
- **Controller only**, pooled over patients; rescue use is not compared.
- **Three seeds, four settings:** rough shapes, not estimates with error bars.
