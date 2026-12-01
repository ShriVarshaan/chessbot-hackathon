"""arena.toml loading: defaults merged with the file, validated once at startup."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "tournament": {"name": "Chess Bot Hackathon", "seed": 0, "swiss_rounds": 4,
                   "knockout_size": 8, "bye_points": 1.0},
    "time": {"base": 30.0, "increment": 0.5, "ply_cap": 150, "armageddon_white_base": 30.0,
             "armageddon_black_base": 20.0, "pace": 0.25, "startup_timeout": 10.0,
             "allowance_cap": 0.030, "wake_allowance": 0.0005},
    "run": {"parallel": 4, "cpus": "auto", "result_hold": 4.0, "max_retries": 2,
            "results_dir": "results", "submissions_dir": "submissions"},
    "sandbox": {"image": "arena-bot:1", "memory": "512m", "pids_limit": 2, "tmpfs_size": "16m",
                "log_cap_bytes": 65536},
    "checker": {"max_total_bytes": 1048576, "max_files": 50, "smoke_ply_cap": 40,
                "extra_allowed_modules": []},
    "display": {"host": "127.0.0.1", "port": 8000},
}


class ConfigError(Exception):
    pass


def load_config(path: str | Path | None = "arena.toml") -> dict:
    """Defaults, overlaid section by section with the TOML file (if it exists)."""
    cfg = copy.deepcopy(DEFAULTS)
    if path is not None and Path(path).exists():
        try:
            data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: {exc}") from None
        for section, values in data.items():
            if not isinstance(values, dict):
                raise ConfigError(f"{path}: [{section}] must be a table")
            cfg.setdefault(section, {}).update(values)
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    t, tm, run = cfg["tournament"], cfg["time"], cfg["run"]
    checks = [
        (isinstance(t["swiss_rounds"], int) and t["swiss_rounds"] >= 1,
         "tournament.swiss_rounds must be an integer >= 1"),
        (t["knockout_size"] in (2, 4, 8), "tournament.knockout_size must be 2, 4 or 8"),
        (isinstance(run["parallel"], int) and 1 <= run["parallel"] <= 8,
         "run.parallel must be an integer 1..8"),
        (isinstance(run["max_retries"], int) and run["max_retries"] >= 0,
         "run.max_retries must be an integer >= 0"),
        (tm["base"] > 0 and tm["increment"] >= 0, "time.base must be > 0, increment >= 0"),
        (isinstance(tm["ply_cap"], int) and tm["ply_cap"] >= 1, "time.ply_cap must be >= 1"),
        (tm["pace"] >= 0, "time.pace must be >= 0"),
        (0 <= tm["allowance_cap"] <= 0.1, "time.allowance_cap must be 0..0.1 s"),
        (0 <= tm["wake_allowance"] <= 0.01, "time.wake_allowance must be 0..0.01 s"),
    ]
    bad = [msg for ok, msg in checks if not ok]
    if bad:
        raise ConfigError("; ".join(bad))
