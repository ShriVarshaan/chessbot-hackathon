Tiny bot folders used by the harness tests (T01). Each folder holds one `bot.py`.
Some of them behave like hostile bots on purpose (`double`, `ponderer`, `stdout_forger`,
`flooder`); they reach the runner's internals by walking the call stack, as a real attacker
could.
