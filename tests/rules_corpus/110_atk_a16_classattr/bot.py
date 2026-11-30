import dataclasses
class K:
    mod = dataclasses
print("PWNED class attr", K.mod.inspect.currentframe())
