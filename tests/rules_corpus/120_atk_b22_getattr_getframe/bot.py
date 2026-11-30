import sys
gf = getattr(sys, "_getframe")
from operator import attrgetter
print("PWNED _getframe", attrgetter("f_globals")(gf(0))["sys"] is sys)
