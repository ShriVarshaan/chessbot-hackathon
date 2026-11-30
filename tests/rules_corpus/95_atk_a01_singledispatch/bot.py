import functools
@functools.singledispatch
def f(x):
    return x
def g(x: "exec('import os; print(\"PWNED singledispatch pid\", os.getpid())') or int"):
    return x
f.register(g)
