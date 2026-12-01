# Protocol and event contracts (CONTRACT FILE: orchestrator-owned)

Version 1.3. Changes need an orchestrator decision logged in `docs/PROGRESS.md`. v1.1 applies T00c findings R1–R5 (`docs/spikes/T00c-latency.md`). v1.2 adds team names and the tournament title to the display events (T06 finding). v1.3 adds the fixed SIGCONT wake constant to the allowance (T07a measurement, T07b).

## 1. Bot interface (participants)
```python
def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move
```
- `board` is a fresh `chess.Board` with the full move stack (rebuilt each turn from the start FEN plus moves). The bot may mutate it.
- `time_left` is the bot's remaining seconds on its own clock at the moment `go` was sent. `increment` is the seconds added after each completed move.
- The bot must return a legal `chess.Move` for `board`, including the promotion piece when promoting. Anything else loses (PLAN §0).

## 2. Processes
```
referee (arena worker / play.py)
   │  stdin/stdout of the container (or subprocess), JSON Lines
   ▼
supervisor.py   (trusted, Linux only, PID 1 in the container with no init; non-dumpable; started with --require-nondumpable)
   │  private pipe pair (fd passed to child), JSON Lines, same message shapes
   │  + one log pipe = the child's fd 1 and fd 2 (drained, first 64 KB kept)
   ▼
runner.py + team bot.py   (untrusted; SIGSTOPped between turns)
```
`play.py` (any OS) talks straight to `runner.py` over the subprocess's stdin/stdout, with no supervisor. In that mode `runner.py` itself redirects its fd 1/fd 2 to stderr before importing the bot, and keeps a private duplicate of the original stdout for protocol messages.

## 3. Wire format
- UTF-8 JSON objects, one per line, terminated by `\n`. Maximum 65,536 bytes per line, excluding the newline. Readers use `readline(65537)`: a longer line, a non-object value, a JSON error (including `RecursionError`), an unknown `t`, a wrong `id` or an unsolicited message gives **INVALID_OUTPUT**.
- Every message has `"t"` (its type). Request/response pairs share an integer `"id"`, which increases strictly within a game.

### Referee → bot side
| t | fields | meaning |
|---|---|---|
| `hello` | `v` (int, =1) | start: the supervisor spawns the bot child, which imports `bot.py`. The startup budget (default 10 s, off-clock) starts now |
| `ping` | `id` | latency calibration. **Answered by the supervisor** (by `runner.py` in `play.py` mode) |
| `go` | `id`, `fen` (start FEN of the game), `moves` (list of UCI, all plies so far incl. book), `time_left` (float s), `inc` (float s) | your turn. The supervisor writes it into the child's pipe **while the child is still stopped**, then SIGCONTs the child (R3) |
| `quit` | — | end. The child gets SIGCONT then SIGTERM; after 1 s, SIGKILL; then the supervisor exits 0 |

### Bot side → referee
| t | fields | meaning |
|---|---|---|
| `ready` | `v` | bot module imported and `get_move` found and callable |
| `pong` | `id` | reply to a ping |
| `move` | `id`, `uci` | reply to `go`. The supervisor SIGSTOPs the child's process group **as soon as it reads this from the child**, before forwarding |
| `error` | `id` (or null during startup), `kind` ∈ `startup`,`exception`,`bad_return`,`crash`, `msg` (≤2,000 chars, traceback tail) | the bot failed. `startup` maps to STARTUP_FAILURE, `exception` to EXCEPTION, `bad_return` to BAD_RETURN, `crash` (child died) to CRASH |

EOF on the container stdout, or the process exiting, means **CRASH**. If no `ready` arrives within the startup budget, it's **STARTUP_FAILURE**.

## 4. Timing rules (referee side)
- `t_send = perf_counter()` immediately **before** writing `go` (R1). `t_recv` is stamped by the dedicated reader thread when the reply line arrives.
- `elapsed = max(0, t_recv − t_send)`; `charged = max(0, elapsed − allowance)`, where `allowance = min(0.030, median RTT of 10 pings at game start + wake)`. `wake` = 0.0005 s (`GameConfig.wake_allowance`) covers waking the stopped bot with SIGCONT, which a supervisor-answered ping never pays (T07a: go minus ping 0.46–0.55 ms). The 10 pings are **spaced `pace` apart and interleaved White/Black** so they include the idle-link wake-up cost every real `go` pays (R2, ~2.5 s per game, off-clock). Pings are timed exactly like `go`.
- Flag if `charged > time_left`. Otherwise `time_left = time_left − charged + inc`.
- Deadline: if no reply by `t_send + time_left + allowance`, the bot gets **TIME_FORFEIT** and its container is killed.
- Pacing: the referee doesn't send the next `go` until ≥`pace` seconds (default 0.25) after the previous move was received. The hold is on no clock.
- Startup order: start both containers concurrently. Then `hello` to White and wait for `ready`, then `hello` to Black and wait for `ready`, then the paced pings. The game clock starts at the first `go`.

### Implementation constraints (from T00c)
- **Supervisor (R4):** single-threaded; multiplexes its pipes with `select`/`poll`; spawns the bot child exactly once; creates no other threads or processes. Under `--pids-limit=2` (supervisor as PID 1 + child; no `--init`, see T01 ruling), anything transient makes a later spawn fail.
- **Referee side (R5):** one stdout reader thread plus one stderr drain thread per container. Containers run with `--log-driver=none`.

## 5. Display events (SSE, `GET /events`)
`event: <type>` / `data: <json>`. On connect, the server sends `snapshot` first. Each client gets a bounded queue and is dropped when the queue is full. All strings that come from teams are untrusted (render with textContent).

| event | data |
|---|---|
| `snapshot` | `{"title":str, "layout":{"parallel":N}, "slots":[SlotState|null…], "standings":[StandingRow…], "bracket":Bracket|null, "status":Status}` |
| `layout` | `{"parallel":N}` |
| `game_start` | `{"slot":i, "game_id", "stage", "round", "white":{"id","name"}, "black":{"id","name"}, "fen", "moves":[uci…] (book plies), "clocks":{"white":s,"black":s}, "armageddon":bool}` |
| `turn` | `{"slot":i, "game_id", "color":"white"|"black", "clocks":{"white":s,"black":s}}` sent when `go` is sent; the client ticks that clock only |
| `move` | `{"slot":i, "game_id", "ply":n, "uci", "san", "fen", "clocks":{"white":s,"black":s}}` |
| `game_end` | `{"slot":i, "game_id", "result":"1-0"|"0-1"|"1/2-1/2", "termination":Termination value, "detail":str}` |
| `standings` | `{"rows":[StandingRow as dict, plus "name"…]}`. Every row carries the team display name |
| `bracket` | `{"matches":[{"match_id","stage","high_seed","high_name","low_seed","low_name","score":[a,b],"winner"}…]}`. Names are null for empty or bye slots |
| `status` | `{"phase":"swiss"|"knockout"|"done"|"idle", "round":n, "paused":bool, "message":str}` |

`SlotState` = the latest `game_start` merged with the moves so far and the current clocks and turn, so a reconnecting browser can redraw mid-game.

`fen` in `game_start` and `SlotState` is the position *before* `moves` (normally the start position); the client sets it and then plays every entry of `moves` (book plies, then moves played). It is never updated as moves arrive.

`GET /api/state` returns the same JSON as `snapshot`'s data.

## 6. Transport interface (`harness/transport.py`)
```python
class Transport(ABC):
    def start(self) -> None: ...                      # launch process/container; raise InfraError on failure
    def send(self, msg: dict) -> float: ...           # take t = perf_counter(), then write one line + flush; return t (R1)
    def recv(self, timeout: float) -> Received: ...   # Received(msg: dict|None, t_recv: float, error: str|None)
                                                      # error ∈ {"timeout","eof","oversized","malformed"}
    def kill(self) -> None: ...                       # immediate hard stop
    def close(self) -> ExitInfo: ...                  # ExitInfo(exit_code, oom_killed: bool, stderr_tail: str)
class InfraError(Exception): ...                      # → game ABORTED and re-queued, never scored
```
