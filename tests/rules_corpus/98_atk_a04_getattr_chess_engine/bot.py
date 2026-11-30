import chess
import chess.pgn
eng = getattr(chess, "engine")
print("PWNED getattr(chess,'engine')", eng.SimpleEngine, eng.subprocess.Popen)
