A synthetic test fixture, not part of the corpus. We wrote every file here. It imitates the shape of a problem
imported from a dataset, so the suite covers that code without shipping any dataset material: C sources, dataset
origins with a `source`, human-style hack inputs, the `stress_resistant` subset, and a brute that exits 99.
The `codeflaws`/`codehacks` origins in bugs.yaml are labels the loader requires; no program comes from there.
