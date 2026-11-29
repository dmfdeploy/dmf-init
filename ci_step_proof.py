"""Shows that the breach step in CI fails. A later commit in this PR removes this file."""
# ruff: noqa: C901, PLR0912, PLR0913


def f(a, b, c, d, e, g):
    n = 0
    if a:
        n += 1
    if b:
        n += 1
    if c:
        n += 1
    if d:
        n += 1
    if e:
        n += 1
    if g:
        n += 1
    if a:
        n += 1
    if b:
        n += 1
    if c:
        n += 1
    if d:
        n += 1
    if e:
        n += 1
    if g:
        n += 1
    if a:
        n += 1
    return n
