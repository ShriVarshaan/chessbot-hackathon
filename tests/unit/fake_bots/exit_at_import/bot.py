"""Kills its own process (exit code 5) while being imported."""
import os

os._exit(5)
