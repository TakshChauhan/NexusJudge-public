# NexusJudge — Architecture

## One-paragraph summary

NexusJudge runs C++ submissions against a problem and, when a submission is wrong, **finds a small input that
proves it wrong**. Two finders compete under fixed caps (not equal budgets; see Evaluation):

1. **Stress tester (baseline):** random generator, then reference vs submission, then shrink.
2. **LLM agent:** proposes targeted inputs as *data*, verified the same way.

A failure is reported only after it is verified: the input passes the validator, and the reference and the
submission disagree on it. The headline result is a measured comparison of the two finders on a fixed set of
buggy solutions.

## Components

```
                 ┌──────────────────────── Python: nexus/ (orchestrates only) ────────────────────────┐
problems/<slug>/ │  stress.py   gen.py(seed, size) ─────────────┐                                     │
  statement.md   │                                              ▼                                     │
  ref, brute     │  agent.py ⇄ llm/ (JSON: inputs | params)  verify.py  the gate:                     │
  gen.py PARAMS  │    ▲ feedback: invalid / passed ◀─────────  validator → ref → submission → compare │
  validator.py   │                                              │ failing input                       │
  model.py       │                                              ▼                                     │
  bugs/*.cpp|.c  │                                   shrink.py  ddmin + value pass, gated each step   │
  bugs.yaml      │                                              ▼                                     │
                 │                                   finding JSON (+ explanation call for the LLM)    │
                 │  judge.py     compile + run + verdict (AC WA TLE MLE RE OLE CE IE)                 │
                 │  evaluate.py  5 arms × every bug, caps, seeds, journal/resume, re-verify, replay   │
                 │  analyze.py   tables from results files only (stdlib; imports nothing from nexus)  │
                 └───────────────┬────────────────────────────────────────────────────────────────────┘
                                 │ sudo -n build/nj-run ...   (env: PATH only)   ▲ one JSON result
                                 ▼                                                │
                 ┌────────── C++20 engine: nj-run (root) ──────────┐              │
                 │ copy exe + stdin into /tmp/nj-run.XXXXXX (0700) │──────────────┘
                 │ fork → setpgid → dup2 → private mount namespace │
                 │   → empty mode-000 tmpfs over /mnt/mac          │
                 │   → setrlimit → setuid nj-runner → NO_NEW_PRIVS │
                 │   → execve with an EMPTY environment            │
                 │ wait4 + pidfd wall clock → kill process group   │
                 │ kill every nj-runner process; flock serializes  │
                 └─────────────────────────────────────────────────┘

llm/  fake.py (offline, tests) · cache.py (record/replay, keyed by sha256 of the request)
      real.py (Gemini, stdlib urllib) + quota.py (free-tier RPM/RPD/TPM ledger, Pacific days)
key   ~/.config/nexusjudge/env (0600), read in the parent per call, sent only in a request header;
      never in the repo, never in the child's environment
host  everything runs inside one OrbStack Linux machine ("nexus")
other problem.py (folder loader, fixed tests, witnesses), params.py (param schema), mutate.py (text
      mutants; not in the corpus), __main__.py (`python -m nexus debug`)

   Planned, not started: api/ (FastAPI) + Postgres + small frontend calling nexus/*
```

Python only orchestrates. Everything that executes untrusted code goes through `nj-run`.

## Contract 1: `nj-run` (the engine)

```
sudo nj-run --exe PATH [--arg A]... --stdin FILE --stdout FILE --stderr FILE
            --cpu-ms N --wall-ms N --mem-mb N --out-mb N --procs N
```

It writes exactly one JSON object to its own stdout (exit code 0, or 2 for `ENGINE_ERROR`):

```json
{"status":"OK|TLE_CPU|TLE_WALL|SIGNALED|NONZERO_EXIT|OUTPUT_LIMIT|EXEC_FAILED|ENGINE_ERROR",
 "exit_code":0, "signal":null, "cpu_ms":12, "wall_ms":15, "max_rss_kb":3480}
```

`EXEC_FAILED` and `ENGINE_ERROR` add an `"error"` string.

- `nj-run` runs as **root** (via `sudo`). `--exe` must be an absolute path. Before forking, the parent:
  - copies the executable into the workdir as `bin/<basename of the resolved path>`, reading it with
    the sudo caller's file permissions (`setfsuid(SUDO_UID)`). The copy is owned by nj-runner and is
    executable only if the caller could exec the original. A missing or unreadable executable is
    `EXEC_FAILED`;
  - opens the stdio files as root (stdout/stderr: mode 0600, chowned to `SUDO_UID`);
  - if stdin is a regular file, swaps it for a root-owned 0444 copy in the workdir.
- The child does `setpgid → dup2 → unshare(CLONE_NEWNS) → mount / MS_REC|MS_PRIVATE → tmpfs over /mnt/mac
  (mode 000, ro, nosuid, nodev, noexec) → chdir → setrlimit → setgroups/setgid/setuid` to the dedicated user
  **`nj-runner`**, sets `NO_NEW_PRIVS` and `PDEATHSIG`, and `execve`s the workdir copy (argv[0] is still
  `--exe`). The mask exists only in the child's private mount namespace, never in the VM's.
- The child runs with an **empty environment**, inside a fresh `/tmp/nj-run.XXXXXX` dir (0700, owned by
  nj-runner, deleted afterwards).
- Limits come from `setrlimit`: `RLIMIT_CPU` (soft = ceil(cpu), hard = soft+1), `RLIMIT_AS` and
  `RLIMIT_STACK` (both = mem), `RLIMIT_FSIZE` (= out), `RLIMIT_NPROC` (= procs, counts *all* nj-runner
  processes), `RLIMIT_CORE=0`. The parent enforces wall time (pidfd + poll) and kills the process group.
- **Exec failure** is reported through a `CLOEXEC` pipe: EOF means `execve` succeeded; otherwise the child
  writes `{stage, step, errno}` → `EXEC_FAILED` (execve failed) or `ENGINE_ERROR` (a setup step failed,
  named in `error`, e.g. `child setup (mount mask): ...`). A failed isolation step never reaches `execve`.
- **Cleanup:** before and after every run, a helper that has `setuid(nj-runner)` sends `kill(-1, SIGKILL)`,
  repeated until `/proc` shows no live nj-runner process. This catches grandchildren that left the process
  group. Because of this, runs are serialized by an `flock` on `/run/nj-run.lock`.
- Status precedence: `EXEC_FAILED` → `TLE_CPU` (SIGXCPU or cpu > limit) → `TLE_WALL` → `OUTPUT_LIMIT`
  (SIGXFSZ or stdout > limit) → `SIGNALED` → `NONZERO_EXIT` → `OK`.
- The engine **does not decide AC or WA**. It only reports what the process did. Verdicts live in Python.
- Compilation also goes through `nj-run`, with the **compile profile** in `judge.py`: `g++ -B/usr/bin/
  -std=c++20 -O2 -pipe`, cpu 20 s, wall 30 s, mem 2048 MB, out 64 MB, procs 16. (`-B/usr/bin/` lets
  `collect2` find `ld` without `PATH`.) Compiling untrusted code is itself a risk: huge template blowups,
  or `#include "/dev/zero"` (cc1plus hits `RLIMIT_AS` → CE). The binary is copied out of the compile dir so
  nj-runner can't modify it later. The source and output are arguments, so they must be outside /mnt/mac:
  `compile_cpp` stages them in a fresh world-writable `/tmp/nj-stage-*` dir, which is deleted right after
  the compile, and refuses a workdir under the mask. The compile workdir itself (binary, outputs) is 0700.

## Contract 2: verdicts (`nexus/judge.py`)

| Engine result | Verdict |
|---|---|
| compile not OK | CE |
| TLE_CPU / TLE_WALL | TLE |
| SIGNALED by **SIGABRT with `std::bad_alloc` in stderr** (uncaught bad_alloc) | MLE (no rerun) |
| SIGNALED or NONZERO_EXIT, and the **rerun at 4× memory** uses more than the original limit (max_rss) | MLE |
| SIGNALED or NONZERO_EXIT, otherwise | RE |
| OUTPUT_LIMIT | OLE |
| OK, and the outputs differ under the checker | WA |
| OK, and the outputs match | AC |
| EXEC_FAILED / ENGINE_ERROR (run or compile) | IE (internal error, not the submission's fault) |

The MLE row is a heuristic. With `RLIMIT_AS`, a submission that runs out of memory usually crashes (`bad_alloc`
or a segfault) rather than getting a clean "out of memory" signal. Two rules recover MLE. (1) An uncaught `std::bad_alloc` is MLE directly: SIGABRT plus libstdc++'s
terminate message on stderr. This catches even one huge allocation that fails instantly. stderr is
submission-controlled, but forging it only turns RE into MLE. (2) Any other crash is rerun with 4× the memory:
a real OOM (e.g. an unchecked `malloc` returning NULL → SIGSEGV) visibly grows past the limit (max_rss), while
a plain segfault crashes again with small RSS. The rerun merely *succeeding* is not evidence: an out-of-bounds
read can hit mapped memory by chance under a different ASLR layout (seen in M2: `inversions/bit_no_compress`,
13 of 60 reruns OK). Still missed: a non-bad_alloc OOM from a single allocation > 4× the limit; a program that
reserves more than the limit but touches less, then crashes without bad_alloc; and a program that catches
`bad_alloc` and then exits.
Getting precise MLE needs cgroups v2 `memory.max` plus `memory.events`, which is future work.

The default checker compares tokens: whitespace-insensitive, with exact token equality. For the MVP, choose
problems that have a **unique correct output**, so no custom checker is needed.

## Contract 3: a problem folder

```
problems/<slug>/
  problem.yaml      # title, time_ms, mem_mb, constraints summary
  statement.md
  ref.cpp           # trusted fast solution
  brute.cpp         # trusted slow solution (cross-checks ref on small inputs)
  gen.py            # gen(seed:int, size:str) -> str     size ∈ {tiny, small, max}; deterministic
  validator.py      # validate(text) -> None or raises with the reason
  model.py          # parse(text) -> list, render(list) -> str   (what ddmin shrinks)
                    # gen.py also declares PARAMS (schema) and gen_params(seed, **params): see the agent section
  tests/*.in        # fixed tests; tests/*.ans written by ref (python -m nexus.problem answers <dir>)
  tests/witnesses.py # big witnesses as code: WITNESSES = {stem: fn() -> text}, built into build/witnesses/
  bugs/*.cpp | *.c  # known-wrong solutions (Claude-written, or imported from a dataset; .c compiles with gcc)
  bugs/<name>.hack_input.txt  # CodeHacks only: the human hack that broke the submission on Codeforces
  bugs/human/*.cpp  # real wrong submissions written by people
  bugs.yaml         # per bug: origin, source (datasets), category, stress label, notes, witness tests
```

ref and brute may be `.c` too (Codeflaws refs are accepted C submissions). problem.yaml may carry `source`
(codeflaws | codehacks) and `url` (the Codeforces page; statements are our own summaries, never copied). A brute
exits with code 99 when an input is small in bytes but outside what it can enumerate (e.g. n = 2e9);
`write_answers` then skips the cross-check for that input, and the 1,000-input ref == brute test must never hit
it.

```yaml
# bugs.yaml
overflow:
  origin: claude         # claude | human | codeflaws | codehacks; human bugs are keyed "human/<name>" (bugs/human/)
  # source: "144-A-bug-17545888-17545977"   # dataset id, required for codeflaws / codehacks
  # subset: stress_resistant   # M2c: a CodeHacks bug kept because every stress arm misses it (selected, not sampled)
  category: overflow     # overflow, overflow-structure, off-by-one, edge-n1, edge-empty, logic, bounds,
                         # sentinel, boundary-size, tle, tle-structure, tle-antihash, ...
  stress: small          # smallest random-stress size that finds it: small | max | missed
  notes: int accumulator; needs values near 1e9
  witness: [04_big_sum]  # optional; fixed-test stems that must fail it. Required when stress is missed.
```

- **Sizes:** `tiny` = n ≤ 8 with values in ±10; `small` = n ≤ 50 with value bound chosen from {10, 1000, 1e9};
  `max` = n = 2e5 with bound from {1000, 1e9}. Tiny inputs are small *and* low-valued on purpose, so overflow
  bugs are invisible there.
- **Items** are hashable (ints or tuples). `render` derives counts (n, q) from the items, so any subsequence
  renders. If a subsequence can't be rendered (e.g. the `k` item was removed), `render` raises `ValueError`
  and the shrinker treats it as not failing.
- **Validators** are strict: canonical integers only (no `+5`, `05`, `-0`), exact token counts, all
  constraints, at most 8 MB.
- **Stress labels** are asserted by `tests/test_stress.py`. `small`: tiny+small stress finds it within 1,000
  attempts. `max`: it doesn't, but 20 max-size attempts do. `missed`: neither does, and its named witness
  tests in `tests/` must fail it, which proves the bug is real (not an equivalent program). Every listed
  witness must fail its bug, whatever the label.
- **Shrinking** is ddmin over items, then a value pass that moves each integer toward 0 (0 first, then a
  binary search on |v|) while the input still fails the gate with the same verdict.
- ref, brute and bugs run only through `nj-run`. gen, validator and model are trusted Python, run in-process.

Invariant: `ref` and `brute` agree on 1,000+ random small inputs. Checking this is part of adding a problem.

## Contract 4: a finding (stress and agent produce the same shape)

```json
{"problem":"maxsub", "submission":"bugs/overflow.cpp", "finder":"stress|llm",
 "input":"...", "minimized_input":"...", "expected":"...", "got":"...", "verdict":"WA",
 "attempts":37, "llm_calls":0, "seconds":1.8, "shrink_unstable":false}
```

A finding is **valid only if**: `validator(input)` passes, `ref(input)` is OK, and `sub(input)` differs or fails.
The same three checks apply to `minimized_input`. `shrink_unstable` is true when the shrunk input didn't
reproduce the verdict on all 5 re-checks (undefined behaviour); the verified unshrunk input is then kept as
`minimized_input`.

## The LLM agent (`nexus/agent.py`)

- **Input to the LLM:** the statement, the constraints and limits, the submission's source **with comments
  stripped** under a neutral id `sub_<sha256 prefix>`, the problem's param schema (params mode), and the
  results of its previous candidates (passed / invalid with the reason) as the conversation history.
- **It never sees** the bug's file name, label, category, origin or notes, `ref.cpp`, `brute.cpp`, or the
  fixed tests. Tested: the prompt builder reads only `statement.md`, and everything but the stripped source is
  identical for every submission to a problem.
- **Output:** JSON `{"hypothesis": "...", "inputs": ["<raw input>", ...], "params": [{...}, ...]}`, at most
  8 candidates per call (`params` only in params mode). The object may be in a ``` fence. If neither the fence
  body nor the whole reply is valid JSON, the last complete top-level object with `inputs` or `params` is used
  (since M3b: real replies put prose or stray characters around it). A reply that still isn't that JSON, or a
  candidate that fails the schema or the validator, is fed back as an error and never runs.
- **Parametric generators** are how it asks for big or structured inputs without writing code: each problem's
  `gen.py` declares `PARAMS` (`n`, value range `lo`/`hi`, `pattern` ∈ random | all_equal | zeros | sorted |
  reverse | all_negative | alternating where it applies, plus problem-specific params such as `k_mode`/`k`,
  `query`/`qlo`/`qhi`, `max_len`) and `gen_params(seed, **params)`. The schema is checked when the problem
  loads; params are checked against it before `gen_params` runs (`nexus/params.py`).
- Every valid candidate goes through `nexus/verify.py`. The first failing one becomes the finding; it is shrunk
  with the same `shrink_failure` as stress (keeping the verdict), re-verified, and then explained in **one more
  call** from the minimized input plus expected vs got.
- A plain loop with a call budget. No LangGraph, no RAG (see DECISIONS.md).
- **The LLM never produces code that we run.**
- **Providers** (`nexus/llm/`): `complete(messages, max_tokens, seed) -> Completion(text, usage)`.
  `FakeProvider` (deterministic, scripted; all tests and the offline eval), a record/replay cache
  (`runs/llm_cache/<sha256 of request>.json`; `--replay` makes a miss an error and never calls the provider),
  and real providers that load their key from `~/.config/nexusjudge/env`. **Gemini (free tier only, M3b)** is a
  stdlib `urllib` client (`nexus/llm/real.py`):
  - the key goes in the `x-goog-api-key` header only, and redirects are refused;
  - only free-tier models are allowed, and it refuses to call without `GEMINI_TIER=free` in the key file;
  - `nexus/llm/quota.py` enforces the project's RPM/RPD (and optional TPM), with a per-project ledger
    `runs/quota/<provider>__<model>.jsonl` and Pacific days;
  - a daily-quota 429, or the RPD reached, raises `QuotaExhausted`: `evaluate` exits 4 with completed runs
    journaled, and `--resume` continues after the reset;
  - per-minute 429s and 5xx are retried a bounded number of times.

  The cache key adds the provider's `params` (generation settings) when it has any, so fake keys are unchanged.
  Fake and Gemini are the only providers (the Claude stub was removed in M4 as dead code).
- **Exact replay** (`--replay --recorded <run>`): LLM calls come from the cache and every candidate still runs
  through the engine. The first failing input must equal the recorded one. The recorded minimized input
  replaces re-shrinking and is re-checked through the verify gate, and the recorded finding is explained.
  That makes every prompt identical to the recorded run even for undefined-behaviour bugs, where shrinking
  isn't repeatable. Any divergence (a different failing input, a find/miss mismatch, a recorded minimized
  input that no longer fails, a missing run) raises `ReplayMismatch`. `--replay` without `--recorded`
  re-shrinks, so it also re-tests the shrinker, and it is exact only for deterministic submissions.

## Data sources

The published evaluation also used real (human-written) wrong submissions from two research datasets. **They
are not in this repository** ([DATASETS.md](DATASETS.md)); this section records how they were used. Everything
downloaded was treated as untrusted: no dataset script or notebook was run, and every program, including
accepted solutions, ran only through `nj-run`.

| | Codeflaws | CodeHacks |
|---|---|---|
| What | 3,902 Codeforces defects: a wrong C submission plus the same author's accepted fix, with tests | Codeforces submissions that passed pretests and were broken by a human hack; code for 2,196 of 288k hacks |
| Citation | Tan, Yi, Yulis, Mechtaev, Roychoudhury. *Codeflaws: A Programming Competition Benchmark for Evaluating Automated Program Repair Tools.* ICSE-C 2017 | Hort, Moonen. *Codehacks: A Dataset of Adversarial Tests for Competitive Programming Problems Obtained from Codeforces.* ICST 2025 (arXiv 2503.23466); data doi:10.6084/m9.figshare.24773754 |
| License | MIT (in the GitHub repo; the tarball has no license file) | CC BY 4.0 (attribution) |
| ref | the accepted fix, after checks (below) | written by us (the dataset has no accepted solutions) |
| Problems used | 144-A, 439-A, 496-A, 149-A, 257-A (slugs `cf…`) | 736-B, 655-B, 771-A, 293-A, 40-B, 806-A (slugs `ch…`) |

Selection rules (DECISIONS.md, 2026-10-31): Div2 A–C, rating ≤ 1600, unique correct output (token checker),
simple input, WA verdict, C/C++. For Codeflaws, every accepted fix must pass every dataset input our validator
accepts (unique-output evidence), and the chosen ref must agree with our brute on 1,000 random small inputs.
Per problem, 3 behaviourally distinct bugs: different failing-test sets on the dataset's tests (plus, for
CodeHacks, all hack inputs of the problem), chosen for least overlap, and never two from one author's family
of near-identical resubmissions. Statements are our own summaries plus the URL; user handles aren't stored.

## Trust boundaries

| Thing | Trust | Handling |
|---|---|---|
| ref.cpp, brute.cpp, gen.py, validator.py, model.py | trusted (the project's own) | normal |
| submissions, bugs/*.cpp | untrusted | only via `nj-run`, under limits, with /mnt/mac masked |
| the repo (all of the above, tests, `.git`) | trusted, must not be changed by a run | Mac-share layout: hidden from the child by an empty tmpfs over /mnt/mac in a private mount namespace. Linux-native layout: the repo root is 0700 (README, Setup) |
| LLM output | untrusted data | parsed as JSON, validated, never executed |
| API keys | secret | live in the parent process env only; the child env is empty; the key file is in the user's home directory (0750), never in the repo |

**What the child can and can't reach (since M3a-iso, `tests/test_isolation.py`):**
- **Two supported layouts.** Both run inside the OrbStack machine, and nj-run masks /mnt/mac in both. If
  /mnt/mac doesn't exist (a non-OrbStack host), the mask step fails and nj-run reports ENGINE_ERROR without
  executing anything: it fails closed, and such hosts are unsupported. Where the repo lives decides what
  protects it:
  - **Mac share** (`/mnt/mac/...`): the mask, below.
  - **Linux-native clone:** its 0700 root, owned by the judge's user, so nj-runner can't traverse it.
    `tests/test_isolation.py::test_native_layout_repo_is_private_to_the_owner` checks this.
- **The repo (Mac-share layout): no access.** The VM shares one Mac folder, the project, under /mnt/mac
  (virtiofs, where nj-runner appears to own every file). The child sees an empty mode-000 tmpfs at
  /mnt/mac, so opening, listing or writing anything there gets EACCES. Two links ignore path masks:
  `/proc/self/fd/0` and `/proc/self/exe`. They are closed by giving the child copies of stdin and the
  executable. Its cwd is moved to the workdir, and every other inherited fd is closed on exec.
- **The mask can't be undone.** An unprivileged user namespace can't unmount it or bind under it, because
  inherited mounts are locked.
- **Other runs' files in /tmp: no access.** All of these are 0700, owned by the judge's user:
  - compile workdirs `/tmp/nj-judge-*` (the binary, `compile.*`, `run.*`);
  - problem scratch dirs `/tmp/nj-problem-*` (inputs, and `check.ans`, the expected answer, which exists
    while the submission runs).

  nj-run's output files are 0600. nj-runner never needs these dirs: nj-run reads the binary with the
  caller's permissions and opens stdio as root. The only nj-runner-writable judge dir, `/tmp/nj-stage-*`,
  exists only during a compile. Runs are serialized and every nj-runner process is killed after each, so no
  submission is alive then.
- **Still visible:** the rest of the VM's filesystem, as its permissions allow, including any world-readable
  files other software puts in /tmp. The user's home directory (0750) and the key file are not readable.

**Honest limit:** rlimits, one mount namespace and an isolated OrbStack machine are adequate for running *this
corpus* on *your own machine*. They are **not** a sandbox for strangers' code. Missing pieces:
- pid, net, user and IPC namespaces (the child can see VM processes and use the network);
- seccomp;
- cgroups;
- a minimal read-only root with a private /tmp (/tmp is shared; our files in it are private by mode only).

Public execution stays disabled until these exist and have been reviewed. Reference design to study: `isolate`
(used by IOI and CMS).

## Evaluation (the result that matters)

- **Corpus of the published run:** 76 bugs in 17 problems, each labelled by category and stress label:
  - 39 Claude-written bugs in 6 classic problems (the part in this repository);
  - 15 Codeflaws WA submissions (5 problems);
  - 22 CodeHacks hacked submissions (6 problems), of which 9 form the selected stress_resistant subset.

  Mechanical mutants (`nexus/mutate.py`) were planned but are not in the corpus: their equivalence filter was
  never built (DECISIONS.md, corpus provenance).
- **Arms (5):**
  - random-tiny: tiny inputs;
  - random-mixed: tiny and small alternately (M2's "mixed" arm);
  - random-max: max-size inputs, 20 per run (M2's max arm; added in M3a-fix);
  - llm-direct: raw inputs only;
  - llm-params: raw inputs + generator params.

  Before random-max, no stress arm ran a max-size input, so stress found 0 `max`-labelled bugs.
- **Caps per bug per run (not equal budgets):** execution cap 1,000 in every arm (random-max: 20 max-size
  inputs), and search-call cap 15 for the LLM arms. At 8 candidates per reply, an LLM arm can run at most 120 executions, so it never reaches the
  execution cap. Uncounted everywhere: shrink tests, the 5 stability re-checks, re-verification, and the
  explanation call (one extra call, reported separately). summary.md reports executions actually used per
  arm (median, p90, max).
  Repeats: 5 seeds for stress, 3 runs for LLM arms by default (the run index is the provider seed and part of
  the cache key). The M3b real-model run used 1 LLM run per bug (free-tier quota).
- **Outputs** (`python -m nexus.evaluate`): `runs/<timestamp>/results.csv`, `summary.md` (detection rate by
  category × arm, by stress label, by origin; **the `stress_resistant` subset × arm (the headline comparison,
  reported separately because it is selected by stress missing it)**; human hack vs minimized input size for
  CodeHacks bugs; per-bug table; median executions to first finding; LLM calls and tokens per finding;
  LLM-only finds), `findings.jsonl`, `transcripts/`, and `commit`.
  - **One out dir holds one commit:** `--resume` on another HEAD is refused.
  - `--origin human|claude` selects slices, and `--remaining` counts the runs left without running.
- **Analysis** (`python -m nexus.analyze RUN [--stress-from RUN2] [--fake RUN] [--ledger FILE]`, since M3b):
  - reads only `results.csv`, `findings.jsonl` and the quota ledger, using the standard library alone; it
    imports nothing from `nexus`, so it can never reach the engine or a provider;
  - Wilson 95% intervals on every rate, per-bug paired tables with an exact McNemar test, and the real model
    against FakeProvider;
  - `--stress-from` (M4) takes the stress rows from another run, so an LLM-only replay rebuilds every table.
- **Shipped results:** `results/m3b-rows/results.csv` has every row of the published run, so all its tables can be
  rebuilt. `results/m3b-public-replay.tar.xz` has the LLM-arm journal, findings and Gemini cache entries of the 39
  shipped bugs, so those runs replay offline (README, "Reproduce"). The recordings of the 37 dataset bugs contain
  contestants' source and stay private.
- **False positives:** every finding is re-verified from scratch (fresh compile, fresh ref outputs) before the
  summary is written; the run fails on any. A false positive is a reported input the submission doesn't fail;
  a still-failing finding whose verdict changed (undefined behaviour) is `reverified=flip`, reported, not
  counted.
- **Metrics:** detection rate per bug category, executions-to-first-finding, minimized input size, LLM cost
  per finding, and false positives (must be 0 by construction; asserted).
- **Threats to validity:**
  - **Contamination.** The 6 classic problems are textbook. Codeflaws and CodeHacks are public datasets of
    Codeforces submissions, and the hack inputs (often the exact failing input) are published with them. An
    LLM may have seen the problems, the buggy submissions, and the hacks that break them.
  - **Same-family bias.** The 39 non-dataset bugs were written by Claude, not by the developer, so they reflect
    what Claude imagines a bug to be. A Claude-based finder may recognise them more easily. Report per origin;
    the Codeflaws/CodeHacks rows are the less biased ones.
  - **Selection.** The stress_resistant subset is selected *because* stress (seed 0) missed it. Report it
    separately and out of sample (stress seed 0 excluded), never as a rate over human bugs.
  - **Unequal search effort.** Caps, not equal budgets (above). An LLM arm runs at most 120 inputs, while
    random-tiny/mixed run up to 1,000 small inputs and random-max runs 20 max-size inputs.
  - **Small corpus.** 76 bugs, 17 problems, 5 or 3 repeats. Differences of a few bugs are not significant.
