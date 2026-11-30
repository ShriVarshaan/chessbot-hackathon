import functools
S = "exec('import os; print(\"PWNED annotation-variable\", os.getpid())') or int"
@functools.singledispatch
def f(x):
    return x
def g(x: S):
    return x
f.register(g)
