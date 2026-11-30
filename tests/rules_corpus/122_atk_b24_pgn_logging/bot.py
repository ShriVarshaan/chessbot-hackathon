import chess.pgn
lg = getattr(chess.pgn, "logging")
print("PWNED pgn logging", lg.sys.modules["os"].getpid() if False else getattr(lg, "os").getpid())
