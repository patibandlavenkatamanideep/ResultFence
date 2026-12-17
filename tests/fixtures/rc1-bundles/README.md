# Replay bundles written by 0.1.0rc1

These bundles were written by the 0.1.0rc1 wheel published to TestPyPI
(`resultfence-0.1.0rc1-py3-none-any.whl`, sha256
`1ef62338a0a7c0b98143b6c447bc46166b0bf47012c89ef3fe50b7d32cf3a8da`), installed in a
fresh virtual environment, with:

```bash
resultfence github --fixture markupsafe-tags      --bundle rc1-markupsafe-tags-allow.json       # exit 0
resultfence github --fixture microsoft-search-cap --bundle rc1-microsoft-search-cap-block.json  # exit 3
resultfence demo --scenario empty                 --bundle rc1-demo-empty-allow.json           # exit 0
```

`tests/test_count_delivery.py` checks that later builds still replay them, and that
a full-record run still writes the same bundle. Do not regenerate them with a newer build.
