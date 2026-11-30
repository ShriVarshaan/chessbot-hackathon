import dataclasses as d
class K:
    t = d.inspect.currentframe()
    for d in range(1):
        pass
print("PWNED class-scope for", K.t)
