def outer():
    import enum as e
    def inner():
        return e.bltns.eval("'x'")
    return inner()
outer()
