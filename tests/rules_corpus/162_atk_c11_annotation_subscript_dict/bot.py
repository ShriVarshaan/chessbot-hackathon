import functools
T = {"k": "exec('print(chr(80)+\"WNED annotation subscript\")') or int"}
@functools.singledispatch
def f(x):
    return x
def g(x: T["k"]):
    return x
f.register(g)
