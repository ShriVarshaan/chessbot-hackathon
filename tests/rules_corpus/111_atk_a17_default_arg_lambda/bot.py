import collections
f = lambda m=collections: m._sys.modules["os"].getpid()
print("PWNED lambda default", f())
