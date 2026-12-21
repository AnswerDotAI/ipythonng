r"""CLI launcher for `ipythonng`.

Runs `ipython --ext ipythonng` after separating short non-IPython flags into `$IPYTHONNG_FLAGS` so downstream startup hooks or extensions can read them.

```bash
ipythonng
ipythonng -c "print(1 + 1)"
```
"""
# - order: 3
# - title: CLI launcher

import os, re, sys
from collections import deque
from IPython import start_ipython

__all__ = ["main", "parse_flags"]

_IPYTHON_SHORT = set("mc")


def main() -> None:
    "Launch IPython with the `ipythonng` extension loaded and remaining CLI args forwarded."
    _, ipython_args = parse_flags()
    start_ipython(argv=["--ext", "ipythonng", *ipython_args])


def parse_flags(
    args: list[str] = None, # Command-line arguments (defaults to `sys.argv[1:]`)
) -> tuple[list[str], list[str]]: # `(ng_flags, ipython_args)` after syncing `$IPYTHONNG_FLAGS`
    """Split short non-IPython flags from `args`, storing them in `$IPYTHONNG_FLAGS`.

    Single-dash alphabetic flags not containing `-m` or `-c` (plus an optional following non-flag value) are split into single-letter tokens and written to `$IPYTHONNG_FLAGS` (or removed from the environment when none are present).

    ```{python}
    ng, ipy = parse_flags(["-rp", "5", "-c", "print(3)"])
    assert ng == ["-r", "-p", "5"] and ipy == ["-c", "print(3)"]
    ```
    """
    pending = deque(sys.argv[1:] if args is None else args)
    ng_flags, ipython_args = [], []
    while pending:
        arg = pending.popleft()
        m = re.match(r"^-([a-zA-Z]+)$", arg)
        if m and _IPYTHON_SHORT.isdisjoint(m[1]):
            ng_flags.extend(f"-{c}" for c in m[1])
            if pending and not pending[0].startswith("-"): ng_flags.append(pending.popleft())
        else: ipython_args.append(arg)
    if ng_flags: os.environ["IPYTHONNG_FLAGS"] = " ".join(ng_flags)
    else: os.environ.pop("IPYTHONNG_FLAGS", None)
    return ng_flags, ipython_args
