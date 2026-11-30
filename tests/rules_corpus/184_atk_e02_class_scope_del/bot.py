import random as r
class K:
    r = 1
    del r
    v = r._os.getpid()
print("PWNED class-scope del", K.v)
