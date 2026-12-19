# Decisions

Format: date. Decision. Why. What would change it.

This is the development log of the original, private repository, lightly edited for publication (personal paths and
account details removed). It is kept as history, so older entries mention things that aren't in this repository:
the dataset problems, `reports/`, `scripts/daily_run.sh`, `scripts/make_m3b_bundle.py`, `results/m3b-recorded.tar.xz`,
ROADMAP.md, CLAUDE.md and runs named `runs/m3*`. "You" is the developer and "M1" to "M4" are milestones. The first
entry describes what this repository contains.

**2026-12-19. The public repository ships only our own material, with a fresh history.**
Why: 37 of the 76 evaluated bugs are contestants' programs. The datasets that contain them are MIT and CC BY 4.0, but
whether those licences settle each contestant's rights is unresolved, so nothing here depends on it.
- **Shipped:** the code, the 6 classic problems with 39 Claude-written bugs, every row of the published run
  (`results/m3b-rows/results.csv`, no source in it), and a replay bundle for those 39 bugs.
- **Not shipped:** dataset programs, tests and hack inputs, and the recorded prompts, replies and explanations about
  them. Exact replay of all 76 bugs is possible only from the private archive.
- **Suite:** the paths that only dataset problems exercised (C sources, hack inputs, dataset origins, the subset,
  brute's exit 99) are covered by a synthetic problem in `tests/fixtures/problems/`.
- **Gemini output:** this closes the "before a public push" item of 2026-11-18. The Gemini API terms (effective
  2026-03-23, read 2026-12-19) say Google claims no ownership of generated content, and state no ban on publishing it.
  The general Google APIs terms they build on weren't reviewed. The responses are labelled as Gemini's and kept outside
  the MIT licence (THIRD_PARTY_NOTICES.md).

Change if: the rights question is settled, or an importer rebuilds the dataset problems from a user's own download.

**2026-10-29. Develop in an OrbStack Linux machine, not macOS.**
Why: the engine needs Linux rlimits that are actually enforced, and later namespaces, cgroups and seccomp.
macOS has none of the last three. An *isolated* machine also keeps submissions and agent commands away from the
host Mac's files and keys.
Corrected 2026-11-03: the machine shares exactly one Mac folder, the project, via virtiofs
under /mnt/mac. The rest of the Mac (home, `.ssh`) doesn't exist in the VM, but until
M3a-iso, submissions (as nj-runner) could read the whole repo and write it: virtiofs shows every file as
owned by whoever looks, and a test write to a repo file as nj-runner succeeded. Since 2026-11-03, nj-run hides
/mnt/mac from the child (mount namespace, below).
Change if: OrbStack is unavailable. Then use a Docker dev container.

**2026-10-29. Python orchestrates; C++ only for the engine.**
Why: the engine is where systems depth lives. Stress loops, ddmin, the LLM client and the eval are simpler and
quicker in Python.
Change if: orchestration overhead dominates runtime (measure first).

**2026-10-29. FastAPI, not Spring Boot.**
Why: it shares a language with the agent and the evaluation.
Change if: the web layer outgrows it. It is thin, so it could be swapped.

**2026-10-29. No LangGraph, no RAG, no Kafka, no Redis, no gRPC for the MVP.**
Why: the agent is a bounded loop with one tool (run-and-verify). There is nothing worth retrieving that isn't
already in the prompt. There is one machine and one process. Each can come back when a measured problem
needs it.

**2026-10-29. The engine reports process facts; Python decides verdicts.**
Why: it keeps the C++ small and testable, and the verdict policy can change without recompiling.

**2026-10-29. LLM output is data, never code.**
Why: running model-written generators would mean executing untrusted code outside the engine's purpose, and
it would make the eval murky. The LLM may set parameters of my own `gen.py`.

**2026-10-29. Unique-answer problems only for the MVP.**
Why: a token comparator is enough. Custom checkers come later.

**2026-10-29. Verification gate before any claim.**
Why: the project's whole value is "verified". A finding needs validator pass + ref OK + sub differs, on both the
original and the minimized input.

**2026-10-29. nj-run runs as root via sudo and drops to the dedicated user `nj-runner` in the child.**
Why: a separate uid makes `RLIMIT_NPROC` meaningful (it counts per user) and lets cleanup kill by uid.
Change if: namespaces/cgroups land, which give a pid namespace and a cgroup to kill instead.

**2026-10-29. Cleanup kills every nj-runner process; runs are serialized with a lock.**
Why: killing the process group misses grandchildren that `setsid()`. `kill(-1)` as nj-runner reaches them.
Its return value can't signal "done" (it's 0 whenever any other process exists), so `/proc` is checked.
Change if: parallel judging is needed. Then use one uid per slot, or a cgroup per run.

**2026-10-29. Exec failure gets its own status, EXEC_FAILED, reported via a CLOEXEC pipe.**
Why: exit code 127 is ambiguous (a submission can exit 127). EXEC_FAILED/ENGINE_ERROR map to IE, never RE.

**2026-10-29. RLIMIT_STACK = memory limit.**
Why: CP solutions recurse deeply (DFS on 1e6 nodes). The 8 MB default would turn correct code into RE.
Stack still counts against RLIMIT_AS.

**2026-10-29. MLE = rerun at 4× memory on any crash** (was 2×, changed in M1 review).
Why: "max_rss near the limit" is fragile, because the threshold depends on libc overhead. The rerun is
direct evidence. It costs one extra run, only on crashes. 4× catches more one-shot over-allocations than 2×.
Change if: cgroups v2 `memory.events` is available.

**2026-10-29. MLE needs RSS evidence: the 4× rerun's max_rss must exceed the limit; "rerun OK" no longer counts.**
Why: found in M2. `inversions/bit_no_compress` reads ~1.9 GB past a heap array. It segfaults on every run at
256 MB, but at 1024 MB 13 of 60 runs hit mapped memory (ASLR) and succeed, which made it a false MLE.
Cost: a program that reserves > limit virtual memory, touches less, then crashes without bad_alloc is now RE.
Change if: the engine reports peak virtual memory, or cgroups v2 `memory.events` is available.

**2026-10-29. Uncaught std::bad_alloc (SIGABRT + "std::bad_alloc" in stderr) = MLE, without a rerun.**
Why: a single allocation > 4× the limit (fixture `huge_alloc`, 3 GB at 256 MB) fails instantly at both
limits with tiny RSS, so the rerun calls it RE. libstdc++'s terminate message names the exception.
stderr is submission-controlled, but forging it only turns RE into MLE, still a failure. The rerun stays for
OOMs that surface as SIGSEGV (unchecked `malloc`).
Change if: cgroups v2 `memory.events` is available; or a non-libstdc++ runtime is added.

**2026-10-29. Compile profile: g++ -B/usr/bin/ -std=c++20 -O2 -pipe; 20 s cpu, 30 s wall, 2 GB, procs 16.**
Why: keeps the compiler's environment empty (no PATH) while letting collect2 find ld. 2 GB leaves room for
heavy templates but stops `#include "/dev/zero"` in ~0.1 s.

**2026-10-29. API keys live in ~/.config/nexusjudge/env (mode 0600, owned by the user), never inside the
project folder, because nj-runner can read the project folder.**
Why: the project is on the OrbStack Mac mount, which is world-readable to nj-runner. (The home
directory is 0750, so nj-runner can't even traverse to the env file; 0600 is the second layer.)
Change if: submissions run in a mount namespace that hides the project folder. (Since 2026-11-03 they do. Kept
anyway: the mask exists only inside nj-run's child, and anything else running as nj-runner would see the
repo again.)

**2026-10-29. PyYAML for problem.yaml and bugs.yaml (M2).**
Why: the problem folders are hand-edited config, and YAML is what contract 3 specifies. The one new
dependency, approved for M2.

**2026-10-29. All C++ goes through nj-run, including the trusted ref and brute.**
Why: one execution path, and refs are LLM-written in this project until reviewed. Measured cost: 3.4 ms per
run through sudo, against 0.3 ms direct. Stress loops stay fast enough.
Change if: the eval's run count makes the overhead dominate. Measure first.

**2026-10-29. The verification gate (nexus/verify.py) exists from M2.**
Why: stress and the shrinker need it, and contract 4's validity rules must have exactly one implementation.
M3's agent reuses it. (Shrinking now keeps the verdict; see 2026-10-31.)

**2026-10-29. Each bug carries a stress label (small | max | missed), asserted by tests.**
Why: "record which bugs random stress misses" has to stay true as gens change. A `missed` bug must fail a
hand-written witness test, so a missed bug is never secretly an equivalent program.

**2026-10-29. Generators are plainly random, not tuned to the bugs.**
Why: the stress baseline must be fair to the LLM arm. One exception: pairs_sum_k picks k as the sum of two
elements half the time, because a uniform k almost never has a pair, so nothing could be tested at all.

**2026-10-29. Don't shrink a TLE finding with more than 1,000 items.**
Why: TLE at max size depends on size, and every failing candidate costs a full time limit. A small TLE
input (e.g. an infinite loop) is still shrunk.

**2026-10-31. Stress-hard bugs: 13 of 40 bugs are labelled missed, each with its own named witness.**
Why: with only one missed bug, M3 couldn't show the LLM finder beating stress. The 12 added bugs need
structure random gens don't produce: exact ±1e9 values (sentinels), n above a hybrid threshold, all-equal
runs, a strictly decreasing array, outputs over 2 MiB, and libstdc++ hash collisions. The gens stay unchanged
(see "plainly random" above), so the baseline is not weakened to make room for the LLM.
`witness:` names the tests per bug, so a witness can't silently pass because another test fails instead.

**2026-10-31. Human bugs live in bugs/human/ with origin: human.**
Why: real WA submissions are the honest eval set. Claude's bugs are deliberate and may be easier to explain.
Results can then be reported per origin. Same schema and tests as Claude's bugs.

**2026-10-31. Shrinking also moves values toward 0, after ddmin.**
Why: ddmin only removes items, so an overflow witness kept 3 values near 1e9. The value pass runs per
integer (0 first, then a binary search on |v|), every candidate through the gate, with its own 300-test
budget. Binary search assumes failure is monotone in |v|; when it isn't, the result still fails, it's
just not minimal.

**2026-10-31. Shrinking keeps the original verdict (replaces "ddmin accepts any failing verdict").**
Why: with the value pass, inversions/bit_no_compress's RE input shrank to a value just past the array, where
the out-of-bounds write lands in mapped memory and the program prints garbage (WA). A finding should show the
failure stress actually found. Cost: some inputs shrink less.

**2026-10-31. M3 is split: M3a builds the LLM finder and the eval fully offline; M3b makes real calls.**
Why: everything except the provider can be built and tested deterministically with a FakeProvider, so the
first real API call happens on a pipeline that is already verified. Provider order (yours): Gemini first,
Claude second. The real providers are stubs; no network code exists yet.

**2026-10-31. LLM responses go through a record/replay cache keyed by sha256 of the full request.**
Why: "reproducible from one command" with a sampling model means replaying recorded responses. The key covers
provider, model, messages, max_tokens and seed; the seed is the LLM arm's run index, so its 3 runs are 3
distinct requests. `--replay` makes a miss an error rather than going online. runs/ is gitignored for now;
whether to commit the cache of real responses is an M3b decision.

**2026-10-31. Equal budgets: 1,000 submission executions per bug per run in every arm; LLM arms also 15 search
calls.**
Why: executions are the shared cost. Shrinking runs are not counted in any arm (stress never counted them),
and invalid candidates never execute, so they cost a call but no executions. The post-finding explanation
call is outside the 15 and reported separately; its tokens are counted.

**2026-10-31. The LLM gets parametric generators, not code.**
Why: a direct-input LLM can't write n = 200,000 values, which would make every size-dependent bug unreachable
for a reason that has nothing to do with reasoning. gen_params is our trusted code; the LLM only picks values
from a declared schema (checked before use), and the output still goes through the validator and the gate.
Two LLM arms (direct, params) measure what the generators add.

**2026-10-31. The prompt shows comment-stripped source under a neutral id; nothing else per-bug.**
Why: the bug files' comments and names describe the bug (they were written as labelled examples). Tested
invariant: the prompt builder reads only statement.md, and the prompt minus the stripped source is identical
for every submission to a problem.

**2026-10-31. The FakeProvider's "heuristic responder" proves the pipeline, not the method.**
Why: it reads only the prompt (the statement's example and the schema) and tries boundary values, so it
exercises every path (bad JSON, invalid candidates, params, findings, explanations). Its detection numbers are
not evidence about LLMs and must not be reported as such.

**2026-10-31. auth.log is capped by size (logrotate maxsize 50M), not silenced.**
Why: every nj-run call goes through sudo, and auth.log reached 300 MB. sudo-rs 0.2.13 (the active sudo) has
no logging settings: visudo rejects `!syslog`, `!pam_session` and `!log_allowed`. Classic sudo is installed
but reads the same /etc/sudoers, so its settings there would make sudo-rs reject the file. Chosen over an
rsyslog drop rule and a setuid nj-run: no audit loss, no engine change. `maxsize 50M` sits in
/etc/logrotate.d/rsyslog's block (logrotate rejects a second block for the same file), so syslog, kern.log
and the others in that block get the same cap; the original is in /root/rsyslog.logrotate.orig.
It's a package conffile, so an rsyslog upgrade may ask about it. Checked by tests/test_system.py.
Change if: sudo-rs gains a logging setting, or nj-run stops going through sudo.

**2026-10-31. Big witness tests are generated, not committed.**
Why: they were ~12 MB of repetitive text. tests/witnesses.py (trusted) declares them; Problem.fixed_tests()
writes them to build/witnesses/<slug>/ with answers from ref through nj-run. Before deleting the files, each
generated input and answer was checked byte-identical to the committed one. Committed tests stay ≤ 50 KB
(asserted).

**2026-10-31. Real human bugs from Codeflaws (MIT) and CodeHacks (CC BY 4.0).**
Why: Claude-written bugs were designed knowing the generators, so "stress misses them" holds by construction.
Codeflaws (Tan et al., ICSE-C 2017) gives wrong C submissions with the author's accepted fix and tests;
CodeHacks (Hort & Moonen, ICST 2025, doi:10.6084/m9.figshare.24773754) gives submissions broken by human
hacks, so we can compare our minimized counterexample with the human one. Both are cited in ARCHITECTURE.md
"Data sources". Data stays in data/ (gitignored); dataset scripts and notebooks are never run.
Selection: Div2 A–C, rating ≤ 1600, unique output, simple input, WA, C/C++; 5 problems and 3 bugs each per
dataset. Statements are our summaries plus the URL (Codeforces owns the text); handles aren't stored.

**2026-10-31. Codeflaws "accepted" is not proof of correctness; refs are checked twice.**
Why: 337-A and 673-A have accepted fixes that fail *valid* dataset inputs, so both problems
were dropped (and 478-A for 17/20 duplicate bugs; alternates 149-A and 257-A passed every check). On 496-A
the first accepted fix passed all 22 dataset tests but disagreed with our brute on 90/1000 random inputs
(e.g. `1 4 9 13 16 19`: it says 7, the answer is 6); the other 7 accepted fixes agree, so 13321295 is the ref.
Rule: a ref must pass every valid dataset test **and** agree with brute on 1,000 random small inputs.

**2026-10-31. "3 behaviourally distinct bugs" = different failing-test sets, least overlap, one per author family.**
Why: different code is not different behaviour. Candidates are grouped by their failing set on the dataset's
tests (plus all hack inputs of the problem for CodeHacks); groups are picked greedily for the largest Jaccard
distance; sources ≥ 80% similar (after removing comments and whitespace) count as one family. Consequences:
CodeHacks 273-A (all 23 bugs fail the same tests), 256-A (2 behaviours) and 73-A (all 9 bugs one author's
resubmissions with hard-coded answers) were dropped for 293-A and 40-B.

**2026-10-31. A brute may exit 99 for "outside my range".**
Why: in one-number problems (Taxes: n ≤ 2e9) small inputs aren't small values. write_answers skips the
cross-check for those inputs only; the 1,000-input ref == brute test never accepts a skip, so generators keep
tiny/small inside brute's range.

**2026-10-31. An unstable shrink keeps the verified unshrunk finding (shrink_unstable: true).**
Why: undefined behaviour can flip a verdict between runs (RE ↔ WA); the old assert crashed an eval. The
original input was verified, so it is still a valid finding, just not minimized. Contract 4 gains the field.

**2026-10-31. logrotate runs hourly (systemd timer override).**
Why: maxsize is only checked when logrotate runs; one eval can add > 50 MB to auth.log in a day.
/etc/systemd/system/logrotate.timer.d/hourly.conf; checked by tests/test_system.py.

**2026-10-31. A stress-resistant human subset (M2c): 9 CodeHacks bugs that every stress arm misses.**
Why: M3 needs human-written bugs where random stress fails, to see whether targeted inputs help. This subset is
**selected by the outcome we measure**, not sampled: each bug is kept *because* stress missed it. So it must
never be reported as "the LLM finds X% of human bugs". Report it separately (bugs.yaml `subset:
stress_resistant`), alongside the unselected corpus.
Protocol: CodeHacks WA hacks on GNU C/C++, index A–C, rating ≤ 1800, unique output, simple input. 5 existing
problems plus 4 new ones (89-A, 806-A, 123-B, 105-A; for each, our ref and brute agreed on 1,000 random inputs).
Candidates were grouped by failing-test set on the dataset's tests plus every hack of the problem (one per
behaviour), screened smallest set first, skipping author families. Each screen ran the full stress protocol
(tiny 1,000, mixed 1,000, max 20, same seeds); only bugs missed by all three were kept.
Result: 441 candidates, 25 excluded before stress, 103 screened, 96 found (77 by the tiny arm, 5 by mixed,
14 only by max), **7 kept**, plus the 2 M2b bugs already missed by every arm = **9**, not 10. The stop rule
(10 kept or 150 screened) wasn't reached: all 4 new-problem slots were used and every behaviour on the existing
problems was screened. 89-A, 123-B and 105-A yielded no kept bug, so their folders were removed.
Side finding: 5 of 12 hacked 105-A submissions pass their own hack here. Their floor(exp*k) in floating point
rounds differently on our aarch64 double than on Codeforces' 32-bit x87 compilers.

**2026-11-01. A verdict flip on re-verification is not a false positive.**
The first full M3a eval failed its zero-false-positive assert on one finding. That finding was
inversions/bit_no_compress (llm-params): minimized input `1 / 2485707` was RE when found, then WA on
re-verification. The bug reads `bit[a]` past the end of a 1e6 vector. Values just past the heap mapping's edge
fault or read garbage depending on ASLR. Six re-runs gave 1 RE and 5 WA. Values ≥ 2.6e6 always gave RE. Value
shrinking walks the input down to exactly that edge. The submission fails either way, so the input is a real
counterexample. Re-verification now counts as a false positive only an input the submission does not fail.
It marks a still-failing finding with another verdict as `reverified=flip` and reports flips separately in
summary.md.
The same flakiness broke the exact LLM replay: the shrunk value differed between the record run and the
replay run, so the explain prompt missed the cache. Fix, chosen over disabling ASLR in nj-run (no engine change,
and submissions keep address randomization): `shrink_failure` re-checks the shrunk input 5 times. If any
re-check passes or changes verdict, it keeps the verified unshrunk input and sets `shrink_unstable`. This
catches most UB edges, not all: a flaky input can look stable for 5 runs.
The 5 re-checks weren't enough. The next replay had no cache miss, but 3 of 456 LLM-arm runs (all
bit_no_compress) differed in their minimized input. Those explain prompts hit the cache only because earlier
record runs had stored both variants. Fix (your choice, over disabling ASLR): `--replay --recorded <run>`
replays the recorded findings. The search is replayed and its failing input must match. The recorded minimized
input is re-checked fresh instead of shrinking again, and the recorded finding is explained. Any divergence
raises `ReplayMismatch`. Trade-off: this replay doesn't re-test the shrinker; plain `--replay` still does.

**2026-11-02. Budgets are caps, not equal budgets (supersedes "Equal budgets" of 2026-10-31).**
Each run has an execution cap of 1,000 (random-max: 20) and, for LLM arms, a search-call cap of 15. At 8 candidates per reply,
an LLM arm can run at most 120 executions, so it never reaches the execution cap. Actual use in the M3a run:
stress medians of 59.5 (tiny) and 33.5 (mixed), and 1,000 on every missed run. llm-direct had a median of 2
and a max of 9 (the FakeProvider has only 9 distinct direct inputs, and repeats aren't re-run). llm-params had
a median of 8.5 and a max of 45. Shrink tests, the 5 stability re-checks, re-verification and the explanation
call count toward no cap (checked in code: `stress()` counts generated inputs, `run_agent` counts executed
candidates, and the explain call is `explain_calls`, not `llm_calls`). summary.md reports executions used per
arm (median, p90, max).

**2026-11-02. A fifth arm, random-max: M2's max-size stress arm (20 inputs per run).** Approved by the developer
on 2026-11-02, after Claude's M3a-fix item-3 finding below.
random-mixed alternates tiny and small inputs only, so in 1,000 executions it runs 0 max-size inputs. A `max`
label means only M2's 20-input max-size arm found the bug, and that arm wasn't in the M3a eval. So stress was
0/40 on `max` bugs by construction, while llm-params could request max-size inputs. (Example: 736-B small
inputs have n ≤ 5,000; the bug needs a prime n > 11,000.) This wasn't a code bug, since the arms matched their
spec, but it skewed the comparison. The new arm uses the same seeds as the other stress arms. It is capped at
20 because max-size inputs are slow (up to ~2 MB, each run on ref and submission). Its findings are shrunk like
every other arm's.

**2026-11-02. Stress seed 0 is the selection seed; headline tables are reported out of sample.**
The M2 stress labels (`small`/`max`/`missed`), `test_bug_matches_label`, and the M2c screening of the
stress_resistant subset all ran stress at seed 0 (the `stress()` default). The eval's stress repeat r uses
seed r × 1,000,000, so repeat 0 is seed 0 again. On it, every stress arm misses every `missed` and subset
bug by construction, and random-max (M2's max arm, same seed) finds every `max` bug. summary.md therefore reports the stress-label × arm table and the subset table
twice: all seeds (labelled as including the selection seed) and out of sample (stress repeats 1–4 only). LLM
runs never took part in any selection, so all of them count in both.

**2026-11-02. Corpus provenance.**
76 bugs in 17 problems:
- **39 Claude-written** (origin `claude`) in the 6 classic problems, 13 of them labelled `missed` (including
  the stress-hard bugs added in M2). Claude wrote them, not the developer, so they reflect what Claude imagines
  a bug to be.
- **15 Codeflaws** (MIT; 5 problems × 3 behaviourally distinct WA submissions, refs from accepted fixes,
  checked twice).
- **22 CodeHacks** (CC BY 4.0; 6 problems). 15 are an unselected sample (M2b). 7 more were selected because
  stress missed them (M2c), and with 2 M2b bugs they form the 9-bug stress_resistant subset.

Mechanical mutants (`nexus/mutate.py`: `<`↔`<=`, `long long`→`int`, ±1 dropped) were planned but **never entered
the corpus**. The planned 10,000-test equivalence filter was never built, so equivalent mutants (uncatchable
by construction) couldn't be removed. Once real human bugs were available (M2b/M2c), mutants added nothing an
honest eval needed. `nexus/mutate.py` and its tests remain, but nothing in the eval uses them. Whether to delete
them is open.

**2026-11-03. nj-run's child runs in its own mount namespace with an empty tmpfs over /mnt/mac (M3a-iso).**
Why: M3a-fix item 6 found that submissions could read the repo (refs, brutes, validators, tests, `.git`), and
probably write it. A repo write as nj-runner was then confirmed. Done in the child while it is still root,
before rlimits and the privilege drop: `unshare(CLONE_NEWNS)`, then `mount("/", MS_REC|MS_PRIVATE)`, so nothing
propagates back (systemd makes `/` shared), then a tmpfs over /mnt/mac: mode 000, `ro,nosuid,nodev,noexec`,
size 4k. If any step fails, the child reports ENGINE_ERROR naming the step over the CLOEXEC pipe and never
execs. Checked by `tests/test_isolation.py`:
- the read and write fixtures on `problems/maxsub/ref.cpp` get EACCES, and ref.cpp's sha256 is unchanged;
- a failing build (`nj-run-badmask`) never execs;
- the mask is visible only in the child's mountinfo, and the VM's `mount` output for /mnt/mac is unchanged
  after the session (conftest);
- an unprivileged user namespace can't unmount the mask or `rbind` its way under it (locked mounts).

Two fd paths go around a path mask, so the child gets **copies** in its workdir:
- **stdin.** When it is a regular file, nj-run (as root) copies it to a root-owned 0444 `stdin` and passes
  that instead. Found while implementing: with stdin a repo file (every fixed test and generated witness),
  reopening `/proc/self/fd/0` for writing reached the original through the mask (confirmed with a scratch
  file in build/).
- **The executable.** `/proc/self/exe` is the same kind of link. nj-run copies it to `bin/<basename of the
  resolved path>`; the name matters because rust-coreutils dispatches on it. The executable is read with
  the sudo caller's file permissions (`setfsuid(SUDO_UID)`; at first nj-runner's, changed the same day, see
  the /tmp entry below), so root never reads a file the caller couldn't. The copy is owned by nj-runner and
  is 0500 only if the caller could exec the original: the x bit of the mode class that applies to the
  caller, and not on a noexec mount. Otherwise it is 0400, and execve fails. A missing or unreadable
  executable is EXEC_FAILED. `--exe` must be absolute.

The compile profile's source and output are paths in arguments, so they must lie outside the mask. judge.py
already stages them in a fresh /tmp dir; `compile_cpp` now refuses a workdir under /mnt/mac. Measured cost:
2.35 → 2.62 ms median per run with the /tmp fix below included (300 runs of A+B, one sample each; near
noise).
What stays visible: everything else in the VM (see ARCHITECTURE.md, trust boundaries). This is one
namespace, not a sandbox.
Change if: the repo moves off the share.

**2026-11-03. The judge's /tmp dirs are private (0700); nj-run reads the executable as the caller.**
Why: after the mask, a submission could still read other runs' files in /tmp. Measured as nj-runner during a
`verify.check`:
- `/tmp/nj-judge-*` was 0755 (`compile_cpp` chmod), holding `sub` (0755: ref, brute and bug binaries) and
  `compile.*`/`run.*` (0644, created by nj-run);
- `/tmp/nj-problem-*` was 0755 (`Problem` chmod), holding `in.txt`, `check.in` and **`check.ans`**: the
  expected answer, which `verify.check` writes before the submission runs.

So a submission written to cheat could print `check.ans`, or exec ref's binary on its own stdin.
Fix:
- both dirs keep mkdtemp's 0700, and the binary is 0700;
- nj-run's output files are 0600, also when the file already exists;
- the compiler's writable stage is its own `/tmp/nj-stage-*` (0777), deleted right after the compile. No
  submission can be alive then: runs are serialized, and every nj-runner process is killed after each run;
- nj-run reads the executable with the caller's permissions (it used nj-runner's, which needed world-readable
  binaries). That is the same rule sudo applies, so root still never reads a file for the child that the
  caller couldn't.

Checked by `tests/test_isolation.py::test_submission_cannot_read_other_runs_files`. Its probe lists /tmp and
tries every `nj-*` dir, both by listing and by the judge's file names; a planted world-readable dir is the
positive control.
Change if: /tmp itself is made private to each run (a mount namespace over /tmp too, binding only the
workdir). Mode bits then stop being the only guard.

**2026-11-04. M3b uses free-tier Gemini only ($0, no billing account), with a request cap instead of a dollar
cap.** (Your constraint, 2026-11-03; plan in reports/M3b-plan.md.)
- **Models.** Only those whose pricing-page row lists a free tier: 3.8 Flash, 3.6 Flash, 3.5 Flash-Lite and
  3.1 Flash-Lite. `-latest` and `-preview` are excluded, because they can change under a fixed name.
  `models.list` lists paid-only models too (`gemini-4-argon`), so it can't serve as the allowlist.
- **Tier.** The tier can't be read with an API key (AI Studio's Projects page shows it), so the client
  refuses to call without `GEMINI_TIER=free` in the key file. Every run logs model, tier and limits.
- **Limits.** The RPM/RPD/TPM come from AI Studio's rate-limit page; the API doesn't expose them. They are
  passed as flags and enforced before sending, against a per-project ledger, since Google applies limits
  "per project, not per API key".
- **429s.** A daily-quota 429 stops for the day (exit 4, `--resume` the next day). Any other 429 is retried at
  most 3 times; 5xx and connection errors at most 5 attempts. Never retry-forever. The daily/minute split
  matches `quotaId` names in `google.rpc.QuotaFailure`; no real quota-429 body has been seen yet.
- **Client.** stdlib `urllib`, no SDK: one endpoint doesn't justify a dependency. Redirects are refused
  because urllib would copy the key header to the new location.

Why: the project has no API budget, and a reproducible eval only needs the calls recorded once. Replay is free and
needs no key.
Change if: a funded key becomes available (then reopen the dollar-cap design in the M3b plan's first
revision).

**2026-11-07. The pilot and full run use `gemini-3.5-flash-lite`, not `gemini-3.8-flash`, with one LLM run per
bug as the commitment.** (Your decision, 2026-11-07.)
- **Limits, read from AI Studio's rate-limit page** (Free tier, no billing):
  3.8 Flash 5 RPM / 250K TPM / 20 RPD; 3.5 and 3.1 Flash-Lite 15 / 250K / 500. `gemma-4-31b` (30 / 16K / 14.4K)
  was rejected because 16K TPM is too small for late-run prompts.
- **Why.** The pilot plus S1–S4 is at most 2,432 calls. At 20 RPD that takes 122 days (71 at the fake's call
  counts), and 6 quota-days remain through Nov 12. At 500 RPD with a reserve of 5 it takes 5 (3).
- **3.5 over 3.1.** It is the newer of two models with the same limits. Pricing pages don't rank capability, and
  neither can we; the pilot is the evidence.
- **Limiter:** `--rpm 15 --rpd 500 --tpm 250000`, reserve 5.
- **Scope.** Pilot + S1–S4. S5/S6 run only if the pilot's real call counts make them fit with 2 days to spare.

Why: 3.8 Flash can't complete even the pilot in time. One model throughout keeps the arms comparable and lets
the full run reuse the pilot's recorded calls.
Cost: a smaller model may find fewer bugs, so the report describes the finder as a small free model.
Change if: the project's limits change, or the pilot shows the model can't do the task (then 3.1 Flash-Lite is
the only other model with this RPD).

**2026-11-07. Full run after the pilot: S1–S4 only, with an unchanged agent, in one out dir per commit.**
(From the pilot, `reports/M3b-pilot.md`.)
- **S5/S6 dropped.** Your rule allows them only with 2 days to spare. At the pilot's rates, S1–S4 plus S5 is
  about 1,965 calls against about 1,801 available by Nov 10.
- **The prompt is unchanged, but a parser bug is fixed.**
  - 59 of the pilot's 70 bad replies are genuine model errors: invalid JSON, an extra key, empty replies. The
    pilot's runs are part of S1–S4's data, so changing the prompt after seeing them would tune the agent on its
    test bugs. That rate is reported as a limitation.
  - The other 11 contained a complete, schema-valid answer object that `parse_reply` rejected only because it
    had no fence or had extra text around it. That is a bug: the parser already accepted the same object
    inside a fence with prose around it.
  - The fix: when the fence body or the whole text isn't valid JSON, use the last complete top-level object with
    `inputs` or `params`. Invalid JSON is still rejected with the same message, and the schema is unchanged.
  - Only 7 pilot runs change. They are re-sent; the other 31 stay cache hits.
- **TPM estimate: one token per char**, not chars/2. The pilot measured 1.18–3.49 chars per token, so chars/2
  undercounted the longest transcripts. Requests don't change, so the cache stays valid.
- **One commit per out dir, enforced.** `<out>/commit` is written on a fresh start, and `--resume` on another
  HEAD is refused.
- **`scripts/daily_run.sh`** always passes `--resume`, because without it evaluate deletes an existing out
  dir's journal.

Change if: the quota or the call counts change enough for S5 to fit with 2 days to spare.

**2026-11-09. M3 closed: the provider as run.** (Settles the open "provider and model" item below.)
- **Provider:** the Gemini API, free tier only, no billing account. No Claude in M3b.
- **Exact model:** `gemini-3.5-flash-lite`, via `POST v1beta/models/gemini-3.5-flash-lite:generateContent`, with
  `thinkingLevel: MEDIUM` and no sampling parameters. The seed is the run index.
- **Cost cap: free tier only, $0.** No billing account exists on the project, and the client refuses to send
  without `GEMINI_TIER=free` in the key file. The money cap is replaced by the request caps below
  (2026-11-04). Actual cost: $0 for 765 requests. (Bullet added in M4, to state the cap in this entry.)
- **Caps per LLM run:**
  - 15 search calls plus 1 explanation call;
  - at most 8 candidates per reply, so at most 120 executions;
  - output budget: 4,096 visible tokens per search call and 400 per explanation, each plus a 12,000-token
    thinking allowance.
- **Limits enforced before sending:**
  - RPM 15, RPD 500 (reserve 5), TPM 250,000;
  - a per-project ledger on Pacific days;
  - the token estimate counts one token per char.
- **Rate-limit handling:**
  - a daily-quota 429 stops for the day (exit 4) and `--resume` continues after the reset;
  - a per-minute 429 waits for its `retryDelay` (90 s at most) and is retried, at most 3 times;
  - 5xx and connection errors back off, at most 5 attempts.
- **Observed** (765 requests: the P2 smoke, the pilot and the full run):
  - 1 daily 429 (`generate_content_free_tier_requests`, limit 500, "requests per day");
  - 1 per-minute 429 (the same metric, limit 15);
  - 2 × 503 and 8 connection errors with no HTTP status.

  Every one was handled as above; details in reports/M3b.md.
- **Replay:** `--replay --recorded runs/m3b-full` reproduced 152/152 LLM runs with 0 provider calls.

**2026-11-18. M4: the recorded M3b run ships in the repo as one compressed archive.** (Closes "Shipping the
LLM cache" below; your choice, 2026-11-18.)
- **What:** `results/m3b-recorded.tar.xz`, 5,725,288 bytes (89 MB unpacked), sha256
  `c9a11267180fb84bd48e1fead8fa32c63ff9b543835073904e1e838139b21f2f`. It holds:
  - all of `runs/m3b-full/results.csv` (1,292 rows), `summary.md` and `commit`;
  - the LLM-arm lines of `rows.jsonl` and `findings.jsonl` only (152 runs, 125 findings), which is what
    `--recorded` and analyze's LLM-only section read;
  - the 753 `gemini/gemini-3.5-flash-lite` cache entries (none of the FakeProvider's 4,187);
  - the quota ledger, which holds status, usage and a request-key prefix, never the key;
  - `SHA256SUMS`.
- **Why commit it, not a release asset:** a fresh clone then has everything, and the check runs before any
  push. 5.7 MB of history is acceptable. The raw files (two ~40 MB JSONL files, from multi-MB TLE and size
  inputs) would have bloated the history and come close to GitHub's 50 MB warning.
- **Built by `scripts/make_m3b_bundle.py`,** deterministically (sorted names, fixed mtime, uid 0), so a
  rebuild from the same `runs/` gives the same bytes. Checked: a rebuild was byte-identical. The API key
  appears in no file of the bundle.
- **Stress rows aren't replayed:** they are read as recorded. `nexus.analyze --stress-from` merges them with a
  replay's LLM rows, so every README table is rebuilt; `scripts/check_readme_tables.py` checks them.
- **Open for you before a public push:** the bundle holds Gemini model output, so check the Gemini API terms
  on publishing outputs.

Change if: a later run replaces M3b as the reported result (ship its bundle the same way, and keep this one or
drop it from the tree).

**2026-11-18. M4 cleanup.**
- **The Claude provider stub is removed.** It only ever raised `NotImplementedError`, and both CLIs already
  rejected `--provider claude`. Fake and Gemini remain; argparse now rejects `claude` itself.
- **SETUP.md is removed.** Its path (`~/Projects/NexusJudge`), its `TODO(human)` workflow and its Learning
  output style were stale (ROADMAP's "Changed" note, CLAUDE.md). The README's Setup replaces it.
- **Kept on purpose:** `nexus/mutate.py` (tested and runnable, and documented as not in the corpus) and
  `experiments/` (the M0 warm-up programs, described in the README layout).

**Open (decide at M3b, before the first real call):**
- **Provider and model per provider.** Same-family bias: 39 of the 76 bugs were written by Claude. If Claude
  also searches for them, it may recognise its own bug patterns, so the claude-origin rows would overstate a
  Claude finder. Report per origin. Prefer a non-Claude model for the headline, or run both and compare origin
  rows. The human (Codeflaws/CodeHacks) rows are the less biased measure. *Partly settled 2026-11-04:*
  free-tier Gemini, no Claude. *Settled 2026-11-07:* `gemini-3.5-flash-lite`. **Closed 2026-11-09** (entry
  above: provider, exact model, call caps, rate-limit handling, as run).
- ~~**Cost cap per eval run.**~~ Replaced 2026-11-04 by the request cap (RPM/RPD) above.
- ~~**Shipping the LLM cache**~~ **Closed 2026-11-18** (entry above: committed `results/m3b-recorded.tar.xz`).
  The original note: (still open; packaging is M4). `runs/` (including `runs/llm_cache`, 37 MB / 4,187 files for the fake) is
  git-ignored, so a fresh clone can't run `--replay --recorded`. Options: commit a compressed archive of the
  cache and the recorded run dir for the reported eval only (needs your OK on repo size), attach it to a
  GitHub release, or publish only results plus transcripts and accept that replay needs the archive. The
  responses of a real provider are model output, not secrets, but check its terms before publishing them.

**2026-12-12. M4-fix: fresh-clone test failures fixed in tests and packaging, not in the corpus or the engine.**
The Dec 7 re-check (`reports/m4-acceptance/`) reproduced the results, but pytest in a `/tmp` clone had 13
failures. The fixes:
- **Empty `bugs/human/` dirs ship as `.gitkeep`.** git doesn't store empty dirs, and the 11 dataset problems
  have no human bugs. The folder-completeness assertion stays. `test_folder_complete` also checks that a
  `.gitkeep` is empty and only sits where there is no source. Bugs come from `bugs.yaml`, so discovery, counts,
  evaluation and replay don't see the file.
- **Isolation tests are layout-aware.** Two layouts are supported:
  - Mac share: the repo is protected by nj-run's mask;
  - Linux-native clone: the repo is protected by its 0700 root.

  The control "plain nj-runner reaches the repo" holds only on the share. It became three tests:
  - a general control on a world-accessible file;
  - `test_mac_share_*`, the old control;
  - `test_native_layout_*`, which checks the 0700 root and that nj-runner can't read, list or write it.

  Each layout skips the other layout's test, with a printed reason. The compile-workdir refusal is tested on
  controlled paths under `/mnt/mac`, including through a symlink. Its old fixture, `REPO/build`, is only under
  the mask in one layout.
- **Secrets tests need no real credentials.** The key-file test uses a synthetic key and checks both layers
  (file mode, directory), each with a positive control. The real key file gets an operational check (mode,
  owner, location, nj-runner can't reach it), using metadata and `test`/`ls` probes only: nothing opens the
  file. It runs when the file exists and is skipped with a reason when
  it doesn't. The old test put nj-runner's `cat` output in its assertion message. If that check had ever
  failed, the real key would have been printed into the test report. Probe output is now discarded.

Why: keep every security assertion meaningful in both layouts instead of skipping or weakening it.
Change if: a third layout is supported, or the mask moves (then `ON_MAC_SHARE` in test_isolation.py changes).

**2026-12-12. Only OrbStack machines are supported (nj-run requires /mnt/mac). Documented, not changed.**
Why: nj-run mounts its mask on /mnt/mac in every run. Where that path doesn't exist, the mount fails and the
run is ENGINE_ERROR, with nothing executed. This fails closed, so it is a portability limit, not a security
bug. Making the mask conditional would change what the sandbox does, which is out of scope for M4-fix. The
README no longer claims "any recent Linux".
Change if: the project must run on a plain Linux host. Then decide what the mask protects there, and test it.

**2026-12-12. Offline replays run under a Python-level network guard (`nexus/offline.py`).**
Why: the Dec 7 replay showed no live call (no key reachable, ledger unchanged) but blocked no sockets.
`python -m nexus.offline MODULE ...` applies the suite's guard to a replay. In that process, non-Unix
`connect`/`connect_ex`, `sendto`/`sendmsg` (UDP), name resolution and `create_connection` raise. The run exits
3 if anything tried, whatever the module did next (caught the error, `sys.exit(0)`, crashed), as
`tests/test_offline.py` checks. `tests/conftest.py` now uses the same function, so the suite also blocks
`sendto`/`sendmsg` (it blocked only connects and name resolution before).

Not covered:
- child processes and native binaries (g++, sudo, nj-run, git, tar);
- C extensions, ctypes or raw syscalls, and `_socket` used directly;
- sockets opened before the guard;
- `os._exit()`.

Chosen over `unshare --net` around the replay, which would need root and a network namespace.
Change if: replays need kernel-level proof of no network (a network namespace around the whole run).

**2026-12-12. `requirements.lock` pins the venv's exact package versions.**
Why: the README pinned only PyYAML and pytest, so a Dec 7 clone got `packaging` 26.4 instead of 26.3. The lock
file lists the six packages of the venv that produced the M3b results and the 563-pass suite. These are the
existing dependencies, none new. Versions only: hashes would need a download step that wasn't reviewed.
Change if: a dependency is added, or a version is bumped (then regenerate it from `pip freeze`).
