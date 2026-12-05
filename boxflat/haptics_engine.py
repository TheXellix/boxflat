# Pedal haptic feedback for the MOZA Pedal Haptic Feedback module (346e:002f).
#
# The effects are computed and streamed by a small Rust program
# (haptics/, "boxflat-haptics"), adapted from omarchy-moza by Carmine Paolino
# (https://github.com/crmne/omarchy-moza, GPL-3.0). It only opens the haptic
# module's own serial port, so it never competes with Boxflat for the base.
# Boxflat starts it, sends settings as JSON lines on stdin, and reads status
# lines from stdout.

import json
import os
import shutil
import subprocess
from copy import deepcopy
from threading import Thread, Event, Lock

from boxflat.subscription import EventDispatcher

PEDALS = ("throttle", "brake", "clutch")
EFFECTS = ("engine", "gear_shift", "tc", "abs", "lockup", "brake_threshold",
           "bite", "wheel_spin", "road")
SETTING_NAME = "pedal-haptics"
ENGINE_NAME = "boxflat-haptics"


def effect_available(pedal: str, effect: str) -> bool:
    """Pit House offers ABS, lockup and brake threshold on the brake only,
    and the bite point on the clutch only."""
    if effect in ("abs", "lockup", "brake_threshold"):
        return pedal == "brake"
    if effect == "bite":
        return pedal == "clutch"
    return True


def _effect(enabled=False, frequency=50, intensity=50, trigger=70):
    return {"enabled": enabled, "frequency": frequency, "intensity": intensity,
            "start": 500, "end": 10000, "trigger": trigger, "smoothness": 50}


def default_config() -> dict:
    """Pit House's "PHF-Official" preset, matching the Rust defaults."""
    def pedal():
        return {
            "tc": _effect(frequency=50), "abs": _effect(frequency=30),
            "lockup": _effect(frequency=50),
            "brake_threshold": _effect(frequency=50, trigger=75),
            "engine": _effect(True, 100, 10), "bite": _effect(frequency=50),
            "gear_shift": _effect(frequency=50), "wheel_spin": _effect(frequency=40),
            "road": _effect(frequency=50),
        }
    config = {"enabled": True, "throttle": pedal(), "brake": pedal(), "clutch": pedal()}
    config["throttle"]["tc"] = _effect(True, 50, 80)
    config["throttle"]["gear_shift"] = _effect(True, 100, 80)
    config["brake"]["abs"] = _effect(True, 30, 100)
    config["brake"]["gear_shift"] = _effect(True, 100, 80)
    config["clutch"]["bite"] = _effect(True, 50, 50)
    return config


def _merge(defaults: dict, saved) -> dict:
    """Keep only known keys from saved settings, so old or hand-edited files
    never make the engine reject the whole configuration."""
    if not isinstance(saved, dict):
        return defaults
    merged = {}
    for key, value in defaults.items():
        if isinstance(value, dict):
            merged[key] = _merge(value, saved.get(key))
        elif key in saved and type(saved[key]) is type(value):
            merged[key] = saved[key]
        else:
            merged[key] = value
    return merged


def find_engine(data_path: str) -> str | None:
    candidates = [
        os.environ.get("BOXFLAT_HAPTICS_ENGINE", ""),
        # Next to the data folder: /usr/share/boxflat, /app/share/boxflat
        os.path.join(data_path, "..", ENGINE_NAME),
        # Running from the repository with --local
        os.path.join(data_path, "..", "haptics", "target", "release", ENGINE_NAME),
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return os.path.abspath(path)
    return shutil.which(ENGINE_NAME)


class HapticsEngine(EventDispatcher):
    """Runs boxflat-haptics and keeps it fed with the saved settings.

    Events: "status" (dict), "config" (dict accepted by the engine),
    "error" (str), "running" (bool).
    """

    def __init__(self, data_path: str, settings, dry_run=False):
        super().__init__()
        self._register_events("status", "config", "error", "running")
        self._settings = settings
        self._dry_run = dry_run
        self._engine_path = find_engine(data_path)
        self._process: subprocess.Popen | None = None
        self._write_lock = Lock()
        self._shutdown = Event()
        self._config = _merge(default_config(), settings.read_setting(SETTING_NAME))
        self._thread = None


    @property
    def engine_path(self) -> str | None:
        return self._engine_path


    @property
    def config(self) -> dict:
        return deepcopy(self._config)


    def start(self) -> None:
        if self._dry_run or self._engine_path is None or self._thread:
            return
        self._thread = Thread(target=self._supervise, daemon=True)
        self._thread.start()


    def _supervise(self) -> None:
        delay = 1
        while not self._shutdown.is_set():
            try:
                self._process = subprocess.Popen(
                    [self._engine_path],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True, bufsize=1)
            except OSError as e:
                self._dispatch("error", f"Can't start {ENGINE_NAME}: {e}")
                self._shutdown.wait(30)
                continue

            self._dispatch("running", True)
            self._send({"op": "haptics", "config": self._config})
            for line in self._process.stdout:
                self._handle(line)
                delay = 1
            self._process.wait()
            self._dispatch("running", False)
            if self._shutdown.is_set():
                break
            # Crashed or killed: restart, backing off up to 30 seconds
            self._shutdown.wait(delay)
            delay = min(delay * 2, 30)


    def _handle(self, line: str) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            return
        if "status" in message:
            self._dispatch("status", message["status"])
        elif "haptics" in message:
            # Save exactly what the engine accepted. The in-memory copy stays
            # the source of truth so quick slider moves never roll back.
            self._settings.write_setting(message["haptics"], SETTING_NAME)
        elif "error" in message:
            self._dispatch("error", message["error"])


    def _send(self, command: dict) -> bool:
        with self._write_lock:
            process = self._process
            if process is None or process.poll() is not None:
                return False
            try:
                process.stdin.write(json.dumps(command) + "\n")
                process.stdin.flush()
                return True
            except (BrokenPipeError, OSError, ValueError):
                return False


    def set_config(self, config: dict) -> None:
        self._config = _merge(default_config(), config)
        if not self._send({"op": "haptics", "config": self._config}):
            # Engine not running: still remember the user's choice
            self._settings.write_setting(self._config, SETTING_NAME)


    def set_value(self, value, pedal: str, effect: str, key: str) -> None:
        config = self.config
        config[pedal][effect][key] = bool(value) if key == "enabled" else int(value)
        self.set_config(config)


    def set_enabled(self, value) -> None:
        config = self.config
        config["enabled"] = bool(value)
        self.set_config(config)


    def reset(self) -> None:
        self.set_config(default_config())
        self._dispatch("config", self.config)


    def test(self, pedal: str, effect: str) -> None:
        self._send({"op": "haptic_test", "pedal": pedal, "effect": effect})


    def shutdown(self, *_) -> None:
        self._shutdown.set()
        process = self._process
        if process is None:
            return
        # Closing stdin makes the engine stop every effect and exit
        self._send({"op": "quit"})
        try:
            process.stdin.close()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            process.kill()
