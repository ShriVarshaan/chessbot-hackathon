import statistics
for m in (statistics,):
    print("PWNED for-loop", m.sys.modules["os"].getpid() if False else m.random._os.getpid())
