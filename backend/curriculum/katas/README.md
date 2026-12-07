# Code katas

Hand-written coding exercises for the AI/ML track. Unlike the daily lesson (written by the AI each morning), a kata is
fixed, human-reviewed content, and the repository's own test suite (`backend/tests/test_katas.py`) proves for each one
that:

* the solution passes every test (run in the same sandbox as generated acceptance suites),
* the untouched starter file fails every test (so the tests really check the work),
* the kata file is well formed (level and topic exist, 3 hints, 3-8 test functions, no test classes).

## Layout of one kata

```
<id>/
  kata.yaml           title, level, topic, minutes, difficulty, requires, why, bridge, task, hints
  starter/<mod>.py    what the learner downloads: signatures, docstrings, `raise NotImplementedError`
  solution/<mod>.py   the reference solution (shown after a pass, or when the learner asks for it)
  test_<mod>.py       the pytest suite the learner runs: `python -m pytest -v test_<mod>.py`
```

`level` is the AI-track level index in `levels.yaml`, `topic` is the 0-based index of the level topic it practises.
`bridge` relates the Python idiom to Kotlin/Swift; `why` says where an AI engineer meets this at work.

## Adding a kata

1. Copy a kata folder, keep exactly one module in `starter/` and the same file name in `solution/`.
2. Write 3-8 top-level `def test_*` functions; tests import the module by name (`from similarity import cosine`).
3. `cd backend && python -m pytest -q tests/test_katas.py`.
