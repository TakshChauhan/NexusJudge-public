Real wrong submissions written by people. Add `name.cpp` here and an entry `human/name:` in ../../bugs.yaml
with `origin: human` plus the usual fields (category, stress, notes; witness if stress is missed).
Find the stress label with: python -m nexus.stress problems/<slug> problems/<slug>/bugs/human/name.cpp
and the max arm (--sizes max --budget 20).
