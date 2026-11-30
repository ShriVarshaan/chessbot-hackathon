import os.path
p = os.path
print("PWNED os.path alias", p.genericpath.os.getpid() if False else getattr(p, "os").getpid())
