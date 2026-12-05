# boxflat-haptics

Pedal haptic feedback engine started by Boxflat's **Pedal Vibration** page.
It listens for game telemetry on UDP and streams effects to the MOZA Pedal
Haptic Feedback module (USB `346e:002f`). It opens only that module's serial
port, never the wheelbase.

`haptics.rs`, `telemetry.rs`, `games.rs`, `assetto_corsa.rs`, `shm.rs`,
`wire.rs` and `data/haptics-defaults.json` come unchanged from
[omarchy-moza](https://github.com/crmne/omarchy-moza) 0.5.0 by Carmine
Paolino (GPL-3.0); `main.rs` and `devices.rs` are trimmed to haptics only.
See [PROTOCOL.md](PROTOCOL.md) for the protocol and effect timings.

```bash
cargo build --release   # target/release/boxflat-haptics
cargo test
```

Protocol with Boxflat, one JSON object per line:

- stdin: `{"op":"haptics","config":{...}}`,
  `{"op":"haptic_test","pedal":"brake","effect":"abs"}`, `{"op":"quit"}`
- stdout: `{"haptics":{...}}` (accepted settings), `{"error":"..."}`,
  `{"status":{...}}` every 100 ms

Closing stdin stops every effect and exits. Pass `--telemetry-from-network`
to accept game telemetry from another PC.
