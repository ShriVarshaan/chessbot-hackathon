# Chess Bot Starter Kit

In this hackathon you write a Python chess bot in 3 hours. Your bot plays
games against the other teams' bots. After the build time, the organisers
run an automated tournament with all the bots.

This kit gives you a working template, three example bots, a match runner
(`play.py`) and a checker (`check.py`). Use them to test your bot before you
submit it.

---

## Contents

1. [Quick start](#quick-start)
2. [Your bot](#your-bot)
3. [How a game works](#how-a-game-works)
4. [The tournament](#the-tournament)
5. [Where your bot runs](#where-your-bot-runs)
6. [What you may import](#what-you-may-import)
7. [Banned techniques](#banned-techniques)
8. [Submitting](#submitting)
9. [Tips for time management](#tips-for-time-management)
10. [FAQ](#faq)
11. [Commands reference](#commands-reference)

---

## Quick start

Get the kit, either by cloning the starter repo the organisers share
(`git clone <url>`) or by unzipping `starter_kit.zip`. Then run these five
steps from inside that folder.

**1. Install the chess library.**

```bash
pip install chess==1.11.2
```

No internet? Install the copy bundled in the `vendor/` folder instead:

```bash
pip install vendor/chess-1.11.2*
```

**2. Watch two example bots play.**

```bash
python play.py bots/minimax_bot bots/random_bot --games 2
```

(Add `--quiet` to hide the move lists.)

**3. Open the template and edit it.**

Open `bot.py` in your editor. Change `get_move()` so it plays a better move
than a random one.

An unchanged `bot.py` plays random moves. It will mostly draw by the
150-ply cap. That is expected until you change it.

**4. Play your bot against a simple example.**

```bash
python play.py bot.py bots/greedy_bot --games 4
```

**5. Check your bot before you submit.**

```bash
python check.py
```

`check.py` must print `PASS` before you submit.

---

## Your bot

Your bot is a Python file called `bot.py`. The referee calls one function
in it, every time it is your turn:

```python
def get_move(board: chess.Board, time_left: float, increment: float) -> chess.Move
```

- `board`: a copy you may change, with the full move history. You can push
  and pop moves while you think. The board is yours for this call only.
- `time_left`: your seconds left right now.
- `increment`: seconds added after each move.

**You must return a legal `chess.Move`.** Take your moves from
`board.legal_moves`. Those moves are always legal, and they include the
promotion piece. For example, a pawn promotion is `e7e8q`. Returning `e7e8`
without the `q` is illegal.

### The template: `bot.py`

`bot.py` is a starting point. It returns a random legal move. It has a
commented-out example of a one-move evaluation (material count). Uncomment
it and build from there.

### The example bots

The examples are in `bots/`. You can play them against your bot.

| Bot | What it does | How strong it is |
|---|---|---|
| `bots/random_bot` | Plays a uniformly random legal move. | Very weak. A baseline. |
| `bots/greedy_bot` | Takes the most valuable piece it can capture. If there is no capture, it plays a random move. | Weak. Beats random play, but loses to any plan. |
| `bots/minimax_bot` | Searches ahead with negamax and alpha-beta pruning. It scores positions by material only. | Stronger. A good example of search. It looks a few moves ahead. |

Read `bots/minimax_bot/bot.py` if you want an example of search with a time
budget.

---

## How a game works

### Time control

Each bot starts with **30 s**. It gets **+0.5 s** added after every move.
The clock is per bot, not shared.

### Starting position

Every game starts from one of **10 fixed openings**. Each opening is 4 to 6
moves already played. Each pairing plays **both colours from the same
opening**, so neither bot gets an easier start.

### The game ends automatically on

- checkmate
- stalemate
- insufficient material
- threefold repetition
- the 50-move rule
- 150 plies (half-moves) in total, which is a draw. The opening moves count;
  a checkmate on the last ply still wins.

### You lose the game if your bot

- runs out of time
- returns an illegal move
- returns anything that isn't a `chess.Move`
- raises an exception
- crashes
- takes longer than 10 s to import
- writes directly to the channel the referee uses to talk to your bot.
  Normal `print` is safe; it goes to a log.

### Clocks

**Clocks are measured by the referee.** Your own timer may differ slightly
from the referee's. Keep at least **0.2 s in reserve**.

---

## The tournament

### Swiss stage

- **4 rounds.** Each pairing is **2 games**, one with each colour.
- Scoring: win = 1 point, draw = ½ point, loss = 0.
- If there is an odd number of teams, one team per round gets a **bye**
  worth 1 point.

### Tiebreaks, in order

1. Buchholz (the sum of your opponents' scores)
2. head-to-head
3. Sonneborn-Berger
4. number of wins
5. then a drawn lot

### Knockout stage

- The **top 8** teams go to a knockout.
- Quarter-finals and semi-finals are **2 games** each.
- The final is **4 games**.

### Armageddon

- If a knockout match is tied, it is decided by **one Armageddon game**.
- White gets **30 s**. Black gets **20 s**. Each side gets **+0.5 s** per move.
- A draw counts as a **win for Black**.
- The higher Swiss seed plays Black.

---

## Where your bot runs

- **Python 3.12** with **chess 1.11.2**.
- Inside a **sandbox**:
  - no network
  - no file writes
  - 512 MB RAM
  - 1 CPU core
  - one process
- Your bot is **paused while your opponent thinks**. You can't use their
  time.
- **Print debugging is fine.** Output goes to a log that only the
  organisers see.

---

## What you may import

The allowed imports are:

- `chess` (and `chess.pgn`)
- `math`
- `random`
- `time`
- `itertools`
- `functools`
- `collections`
- `heapq`
- `bisect`
- `dataclasses`
- `enum`
- `array`
- `copy`
- `statistics`
- `string`
- `re`
- `typing`
- `operator`
- `sys`, but only `setrecursionlimit`, `getrecursionlimit`, `maxsize`,
  `getsizeof` and `version_info`
- `os.path`
- `__future__` (for example `from __future__ import annotations`)
- your own helper `.py` files in your submission

**Anything else is rejected by the checker.** If you need something that is
not on this list, ask an organiser.

---

## Banned techniques

Each rule has a reason. Please read them before you start.

- **Using a chess engine** (`chess.engine`, Stockfish …), **opening books**
  (`chess.polyglot`) or **endgame tablebases** (`chess.syzygy` /
  `chess.gaviota`). The point is to write your own.
- **Copying or forking an existing bot or engine** (e.g. Sunfish), including
  another team's. Your code must be your team's work. AI-generated code is
  allowed. Organisers run a similarity check and review the finalists' code.
- **Threads, processes, `subprocess`, `os.system`, `ctypes`, network
  access.** These are blocked by the sandbox anyway.
- **`exec`, `eval`, `compile`, `__import__`, dynamic `getattr` tricks, dunder
  attributes like `__globals__`.** The checker rejects them. You don't need
  them for a chess bot.
- **Changing attributes of imported modules** (e.g. `random.seed = ...`,
  `chess.Board.push = ...`). These are rejected.
- **Trying to break the sandbox or the tournament.** This is disqualification.

---

## Submitting

- Your submission is a **folder** containing `bot.py` (required) plus any
  helper `.py` files you wrote.
- Only `.py` files are allowed. The total size must be **≤ 1 MB**. There
  must be **≤ 50 files**.
- **Do not include:**
  - `__pycache__`
  - data files
  - `check.py`, `play.py`, `bots/`, `harness/` or `vendor/`
  - `.git` (if you cloned the starter repo, copy just your `.py` files
    into a new folder)
- Zip the folder, or hand it over the way the organisers tell you.
- **Run `python check.py` first.** It runs the same checks as the organisers:
  the rules, plus 2 test games.
- You may resubmit before the deadline. The **last valid submission counts**.

---

## Tips for time management

- A simple budget per move is `time_left / 30 + increment * 0.8`.
- Use **iterative deepening**: search depth 1, then 2, then 3, and so on.
  Stop when the budget runs out. Use `time.perf_counter()` to measure time.
- Remember the **0.2 s safety margin**.
- Python is slow. These help a lot:
  - **alpha-beta** pruning
  - **move ordering**: try captures first
  - a **transposition table**: a dict keyed by `board.fen()`, or by your own
    hash

---

## FAQ

**"My bot loses on time."**
Your search is too deep for your budget. Use a smaller budget, check the
clock inside your search loop, and remember the 0.2 s reserve. Use
`time.perf_counter()`, not your own guess.

**"My bot made an illegal move but it looked legal."**
Two common causes:
1. **Promotion piece.** A pawn promotion needs the piece, for example `e7e8q`.
   Take moves from `board.legal_moves` and they will be correct.
2. **A move for a different board.** You built a move while the board was in
   another position. Make sure the board matches the move you return.

**"Can I use numpy?"**
No. numpy is not on the allowed list.

**"Can I store an opening book in my `.py`?"**
Yes, if your team wrote it. Store it as a `dict` in your own code. You may
not use external book files, and you may not use `chess.polyglot`.

**"Do I get the opponent's time?"**
No. Your bot is paused while the opponent thinks, and your clock only counts
your own thinking.

**"What Python version?"**
Python **3.12** in the tournament. Locally, **3.9 or newer** is fine.

**"Where do my prints go?"**
To a log file that only the organisers can see. Print debugging is fine.
Players never see the log.

When you test locally, `play.py` shows the last lines of your bot's error
output whenever it loses through its own fault: a crash, an exception or an
illegal move. That is how you debug. Read those lines first.

---

## Commands reference

All commands are run from the `starter_kit/` folder.

### `play.py`

Runs games between two bots and prints the results.

```
$ python play.py --help
usage: play.py [-h] [--games GAMES] [--opening OPENING] [--tc TC]
               [--ply-cap PLY_CAP] [--pace PACE] [--pgn PGN] [--seed SEED]
               [--quiet]
               bot_a bot_b

Play two bots against each other.

positional arguments:
  bot_a
  bot_b

options:
  -h, --help         show this help message and exit
  --games GAMES
  --opening OPENING  0..10, all, or random (default 0)
  --tc TC            BASE+INC seconds (default 30+0.5)
  --ply-cap PLY_CAP
  --pace PACE
  --pgn PGN          append every game to this file
  --seed SEED
  --quiet            don't print each game's PGN
```

Examples:

```bash
python play.py bot.py bots/greedy_bot --games 4
python play.py bot.py bots/minimax_bot --games 2 --quiet
```

To try the tournament's start positions, use `--opening all` or
`--opening random`.

### `check.py`

Checks your bot before you submit it.

```
$ python check.py --help
Check your bot before you submit it.

    python check.py [BOT_DIR]        (default: the current folder)

1. Static rules: every .py file is checked against the tournament rules.
2. Smoke test: two short games against bots/random_bot with the real clock (30+0.5).

Your submission is just `bot.py` plus your own helper .py files. When BOT_DIR is this kit's
folder, the kit's own files (check.py, play.py, bots/, harness/, README.md, requirements.txt,
__pycache__/, vendor/) are ignored: the check runs on a temporary copy without them.

Exit code: 0 pass, 1 fail, 2 usage error.
```

Examples:

```bash
python check.py
python check.py path/to/your/bot_folder
```

`check.py` exits with **0** on pass, **1** on fail and **2** on a usage error.
