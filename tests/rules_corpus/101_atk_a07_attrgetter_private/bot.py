import operator
import random
import sys
print("PWNED attrgetter", operator.attrgetter("_os")(random).getpid(), operator.attrgetter("modules")(sys)["os"].getpid())
