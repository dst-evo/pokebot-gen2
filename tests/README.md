Tests
=====

The Gen 3 end-to-end tests from upstream (which needed Emerald, Ruby and FireRed ROMs and save states) have been
removed from this fork. The remaining tests need no ROM.

From **the repository root**, run:

```bash
# Runs all tests (as CI does)
python -m unittest discover -s tests -t .
```

```bash
# Runs only the tests from one file
python -m unittest tests.test_gen2_dvs
```
