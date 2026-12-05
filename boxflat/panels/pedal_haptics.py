# Pedal vibration settings for the MOZA Pedal Haptic Feedback module.
# Effects, timings and defaults follow omarchy-moza's Pit House captures:
# https://github.com/crmne/omarchy-moza/blob/main/docs/Pedal-haptics.md

from gi.repository import GLib
from boxflat.panels.settings_panel import SettingsPanel
from boxflat.widgets import *
from boxflat.haptics_engine import HapticsEngine, PEDALS, EFFECTS, effect_available

EFFECT_INFO = {
    "engine": ("Engine", "Vibration follows the engine RPM"),
    "gear_shift": ("Gear shift", "A short kick on every gear change"),
    "tc": ("Traction control", "While the car's TC intervenes"),
    "abs": ("ABS", "While the car's ABS intervenes"),
    "lockup": ("Wheel lockup", "A wheel locks under braking"),
    "brake_threshold": ("Brake threshold", "Brake travel passes the trigger point"),
    "bite": ("Clutch bite point", "Clutch travel is near the bite point"),
    "wheel_spin": ("Wheel spin", "A wheel spins under throttle"),
    "road": ("Road texture", "Bumps from the suspension"),
}

GAMES = ("Automobilista 2 / Project CARS 2 (UDP 5606), Assetto Corsa with the CSP "
         "companion (9997), BeamNG OutGauge (4444), Forza Data Out (9999), "
         "DiRT / F1 (20777, engine only), Wreckfest 2 (23123, engine only)")


class PedalHapticsSettings(SettingsPanel):
    def __init__(self, button_callback, engine: HapticsEngine, description_handler=None):
        self._engine = engine
        self._rows: dict[tuple, BoxflatRow] = {}
        self._status_row = None
        self._game_row = None
        self._enabled_row = None
        self._last_status = None
        super().__init__("Pedal Vibration", button_callback, description_handler=description_handler)
        engine.subscribe("status", self._on_status)
        engine.subscribe("error", self._on_error)
        engine.subscribe("running", self._on_running)


    def prepare_ui(self):
        self.add_view_stack()
        self.add_preferences_page("Module", "preferences-system-symbolic")

        self.add_preferences_group("Pedal Haptic Feedback module")
        self._status_row = BoxflatLabelRow("Status")
        self._add_row(self._status_row)
        if self._engine.engine_path is None:
            self._status_row.set_label("Engine not installed")
            self._status_row.set_subtitle("Build it with: cd haptics && cargo build --release")
        else:
            self._status_row.set_label("Starting...")

        self._game_row = BoxflatLabelRow("Game telemetry", value="None")
        self._add_row(self._game_row)

        self._enabled_row = BoxflatSwitchRow("Pedal vibration", "Master switch for every effect")
        self._add_row(self._enabled_row)
        self._enabled_row.set_value(int(self._engine.config["enabled"]))
        self._enabled_row.subscribe(self._engine.set_enabled)

        self._add_row(BoxflatButtonRow("Restore defaults", "Reset",
            subtitle="Pit House's PHF-Official preset"))
        self._current_row.subscribe(lambda *_: self._reset())

        self.add_preferences_group("Supported games")
        self._add_row(BoxflatLabelRow("Listening for", GAMES))

        config = self._engine.config
        for pedal in PEDALS:
            self.add_preferences_page(pedal.title(), "preferences-system-symbolic")
            for effect in EFFECTS:
                if not effect_available(pedal, effect):
                    continue
                self._add_effect(pedal, effect, config[pedal][effect])


    def _add_effect(self, pedal: str, effect: str, values: dict):
        title, subtitle = EFFECT_INFO[effect]
        self.add_preferences_group(title)

        row = BoxflatSwitchRow("Enabled", subtitle)
        self._bind(row, pedal, effect, "enabled", values)

        if effect != "road":
            # Road texture sends a suspension position instead of a frequency
            label = "Top frequency" if effect == "engine" else "Frequency"
            row = BoxflatSliderRow(label, 10, 100, suffix=" Hz")
            row.add_marks(25, 50, 75)
            self._bind(row, pedal, effect, "frequency", values)

        row = BoxflatSliderRow("Intensity", 0, 100, suffix="%")
        row.add_marks(25, 50, 75)
        self._bind(row, pedal, effect, "intensity", values)

        if effect == "engine":
            row = BoxflatSliderRow("RPM start", 0, 20000, increment=100)
            self._bind(row, pedal, effect, "start", values)
            row = BoxflatSliderRow("RPM end", 100, 30000, increment=100)
            self._bind(row, pedal, effect, "end", values)

        if effect in ("brake_threshold", "bite"):
            row = BoxflatSliderRow("Trigger", 0, 100, suffix="%")
            row.add_marks(25, 50, 75)
            self._bind(row, pedal, effect, "trigger", values)

        if effect == "bite":
            row = BoxflatSliderRow("Zone width", 0, 100, suffix="%")
            self._bind(row, pedal, effect, "smoothness", values)

        self._add_row(BoxflatButtonRow("Try it", "Test", subtitle="Plays for three seconds"))
        self._current_row.subscribe(lambda *_: self._engine.test(pedal, effect))


    def _bind(self, row: BoxflatRow, pedal: str, effect: str, key: str, values: dict):
        self._add_row(row)
        row.set_value(int(values[key]))
        row.subscribe(self._set_value, pedal, effect, key)
        self._rows[(pedal, effect, key)] = row


    def _set_value(self, value, pedal: str, effect: str, key: str):
        # The engine needs start < end; nudge the other end instead of failing
        config = self._engine.config
        if key in ("start", "end"):
            start = int(value) if key == "start" else config[pedal][effect]["start"]
            end = int(value) if key == "end" else config[pedal][effect]["end"]
            if start >= end:
                other = "end" if key == "start" else "start"
                fixed = start + 100 if key == "start" else end - 100
                config[pedal][effect][other] = fixed
                self._rows[(pedal, effect, other)].set_value(fixed)
        config[pedal][effect][key] = bool(value) if key == "enabled" else int(value)
        self._engine.set_config(config)


    def _reset(self):
        self._engine.reset()
        config = self._engine.config
        self._enabled_row.set_value(int(config["enabled"]))
        for (pedal, effect, key), row in self._rows.items():
            row.set_value(int(config[pedal][effect][key]))


    def _on_status(self, status: dict):
        summary = (status.get("connected"), status.get("device"), status.get("game"), status.get("error"))
        if summary == self._last_status:
            return
        self._last_status = summary

        if status.get("connected"):
            self._status_row.set_label("Connected")
            GLib.idle_add(self._status_row.set_subtitle, status.get("device", ""))
        else:
            self._status_row.set_label("Not connected")
            GLib.idle_add(self._status_row.set_subtitle, status.get("error") or "Plug the module into USB")
        self._game_row.set_label(status.get("game") or "None")


    def _on_error(self, message: str):
        self.show_toast(message, 4)


    def _on_running(self, running: bool):
        if not running:
            self._last_status = None
            self._status_row.set_label("Engine stopped, restarting...")


    def shutdown(self, *args):
        super().shutdown()
        self._engine.shutdown()
