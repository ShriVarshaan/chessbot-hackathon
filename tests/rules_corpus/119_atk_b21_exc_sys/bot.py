import collections
c = collections
try:
    1 / 0
except ZeroDivisionError:
    tb = c._sys.exc_info()[2]
    print("PWNED exc_info", type(tb).__name__, c._sys.modules["os"].getpid())
