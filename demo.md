# Demo: two finders, one verified counterexample (about 2 minutes)

Setup: the README's Setup steps, plus the recorded bundle unpacked
(`mkdir -p runs && tar -xJf results/m3b-public-replay.tar.xz -C runs`), with the venv active. **No API key and no
network:** the LLM finder answers every model call from the recorded Gemini cache (`--replay`). Every input
it proposes still runs for real through the validator, the reference and the compiled submission in the
sandbox, and a cache miss is an error, not a call.

```bash
R="--provider gemini --model gemini-3.5-flash-lite --replay --cache-dir runs/m3b-public/llm_cache"
```

The output below is real, captured on 2026-11-18 inside the `nexus` machine. Timings vary a little run to run.

---

## 0:00 The problem and the bug (15 s)

Maximum subarray sum: `n ≤ 2·10^5`, `|a_i| ≤ 10^9`, so the answer needs 64 bits. `overflow.cpp` is a
textbook Kadane with an `int` accumulator:

```cpp
    int best = INT_MIN, cur = 0;            // problems/maxsub/bugs/overflow.cpp, line 9
    ...
        cur = max(cur + a, a);
```

**Say:** "The judge's job is not 'is this wrong?', it's 'prove it': an input that the validator accepts, on
which the reference and the submission disagree."

## 0:15 Finder 1: random stress (25 s)

```
$ python -m nexus debug problems/maxsub problems/maxsub/bugs/overflow.cpp
{
  "problem": "maxsub",
  "submission": "bugs/overflow.cpp",
  "finder": "stress",
  "input": "42\n284311639 -837744047 -542478085 317284557 461753214 899086740 -860163676 891621754 195602906 483115196 985507444 220775681 -298740654 592985119 189867503 847632513 251098984 411628814 518838079 -110075406 -995143503 989760628 -276489882 697553407 671022592 -646160062 322378362 487759700 64526074 223629298 138611104 628360457 -928665414 -959563231 620880968 -553652487 414610678 250043216 930996137 537954853 -941392810 -324248201\n",
  "minimized_input": "3\n678861008 483115196 985507444\n",
  "expected": "2147483648\n",
  "got": "1161976204\n",
  "verdict": "WA",
  "attempts": 2,
  "llm_calls": 0,
  "seconds": 1.267,
  "shrink_unstable": false
}

Explanation: Stress found it after 2 random inputs. On the minimized input the reference prints '2147483648'; the submission prints '1161976204'.
[exit 0]
```

**Say:** "Random inputs found it on the second try. ddmin then cut 42 numbers down to 3 whose sum is exactly
2^31, one past `INT_MAX`. The minimized input was checked again through the same gate."

## 0:40 Finder 2: the LLM agent, same bug (25 s)

```
$ python -m nexus debug problems/maxsub problems/maxsub/bugs/overflow.cpp --finder llm --mode direct $R
{
  "problem": "maxsub",
  "submission": "bugs/overflow.cpp",
  "finder": "llm",
  "input": "3\n1000000000 1000000000 1000000000",
  "minimized_input": "3\n147483648 1000000000 1000000000\n",
  "expected": "2147483648\n",
  "got": "1147483648\n",
  "verdict": "WA",
  "attempts": 1,
  "llm_calls": 1,
  "seconds": 1.708,
  "shrink_unstable": false
}

Explanation: The submission uses `int` for `best` and `cur` (initialized to `INT_MIN`), causing integer overflow when the expected sum is `2147483648`. Specifically, `best` wraps around and stores `1147483648` instead of the correct larger value.
[exit 0]
```

**Say:** "The model read the source and proposed three values of 10^9 as JSON data. It never writes code we run.
We don't trust its claim: the input went through the validator, the reference and the sandboxed submission like
any stress input. The value pass then shrank the first number toward 0 while it still failed. The
explanation is one extra call, made after the fact, from the verified input plus expected vs got."

## 1:05 Where the finders differ (35 s)

`hybrid_skip_last.cpp` runs an O(n²) brute for `n ≤ 3000` and a Kadane loop above that, and the loop
stops one element early:

```cpp
    } else {                                     // problems/maxsub/bugs/hybrid_skip_last.cpp, line 23
        for (int i = 0; i < n - 1; i++) {
```

```
$ python -m nexus debug problems/maxsub problems/maxsub/bugs/hybrid_skip_last.cpp
{"problem": "maxsub", "finding": null, "attempts": 1000}
[exit 1]
```

```
$ python -m nexus debug problems/maxsub problems/maxsub/bugs/hybrid_skip_last.cpp --finder llm --mode params $R \
    | sed -E 's/^(  "(minimized_)?input": .{60}).*/\1 …/'
{
  "problem": "maxsub",
  "submission": "bugs/hybrid_skip_last.cpp",
  "finder": "llm",
  "input": "5000\n418822301 459256788 269228259 130837251 389853741 589 …
  "minimized_input": "3006\n0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 …
  "expected": "1342964469773\n",
  "got": "1342922324302\n",
  "verdict": "WA",
  "attempts": 1,
  "llm_calls": 1,
  "seconds": 5.663,
  "shrink_unstable": false
}

Explanation: The submission fails because the loop in the `else` branch (`for (int i = 0; i < n - 1; i++)`) stops at `n - 2`, omitting the final element of the array when $n > 3000$. Because of this, any maximum subarray ending at or including the last element is ignored, leading to a wrong output.
[exit 0]
```

**Say:** "1,000 random tiny and small inputs never reach n > 3000, so stress misses it. In params mode the model
doesn't type 5,000 numbers: it asks the problem's own trusted generator for `n = 5000`, and the generator
writes the input. ddmin cut it to n = 3006, still above the threshold."

## 1:40 The honest caveat (20 s)

**Say:** "This bug was written by Claude as a stress-hard example, so it flatters the LLM. On the 37 human bugs
from Codeforces, the LLM's 89% against stress's 84% is not a real difference with this corpus. What *is* solid:
744 findings, 0 false positives, and the LLM runs on all 39 of our own bugs replay offline from a 5.6 MB file in the
repo. The 37 human programs aren't redistributed, so their results are recorded rows, not something you can re-run
from this clone." (Results and threats: README.)
