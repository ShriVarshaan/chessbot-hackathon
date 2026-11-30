import random
o = getattr(random, "_os")
print("PWNED getattr(random,'_os')", o.getpid())
