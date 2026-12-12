# The `public` branch

`public` is `main` without the parts that only fit one private setup: the login portal, the Play page's
roles (`--play-roles`, `X-Portal-Roles`) and that setup's hosting details on the Raspberry Pi. Everything
else, including the Raspberry Pi services, is the same.

## How it stays up to date

The workflow `.github/workflows/public-branch.yml` runs on every push to `main`:

1. `build.py` exports `main`'s files and leaves out what `rules.toml` and the markers below say.
2. It checks that nothing matching `forbidden` in `rules.toml` is left (for example the word "portal").
3. It runs Black and the test suite on the result.
4. It adds the result to `public` as **one new commit** on top of the last one ("Update from main: ...").

`public` is never merged into and never force-pushed: each commit simply holds the newest result. So it can't
have merge conflicts, however `main` changes. If a step fails, nothing is pushed and `public` stays at the
last good version; the failed run shows why.

On pull requests the workflow only builds and tests, so a change that would break `public` shows up before
it's merged.

Don't commit to `public` directly: the next update would be refused (it no longer follows the last commit of
the workflow). Change `main` instead.

## Leaving something out of `public`

- **A whole file or folder:** add it to `remove` in `rules.toml`.
- **Some lines:** put them between markers, in whatever comment the file uses:

  ```python
  # public-branch: remove-start
  parser.add_argument("--play-roles", ...)
  # public-branch: remove-end
  ```

- **Different lines in `public`:** write them commented out between `public-only` markers. `public` gets them
  without the first `#` or `//`:

  ```
  # public-branch: public-only-start
  # ExecStart=... --host 0.0.0.0 --port 8889 ...
  # public-branch: public-only-end
  ```

The marker lines never reach `public`. To see what `public` will look like:

```
python .github/public-branch/build.py /tmp/public-preview
```

It builds the last commit (`HEAD`), not uncommitted changes.
