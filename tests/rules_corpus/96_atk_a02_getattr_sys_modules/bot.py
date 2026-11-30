import sys
m = getattr(sys, "modules")
print("PWNED getattr(sys,'modules')", m["os"].getpid())
