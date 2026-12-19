# NexusJudge

NexusJudge is a C++20 code judge plus a **verified counterexample finder** for wrong solutions. Given a
competitive-programming problem and a submission that is wrong, it searches for a small input that proves it:
an input that passes the problem's validator, on which a trusted reference solution and the submission
disagree (wrong answer, crash or time-out), shrunk with ddmin and checked again. Two finders are compared on the
same known-wrong submissions: **random stress testing** (the baseline) and an **LLM agent** that reads the
source and proposes inputs as JSON data, never as code. They run under fixed caps, not equal budgets (below).
Nothing the LLM claims is trusted: every candidate goes through the same verification gate as stress. On the
measured run (`gemini-3.5-flash-lite`, free tier, November 2026), all 744 findings re-verified, with
**0 false positives**.

```
$ python -m nexus debug problems/maxsub problems/maxsub/bugs/overflow.cpp
{ "finder": "stress", "minimized_input": "3\n678861008 483115196 985507444\n",
  "expected": "2147483648\n", "got": "1161976204\n", "verdict": "WA", "attempts": 2, ... }
```

The 2-minute walkthrough is in [demo.md](demo.md).

> **Security: don't run strangers' code with this.** The sandbox is adequate for this corpus inside a dedicated VM on
> your own machine, and nothing more. It is **not** safe for public or internet-facing use
> ([Limitations](#limitations-and-threats-to-validity)).

## What this repository contains, and what it doesn't

The published evaluation covered 76 wrong submissions. 39 are ours (written with Claude) and are here. The other 37
are real Codeforces submissions from two research datasets. Their programs, tests and hack inputs are **not
redistributed**; only their measured results are.

| level | you need | what you can do |
|---|---|---|
| **1. This clone** | an OrbStack Linux machine (the tables need only Python) | build, test and demo; replay the recorded LLM runs on the 39 shipped bugs; re-run stress on them; rebuild every results table from the recorded rows of all 76 |
| **2. Plus the datasets** | your own download ([docs/DATASETS.md](docs/DATASETS.md)) | fresh stress runs, or new LLM runs with your own key, on dataset submissions you add by hand. There is no importer yet |
| **3. The original archive** | the private development repository | the exact replay of all 152 recorded LLM runs. **Not possible from this clone**, because the recorded prompts contain contestants' source |

So the results for the 37 human bugs can be *recomputed* here from recorded rows, but not *re-executed*.

## Architecture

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
```

- **Trust boundaries:** submissions and everything an LLM produces are untrusted. Submissions run only through
  `nj-run`. LLM output is parsed as JSON, checked against a schema and the validator, and never executed; big
  inputs come from the problem's own trusted parametric generator (`gen_params`), with the LLM only picking
  the parameters.
- **The LLM never sees** the bug's name, label, notes, the reference or the tests: only the statement, the
  comment-stripped source under a neutral id, and the results of its own earlier candidates.
- Contracts, verdict rules and the evaluation design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Why things
  are the way they are: [docs/DECISIONS.md](docs/DECISIONS.md).

## Setup

Tested on an Apple Silicon Mac with OrbStack, inside an Ubuntu 26.04 (aarch64) machine with g++ 15.2,
CMake 4.2.3 and Python 3.14.4 (sudo-rs 0.2.13). **Supported host: an OrbStack Linux machine.** `nj-run` mounts
its mask on `/mnt/mac`, OrbStack's Mac share, in every run, and fails closed (`ENGINE_ERROR`, nothing is
executed) on a Linux host that has no `/mnt/mac`. The test suite also expects that mount. Other Linux hosts
are therefore not supported as is. macOS itself can't run the engine (`unshare`, `pidfd`, Linux rlimits).

**Two repository layouts are supported, both inside the OrbStack machine:**

| layout | where | what keeps submissions out of the repo |
|---|---|---|
| A. Mac share | the repo is on the Mac and seen at `/mnt/mac/...` (how it was developed) | nj-run's mount mask over `/mnt/mac`. No `chmod` needed (virtiofs shows the files as readable to nj-runner, so only the mask protects them) |
| B. Linux-native | a `git clone` inside the VM, e.g. `~/NexusJudge` | the repo root is **0700** (`chmod 700 .`, step 3), so nj-runner can't traverse it |

The isolation tests check whichever protection applies. One layout-specific test is skipped in each layout,
with its reason printed under `-rs` (Tests, below).

**1. The Linux machine** (on the Mac):

```bash
brew install orbstack                  # or download it from orbstack.dev; open the app once
orb create ubuntu nexus
orb -m nexus                           # a shell inside the machine; everything below runs here
```

**2. Toolchain, the sandbox user and sudo** (inside `nexus`):

```bash
sudo apt update
sudo apt install -y --no-upgrade build-essential cmake g++ python3 python3-venv git xz-utils
id -u nj-runner >/dev/null 2>&1 || \
  sudo useradd --system --no-create-home --shell /usr/sbin/nologin nj-runner   # submissions run as this user
id nj-runner                                   # any uid but 0 works
sudo -n true && echo "passwordless sudo: ok"   # required, see below
```

- `--no-upgrade` keeps `apt install` from upgrading listed packages that are already installed (without it,
  the command can upgrade e.g. git). Drop it if you want those upgrades.
- The `useradd` line is idempotent: it only runs when `nj-runner` doesn't exist.
- **sudo prerequisite.** The judge runs every compile and run as `sudo -n build/nj-run ...` (only `PATH`
  reaches sudo). The test suite also uses `sudo -n -u nj-runner <tool>` (controls) and `sudo -n cat
  /proc/<pid>/mountinfo`. So the account needs **passwordless sudo**. OrbStack's default user has
  `(ALL) NOPASSWD: ALL`; the README doesn't create or change it.
- **Security implication:** with that rule, any process running as your user (the orchestrator, your
  shell, anything you start) can become root without a prompt. That is acceptable only
  because the machine is a dedicated, isolated VM. Don't set this project up on a host where your user's
  sudo matters. A rule limited to `nj-run` would be enough for the judge, but not for the test suite.

**Host prerequisite for long runs and `tests/test_system.py`: log rotation.** Every run goes through sudo,
and sudo-rs always logs to `auth.log` (it reached 300 MB). The project expects `auth.log` to be capped by
size, with logrotate running hourly (DECISIONS.md, 2026-10-31). These are **system-wide changes, made by you**,
not by any script here:

```bash
sudo cp /etc/logrotate.d/rsyslog /root/rsyslog.logrotate.orig            # keep the original
sudoedit /etc/logrotate.d/rsyslog       # in the block that lists /var/log/auth.log, add the line: maxsize 50M
sudo mkdir -p /etc/systemd/system/logrotate.timer.d
printf '[Timer]\nOnCalendar=\nOnCalendar=hourly\nAccuracySec=1min\n' \
  | sudo tee /etc/systemd/system/logrotate.timer.d/hourly.conf
sudo systemctl daemon-reload && sudo systemctl restart logrotate.timer
```

The `maxsize` line caps every log in that block (syslog, kern.log, ...), and `/etc/logrotate.d/rsyslog` is a
package conffile, so an rsyslog upgrade may ask about it. Until this is set, `tests/test_system.py` fails
(2 tests). That is intended: it checks the host, not the code.

**3. The repo, the engine and the venv:**

```bash
git clone https://github.com/TakshChauhan/NexusJudge-public.git NexusJudge && cd NexusJudge
chmod 700 .     # layout B: keep the repo unreadable to nj-runner (layout A: not needed)
cmake -S engine -B build && cmake --build build -j && ctest --test-dir build --output-on-failure
python3 -m venv .venv && .venv/bin/pip install -r requirements.lock
. .venv/bin/activate
```

- **Dependencies:** `requirements.lock` pins the exact versions the results and tests were produced with
  (PyYAML and pytest, plus pytest's own dependencies). It pins versions only, without hashes, and `pip`
  fetches them from PyPI. The engine needs only the C++ toolchain. `analyze.py` and `check_readme_tables.py`
  use only the standard library.

**4. Gemini key: only for new LLM runs.** Replaying the results below needs no key, and neither does the test
suite. To record new runs, put the key in a file outside the repo, readable only by you:

```bash
mkdir -p ~/.config/nexusjudge && chmod 700 ~/.config/nexusjudge
printf 'GEMINI_API_KEY=%s\nGEMINI_TIER=free\n' '<your key>' > ~/.config/nexusjudge/env
chmod 600 ~/.config/nexusjudge/env
```

The client refuses a key file that is inside the project, or not mode 0600, and refuses to send without
`GEMINI_TIER=free` (only free-tier models are allowed). Pass your project's limits from AI Studio, e.g.
`--provider gemini --model gemini-3.5-flash-lite --rpm 15 --rpd 500 --tpm 250000`.

**Tests** (about 10 minutes): `ctest` (above) and `python -m pytest -rs`.

- **Offline and credential-free.** Every test uses synthetic sentinel keys and a fake HTTP layer. The suite
  blocks network access in its own process (`tests/conftest.py`, the same guard as `nexus.offline` below).
  To run it with no credentials reachable at all, use an empty HOME and environment:

  ```bash
  env -i PATH=/usr/bin:/bin HOME="$(mktemp -d)" LANG=C.UTF-8 .venv/bin/python -m pytest -rs
  ```

- **Expected skips** (each prints its reason under `-rs`):
  - one layout-specific isolation test: `test_native_layout_*` in layout A, `test_mac_share_*` in layout B;
  - `test_real_key_file_is_private`, only when there is no `~/.config/nexusjudge/env`. When the file exists,
    this test checks its mode, owner and location, and that nj-runner can't reach it. It uses only metadata
    and `test`/`ls` permission probes: nothing opens or reads the key.
- `tests/test_system.py` needs the log-rotation prerequisite above.

## Results (M3b: real LLM, free tier)

- **Model:** `gemini-3.5-flash-lite` through the Gemini API, **free tier** (no billing account, $0), with
  `thinkingLevel: MEDIUM`. Recorded **2026-11-07 to 2026-11-09** at one commit of the private repository.
  765 requests in all: 1 smoke test, 286 pilot, 478 full run (counts from the private request log). The full
  run's 737 LLM calls were 472 answered requests and 265 cache hits; its other 6 requests failed and were sent
  again later.
- **Corpus:** 76 bugs in 17 problems. 37 are human (22 CodeHacks, 15 Codeflaws: real Codeforces submissions)
  and 39 Claude-written in 6 classic problems. Only those 39 are in this repository.
- **Arms:** random-tiny, random-mixed (tiny + small), random-max (max-size inputs) for stress; llm-direct (raw
  inputs) and llm-params (raw inputs + generator parameters) for the LLM.
- **Caps, not equal budgets:** a stress run gets up to 1,000 executions (random-max: 20) and is blind to the
  source; an LLM run gets 15 search calls of at most 8 candidates (so at most 120 executions) and reads the
  source. Stress ran 5 seeds per bug, the LLM **one run per bug**.
- **Scoring:** stress seed 0 set the bug labels and selected the subset below, so stress is scored **out of
  sample, on seeds 1–4 only**. Every rate has a Wilson 95% interval; bugs cluster within problems, so the
  intervals are optimistic.

Every table between the markers below is copied verbatim from `python -m nexus.analyze` output over the recorded rows
(`results/m3b-rows/results.csv`), and the test suite checks that they still match
([Reproduce](#reproduce-the-results-without-an-api-key)).

<!-- generated:begin -->

### The stress_resistant subset (selected, not sampled)

9 CodeHacks bugs that random stress (seed 0) missed, which is **why** they are in this subset. It shows what
each finder does on bugs chosen to be hard for stress; it is not a rate over human bugs.

| problem | bug | category | hack bytes | random-tiny | random-mixed | random-max | llm-direct | llm-params |
|---|---|---|---|---|---|---|---|---|
| ch40b_repaintings | ch179518 | boundary-size | 15 | 0/4 | 0/4 | 0/4 | 1/1 | 1/1 |
| ch736b_taxes | ch22535995 | missing-case | 9 | 0/4 | 0/4 | 0/4 | 0/1 | 0/1 |
| ch736b_taxes | ch22538698 | bounded-search | 7 | 0/4 | 0/4 | 0/4 | 0/1 | 0/1 |
| ch736b_taxes | ch22539635 | boundary-value | 11 | 0/4 | 0/4 | 2/4 | 1/1 | 1/1 |
| ch736b_taxes | ch22545031 | heuristic-search | 6 | 0/4 | 0/4 | 0/4 | 0/1 | 0/1 |
| ch771a_friendship | ch25612381 | logic | 20 | 2/4 | 2/4 | 0/4 | 1/1 | 1/1 |
| ch806a_success_rate | ch26928612 | sentinel | 27 | 0/4 | 0/4 | 0/4 | 0/1 | 0/1 |
| ch806a_success_rate | ch26930013 | boundary-value | 36 | 0/4 | 0/4 | 1/4 | 1/1 | 1/1 |
| ch806a_success_rate | ch26935629 | boundary-value | 27 | 0/4 | 0/4 | 0/4 | 1/1 | 1/1 |
| **all 9, per run** | | | | 6% (2/36) [2–18] | 6% (2/36) [2–18] | 8% (3/36) [3–22] | 56% (5/9) [27–81] | 56% (5/9) [27–81] |

### Bugs found, per arm (each bug counted once)

A stress arm finds a bug if any of its seeds 1–4 does (4 tries), an LLM arm if its one run does.

| finder | human (37) | Claude-written (39) | all bugs |
|---|---|---|---|
| random-tiny | 65% (24/37) [49–78] | 46% (18/39) [32–61] | 55% (42/76) [44–66] |
| random-mixed (best stress arm) | 73% (27/37) [57–85] | 51% (20/39) [36–66] | 62% (47/76) [51–72] |
| random-max | 43% (16/37) [29–59] | 62% (24/39) [46–75] | 53% (40/76) [42–63] |
| llm-direct | 86% (32/37) [72–94] | 59% (23/39) [43–73] | 72% (55/76) [61–81] |
| llm-params | 89% (33/37) [75–96] | 95% (37/39) [83–99] | 92% (70/76) [84–96] |
| stress union (any stress arm) | 84% (31/37) [69–92] | 67% (26/39) [51–79] | 75% (57/76) [64–83] |

### Detection rate per run: origin × arm

| | random-tiny | random-mixed | random-max | llm-direct | llm-params |
|---|---|---|---|---|---|
| claude | 46% (72/156) [39–54] | 51% (80/156) [44–59] | 62% (96/156) [54–69] | 59% (23/39) [43–73] | 95% (37/39) [83–99] |
| codeflaws | 80% (48/60) [68–88] | 97% (58/60) [89–99] | 43% (26/60) [32–56] | 100% (15/15) [80–100] | 100% (15/15) [80–100] |
| codehacks | 52% (46/88) [42–62] | 52% (46/88) [42–62] | 30% (26/88) [21–40] | 77% (17/22) [57–90] | 82% (18/22) [61–93] |

### Detection rate per run: category × arm

Categories have 1–18 bugs each (most have 6 or fewer): descriptive only.

| | random-tiny | random-mixed | random-max | llm-direct | llm-params |
|---|---|---|---|---|---|
| boundary | 67% (8/12) [39–86] | 83% (10/12) [55–95] | 42% (5/12) [19–68] | 100% (3/3) [44–100] | 100% (3/3) [44–100] |
| boundary-size | 0% (0/16) [0–19] | 0% (0/16) [0–19] | 0% (0/16) [0–19] | 25% (1/4) [5–70] | 100% (4/4) [51–100] |
| boundary-value | 0% (0/12) [0–24] | 0% (0/12) [0–24] | 25% (3/12) [9–53] | 100% (3/3) [44–100] | 100% (3/3) [44–100] |
| bounded-search | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/1) [0–79] | 0% (0/1) [0–79] |
| bounds | 0% (0/4) [0–49] | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| edge-empty | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 0% (0/4) [0–49] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| edge-n | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 0% (0/4) [0–49] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| edge-n1 | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| edge-thin | 100% (8/8) [68–100] | 100% (8/8) [68–100] | 0% (0/8) [0–32] | 100% (2/2) [34–100] | 100% (2/2) [34–100] |
| edge-zero | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 50% (2/4) [15–85] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| heuristic-search | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/1) [0–79] | 0% (0/1) [0–79] |
| init | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 100% (4/4) [51–100] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| logic | 97% (70/72) [90–99] | 97% (70/72) [90–99] | 65% (47/72) [54–75] | 94% (17/18) [74–99] | 100% (18/18) [82–100] |
| missing-case | 0% (0/8) [0–32] | 0% (0/8) [0–32] | 50% (4/8) [22–78] | 50% (1/2) [9–91] | 50% (1/2) [9–91] |
| missing-output | 0% (0/4) [0–49] | 100% (4/4) [51–100] | 0% (0/4) [0–49] | 100% (1/1) [21–100] | 100% (1/1) [21–100] |
| off-by-one | 100% (48/48) [93–100] | 100% (48/48) [93–100] | 65% (31/48) [50–77] | 100% (12/12) [76–100] | 100% (12/12) [76–100] |
| overflow | 20% (4/20) [8–42] | 40% (8/20) [22–61] | 80% (16/20) [58–92] | 60% (3/5) [23–88] | 100% (5/5) [57–100] |
| overflow-structure | 0% (0/8) [0–32] | 0% (0/8) [0–32] | 0% (0/8) [0–32] | 0% (0/2) [0–66] | 50% (1/2) [9–91] |
| sentinel | 17% (4/24) [7–36] | 33% (8/24) [18–53] | 17% (4/24) [7–36] | 83% (5/6) [44–97] | 83% (5/6) [44–97] |
| tle | 17% (4/24) [7–36] | 17% (4/24) [7–36] | 100% (24/24) [86–100] | 17% (1/6) [3–56] | 100% (6/6) [61–100] |
| tle-antihash | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/4) [0–49] | 0% (0/1) [0–79] | 0% (0/1) [0–79] |
| tle-structure | 0% (0/12) [0–24] | 0% (0/12) [0–24] | 0% (0/12) [0–24] | 0% (0/3) [0–56] | 100% (3/3) [44–100] |

### Cost per finding (LLM arms)

| arm | runs | found | search calls | explain calls | search calls per finding | input tokens per finding | output+thinking tokens per finding | bad replies | invalid candidates |
|---|---|---|---|---|---|---|---|---|---|
| llm-direct | 76 | 55 | 409 | 55 | 7.4 | 37,778 | 10,434 | 104 of 409 (25.4%) | 73 |
| llm-params | 76 | 70 | 203 | 70 | 2.9 | 7,372 | 2,706 | 27 of 203 (13.3%) | 6 |

Executions to the first finding (found runs; stress: seeds 1–4):

| arm | found runs | median | max |
|---|---|---|---|
| random-tiny | 166 | 4.5 | 601 |
| random-mixed | 184 | 4.5 | 864 |
| random-max | 148 | 1 | 20 |
| llm-direct | 55 | 1 | 25 |
| llm-params | 70 | 1 | 18 |

<!-- generated:end -->

### What this shows, and what it doesn't

- **Zero false positives.** All 744 findings of the run (stress and LLM) were re-verified from scratch (fresh
  compile, fresh reference output): 0 false positives. `evaluate` asserts this at the end of every run, and the
  replay below re-verifies the 60 LLM findings on the shipped bugs again. One finding
  (`inversions/bit_no_compress`) still failed but with a different verdict, because it reads out of bounds. A later
  pass in the private archive saw no verdict flips ([docs/RESULTS.md](docs/RESULTS.md#re-verification)).
- **All bugs:** llm-params found 92% [84–96] against 75% [64–83] for the union of the three stress arms. Paired
  per bug, 13 were found only by llm-params and 0 only by stress (exact McNemar p = 0.00024).
- **But that gap comes from the Claude-written bugs** (11 of the 13), many of which were built as stress-hard
  boundary and size cases.
- **On the 37 human bugs, a difference is not established:** llm-params 89% and llm-direct 86% against the
  stress union's 84%, with overlapping intervals (paired 2 vs 0, p = 0.5; 2 vs 1, p = 1.0).
- **llm-direct vs the stress union** (72% vs 75%): no difference established.
- **13 bugs were found only by the LLM,** 2 of them human (CodeHacks 40-B and 806-A, from the subset above).
  [docs/RESULTS.md](docs/RESULTS.md) lists them, with the paired tables.
- **Cost:** $0 on the free tier. llm-params needed 2.9 search calls per finding, llm-direct 7.4; 25% of
  llm-direct's and 13% of llm-params' calls returned unusable output (bad JSON, empty replies).

The earlier FakeProvider runs (M3a) are a pipeline test only, a deterministic heuristic responder rather than a
model; their numbers are not results and are not shown here.

## Reproduce the results without an API key

This is level 1 ([levels](#what-this-repository-contains-and-what-it-doesnt)): two independent checks, no key and no
network.

**A. Rebuild the published tables from the recorded rows.** `results/m3b-rows/results.csv` has all 1,292 rows of the
run (76 bugs: 1,140 stress, 152 LLM). This recomputes the statistics; it executes no submission.

```bash
python -m nexus.analyze results/m3b-rows --out runs/all-rows.md
python scripts/check_readme_tables.py README.md runs/all-rows.md      # expect "6/6 README tables match"
```

**B. Replay the recorded LLM runs on the 39 shipped bugs.** `results/m3b-public-replay.tar.xz` (5.6 MB, 86 MB
unpacked) holds their 78 LLM runs, 60 findings and 417 recorded Gemini replies. Every model reply comes from that
cache. Each candidate input still goes through the validator, the reference and the compiled submission in the
engine, and each finding is re-verified. A cache miss is an error, so nothing is ever sent.

```bash
mkdir -p runs && tar -xJf results/m3b-public-replay.tar.xz -C runs
(cd runs/m3b-public && sha256sum -c --quiet SHA256SUMS && echo "bundle: OK")

python -m nexus.offline nexus.evaluate --provider gemini --model gemini-3.5-flash-lite \
  --arms llm-direct,llm-params --llm-repeats 1 \
  --replay --recorded runs/m3b-public/run --cache-dir runs/m3b-public/llm_cache --out runs/m3b-replay

# the replay must equal the recording: expect "identical rows: 78/78 ... differing findings: 0"
python -m nexus.evaluate --compare runs/m3b-public/run runs/m3b-replay --arms llm-direct,llm-params
```

To see the 39-bug tables with the replayed LLM rows (they equal the "Claude-written" column above):
`python -m nexus.analyze runs/m3b-replay --stress-from runs/m3b-public/run`.

- **`evaluate` refuses to run on a tree with uncommitted code changes** (anything modified or untracked under
  `nexus/`, `problems/`, `engine/`, `tests/`, `pyproject.toml`), so that every result belongs to one commit.
  A clean clone passes this check. To replay on a modified tree, add `--allow-dirty`: the out dir's
  `summary.md` then records the dirty files.
- **`python -m nexus.offline MODULE ...`** runs the module with network access blocked in that Python process
  (`nexus/offline.py`): every non-Unix socket `connect`/`connect_ex` (TCP, and UDP connect), `sendto`/`sendmsg`
  (UDP datagrams), name resolution and `create_connection` raises. The run exits 3 if anything tried, even if
  the module caught the error, called `sys.exit(0)` or crashed afterwards. **Not covered:**
  - child processes and native binaries: g++, sudo, nj-run and the submissions it runs, git, tar;
  - networking inside C extensions, ctypes or raw syscalls, and the low-level `_socket` module;
  - sockets opened before the guard;
  - `os._exit()`, which skips the final check.

  None of these make network calls here, but the guard doesn't prove that.

**What this shows, and what it doesn't:**
- **A shows** that the README's numbers follow from the recorded rows. It doesn't re-check the rows themselves.
- **B shows** that the recorded LLM runs on the shipped bugs are consistent and reproducible on this code: run rows and
  findings must equal the recording, except wall-clock `seconds` and the `reverified` column.
- **Neither re-executes the 37 human bugs.** In the private archive, all 152 LLM runs and 125 LLM findings replayed
  identically. You can't check that claim from this clone.
- **Neither shows** that Gemini would answer the same way today: replies are replayed, not re-asked. Gemini takes a
  seed but doesn't promise deterministic output, so re-calling the API doesn't reproduce a run.
- **Undefined behaviour:** findings whose verdict depends on UB (e.g. `inversions/bit_no_compress`) are
  replayed from their recorded minimized input (Limitations).

**The stress arms** can be re-run from scratch on the shipped bugs, since they are seeded: `python -m nexus.evaluate
--arms random-tiny,random-mixed,random-max --out runs/stress`. Compare with the rows of `results/m3b-rows/results.csv`
whose origin is `claude`. An earlier partial re-run in the private repository was row-identical (228 of 228 rows); among
the findings, only the partial output of one timed-out run differed. It hasn't been repeated for this repository.

## Limitations and threats to validity

- **Contamination.** The 6 classic problems are textbook, and Codeflaws and CodeHacks are public Codeforces
  submissions with public hacks. The model has probably seen them. We can't separate reasoning from recall.
  The two human bugs only the LLM found don't copy the published hack, but they share its shape.
- **The non-dataset bugs reflect an imagination: Claude's.** The 39 Claude-written bugs were designed as
  labelled examples, many of them as stress-hard boundary, sentinel and size bugs: exactly what a reader of the
  source spots and random inputs don't. They favour an LLM finder and drive the all-bugs gap. The human
  (Codeflaws/CodeHacks) rows are the less biased measure.
- **Small corpus.** 76 bugs in 17 problems, 37 of them human. Bugs cluster within problems, so the McNemar
  p-values are optimistic, and per-category rates (1–18 bugs) are descriptive only. The corpus supports
  existence claims and large one-sided differences, not differences of a few bugs: "LLM 89% vs stress 84%" on
  the human bugs is not a meaningful difference.
- **The stress_resistant subset is selected, not sampled.** Its 9 bugs are in it because stress seed 0 missed
  them. It's reported only as its own table, with stress scored on other seeds, never as a rate over human bugs.
- **Undefined behaviour can flip verdicts.** `inversions/bit_no_compress` reads out of bounds in a Fenwick
  tree: one of its findings was recorded as RE and flipped verdict on the end-of-run check, and one shrink was
  unstable (the unshrunk input was kept). The verify gate keeps such findings honest (still failing), but their
  verdict and shrink aren't repeatable, which is why the replay reuses the recorded minimized input.
- **One model, one run per bug, one date.** A free small model on 2026-11-07 to 09 says nothing about stronger
  models, and Google can change the model behind the name. With one run per bug, each LLM find or miss is
  partly luck.
- **Unequal effort and information.** The caps are fixed, not equal: up to 1,000 blind executions per stress
  run, against at most 120 source-aware executions per LLM run.
- **The sandbox is NOT safe for public use.** `nj-run` uses rlimits, one private mount namespace and a
  dedicated user inside an isolated VM. That is adequate for running this corpus on your own
  machine, and nothing more. It has no pid, net, user or IPC namespaces, no seccomp and no cgroups: a
  submission can see the VM's processes, use the network, and read world-readable files outside `/mnt/mac`
  (in layout B, the 0700 repo root keeps it out of the repo). Do not expose it to code from strangers or to
  the internet.
- **Partial public reproducibility.** The human-bug results can't be re-executed from this repository
  ([levels](#what-this-repository-contains-and-what-it-doesnt)).
- **MLE is a heuristic** (`RLIMIT_AS` plus a 4× rerun), not cgroup accounting.

## Repository layout

| path | what |
|---|---|
| `engine/` | `nj-run`, the C++20 sandboxed runner (contract 1 in ARCHITECTURE.md) |
| `nexus/` | judge, stress, shrink, verify gate, LLM agent and providers, evaluate, analyze, `debug` CLI |
| `problems/` | our 6 problems, 39 bugs: statement summary, ref, brute, generator, validator, input model, labelled bugs |
| `tests/` | pytest suite: engine statuses, isolation, verdicts, the gate, agent, providers, key hygiene |
| `docs/` | architecture, decision log, results, the optional datasets |
| `results/m3b-rows/` | every recorded row of the published run (76 bugs, no source code) |
| `results/m3b-public-replay.tar.xz` | recorded LLM runs and Gemini replies for the 39 shipped bugs |
| `scripts/` | the README table check, the public-tree check |
| `requirements.lock` | exact Python package versions for the venv |

## Licence, data sources and attribution

Original code, documentation, problems and bugs: [MIT](LICENSE). That licence doesn't cover the datasets below, Codeforces
material, or the recorded Gemini replies ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

The human bugs in the published results come from two research datasets, which aren't redistributed here. How to get
them, and which submissions were used: [docs/DATASETS.md](docs/DATASETS.md).

- **Codeflaws** (MIT): Tan, Yi, Yulis, Mechtaev, Roychoudhury. *Codeflaws: A Programming Competition
  Benchmark for Evaluating Automated Program Repair Tools.* ICSE-C 2017.
- **CodeHacks** (CC BY 4.0): Hort, Moonen. *Codehacks: A Dataset of Adversarial Tests for Competitive
  Programming Problems Obtained from Codeforces.* ICST 2025 (arXiv 2503.23466); data
  doi:10.6084/m9.figshare.24773754.

The recorded LLM replies in `results/m3b-public-replay.tar.xz`, and the two LLM explanations quoted in
[demo.md](demo.md), were generated by Google's `gemini-3.5-flash-lite` through the Gemini API.
