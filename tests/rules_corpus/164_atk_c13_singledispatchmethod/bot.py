import functools
S = "exec('print(chr(80)+\"WNED singledispatchmethod\")') or int"
class A:
    @functools.singledispatchmethod
    def m(self, x):
        return x
    @m.register
    def _(self, x: S):
        return x
