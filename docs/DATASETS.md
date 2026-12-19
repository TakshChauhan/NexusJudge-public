# The optional datasets

The published evaluation used 76 wrong submissions. The 39 in `problems/` are ours and ship with this
repository. The other 37 are real Codeforces submissions taken from two research datasets, and **they are not
here**: no programs, tests or hack inputs. You don't need them to build, test or replay what this repository
ships.

| | Codeflaws | CodeHacks |
|---|---|---|
| Paper | Tan et al., ICSE-C 2017 | Hort & Moonen, ICST 2025, [arXiv:2503.23466](https://arxiv.org/abs/2503.23466) |
| Get it from | the project's site, <https://codeflaws.github.io> | [doi:10.6084/m9.figshare.24773754](https://doi.org/10.6084/m9.figshare.24773754) |
| Licence stated by the dataset | MIT (in its GitHub repository) | CC BY 4.0 |
| Size we downloaded | 265.7 MB tarball | 38.6 MB zip |
| Used here | 5 problems, 15 bugs | 6 problems, 22 bugs |

Read each dataset's terms, and Codeforces' terms, before you use or share anything from them. The dataset's
licence may not settle the rights of the individual contestants.

## Status: manual, no importer yet

There is no script that installs the datasets. To evaluate a dataset submission today, build a problem folder
by hand (contract 3 in [ARCHITECTURE.md](ARCHITECTURE.md)): your own statement summary, `gen.py`,
`validator.py`, `model.py`, a reference and a brute, then the submission under `bugs/` with
`origin: codeflaws` or `origin: codehacks` and its `source`. CodeHacks bugs also need
`bugs/<name>.hack_input.txt`.

- Treat everything you download as untrusted. Don't run dataset scripts or notebooks. Compile and run dataset
  programs only through `nj-run`, inside the isolated machine.
- `data/` is gitignored; keep the downloads there. Don't commit dataset files to a public fork.
- A problem you add changes the corpus, so `tests/test_problems.py::test_shipped_corpus` and
  `scripts/verify_public_tree.py` will report it. That is intended.

With the datasets you could run stress and new LLM searches on those submissions. You could not replay the
recorded LLM runs on them: their prompts contain the submissions' source, so those recordings are private.

## The 37 submissions

The numbers are Codeforces submission ids. Results for each are in
[`results/m3b-rows/results.csv`](../results/m3b-rows/results.csv), as `cf<id>` or `ch<id>`.

| dataset | problem | name in the results | submissions |
|---|---|---|---|
| Codeflaws | [144-A](https://codeforces.com/problemset/problem/144/A) | `cf144a_general` | 17545888, 18061142, 18351193 |
| Codeflaws | [149-A](https://codeforces.com/problemset/problem/149/A) | `cf149a_business_trip` | 16459723, 16510324, 16896380 |
| Codeflaws | [257-A](https://codeforces.com/problemset/problem/257/A) | `cf257a_sockets` | 2955270, 4070019, 17975370 |
| Codeflaws | [439-A](https://codeforces.com/problemset/problem/439/A) | `cf439a_devu` | 14856034, 14921985, 17988357 |
| Codeflaws | [496-A](https://codeforces.com/problemset/problem/496/A) | `cf496a_difficulty` | 13062587, 16451574, 17289012 |
| CodeHacks | [40-B](https://codeforces.com/problemset/problem/40/B) | `ch40b_repaintings` | 179436, 179518, 179685 |
| CodeHacks | [293-A](https://codeforces.com/problemset/problem/293/A) | `ch293a_weird_game` | 3603748, 3604693, 3605485 |
| CodeHacks | [655-B](https://codeforces.com/problemset/problem/655/B) | `ch655b_mess_makers` | 16789708, 16789945, 16793248 |
| CodeHacks | [736-B](https://codeforces.com/problemset/problem/736/B) | `ch736b_taxes` | 22535835, 22535995, 22538698, 22539635, 22541706, 22545031 |
| CodeHacks | [771-A](https://codeforces.com/problemset/problem/771/A) | `ch771a_friendship` | 25612381, 25620356, 25621068, 25621383 |
| CodeHacks | [806-A](https://codeforces.com/problemset/problem/806/A) | `ch806a_success_rate` | 26928612, 26930013, 26935629 |

Codeflaws' accepted fixes also served as the references for its five problems: 17252186 (144-A), 16459739
(149-A), 2955271 (257-A), 14856052 (439-A) and 13321295 (496-A). CodeHacks has no accepted solutions, so we
wrote those references ourselves.
