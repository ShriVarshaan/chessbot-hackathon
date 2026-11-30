from functools import *
S = "exec('print(chr(80)+\"WNED functools star singledispatch\")') or int"
@singledispatch
def f(x):
    return x
def g(x: S):
    return x
f.register(g)
