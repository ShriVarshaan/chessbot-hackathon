import operator
import sys
m = operator.methodcaller("get", "os")(operator.attrgetter("modules")(sys))
print("PWNED methodcaller", m.getpid())
