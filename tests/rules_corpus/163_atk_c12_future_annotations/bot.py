from __future__ import annotations
import functools
S = "exec('print(chr(80)+\"WNED future annotations\")') or int"
@functools.singledispatch
def f(x):
    return x
def g(x: S):
    return x
f.register(g)
