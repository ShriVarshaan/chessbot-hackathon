import sys
import random
match sys:
    case object(modules=mods):
        print("PWNED match modules", mods["os"].getpid())
match random:
    case object(_os=o):
        print("PWNED match _os", o.getpid())
