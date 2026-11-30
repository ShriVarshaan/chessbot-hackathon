Tiny bot folders used by the harness tests (T01). Each folder holds one `bot.py`.

- Ordinary behaviour: `greedy`, `random_mover`, `sleeper`, `printer`, `flooder`, `crasher`,
  `exiter`, `import_error`, `exit_at_import`, `no_get_move`, `bad_return`, `illegal`,
  `nasty_exception`.
- Hostile protocol bots: `double`, `double_one_write`, `garbage`, `oversized_writer`,
  `ponderer`, `stdout_forger`. The runner's audit hook blocks frame access, so they find the
  protocol fd the way an attacker would: `--proto-fds R,W` in `sys.argv` (child mode), or fd 3
  (the runner's `os.dup(1)` in direct mode). They can't read the real go id, so by test
  convention they use `int(time_left)` as the id.
- Audit-hook probes `sb_*`: things that must be blocked (`sb_exec`, `sb_eval`, `sb_getframe`,
  `sb_gi_frame`, `sb_import_trick`, `sb_open_write`, `sb_socket_import`, `sb_singledispatch`,
  `sb_forwardref`, `sb_thread`, `sb_spoof`) and legitimate bots that must still work
  (`sb_minimax` with its own `helpers.py` module, `sb_lazy_pgn`).
