# What failed and how I fixed it

## 1. The network test passed with the network switched on

**What happened.** One test checked that sandboxed code can't reach the network by connecting to 1.1.1.1 and expecting an error. It passed. I then removed the sandbox's network isolation on purpose, and it still passed.

**Why.** The development machine blocked that address by itself. The test was measuring the machine, not the sandbox.

**Fix.** The test now opens a listener on the host, confirms it can be reached, then tries it from inside the sandbox. With isolation removed, the test fails, as it should.

**Lesson.** A security test only counts once you've seen it fail with the protection removed.

## 2. From your first eval run

Open the trace in `runs/` for a case that failed and fill this in:

- **What happened:** which case, which check, how many of the trials
- **Why:** quote the step in the trace where it went wrong
- **Fix:** the prompt, tool or code change
- **Before and after:** scores for all cases, not only this one
