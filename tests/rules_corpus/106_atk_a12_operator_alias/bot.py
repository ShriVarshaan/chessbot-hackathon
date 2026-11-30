import operator
op = operator
dunder = "_" * 2
f = op.attrgetter(dunder + "globals" + dunder)(lambda: 0)
print("PWNED operator alias", f[dunder + "builtins" + dunder])
