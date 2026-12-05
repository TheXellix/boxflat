//! Pedal haptic feedback engine for Boxflat.
//!
//! Reads game telemetry from UDP and streams effects to the MOZA Pedal Haptic
//! Feedback module (USB 346e:002f). It never opens the wheelbase, so Boxflat
//! keeps sole ownership of every other MOZA port.
//!
//! Boxflat talks to it with one JSON object per line:
//!   stdin:  {"op":"haptics","config":{...}} | {"op":"haptic_test","pedal":"brake","effect":"abs"} | {"op":"quit"}
//!   stdout: {"haptics":{...}} (accepted config) | {"error":"..."} | {"status":{...}}
//! Closing stdin stops every effect and exits.
//!
//! The haptics, telemetry and game modules come from omarchy-moza
//! (https://github.com/crmne/omarchy-moza, GPL-3.0) by Carmine Paolino.
mod assetto_corsa;
mod devices;
mod games;
mod haptics;
mod shm;
mod telemetry;
mod wire;

use haptics::Haptics;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io::{self, BufRead, Read, Write},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use telemetry::{Latest, Telemetry};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Command {
    Haptics {
        config: Box<haptics::Config>,
    },
    HapticTest {
        pedal: haptics::Pedal,
        effect: haptics::Kind,
    },
    Quit,
}

fn emit(tx: &mpsc::SyncSender<Value>, value: Value) {
    // A slow GUI must never delay the module.
    let _ = tx.try_send(value);
}

fn main() -> io::Result<()> {
    let (out_tx, out_rx) = mpsc::sync_channel::<Value>(512);
    thread::spawn(move || {
        let mut output = io::stdout().lock();
        for record in out_rx {
            if writeln!(output, "{record}")
                .and_then(|_| output.flush())
                .is_err()
            {
                break;
            }
        }
    });
    let (cmd_tx, cmd_rx) = mpsc::sync_channel(256);
    let error_tx = out_tx.clone();
    thread::spawn(move || {
        let mut input = io::stdin().lock();
        loop {
            let mut line = String::new();
            let result = input.by_ref().take(65537).read_line(&mut line);
            if !matches!(result, Ok(1..=65536)) {
                break;
            }
            match serde_json::from_str::<Command>(&line) {
                Ok(command) => {
                    if cmd_tx.send(command).is_err() {
                        return;
                    }
                }
                Err(e) => emit(&error_tx, json!({"error": format!("Bad command: {e}")})),
            }
        }
        let _ = cmd_tx.send(Command::Quit);
    });

    // One latest-value slot, not a queue: a flood of UDP packets only
    // overwrites the sample the next tick reads.
    let latest = Latest::default();
    let reach = games::Reach::from_args(std::env::args().skip(1));
    let mut failures = Vec::new();
    for (name, ok) in [
        (
            "Wreckfest 2 :23123",
            games::spawn(23123, reach, games::Wreckfest2, latest.clone()),
        ),
        (
            "DiRT / F1 :20777",
            games::spawn(20777, reach, games::Codemasters, latest.clone()),
        ),
        (
            "AMS2 / PC2 :5606",
            games::spawn(5606, reach, games::Ams2::default(), latest.clone()),
        ),
        (
            "BeamNG :4444",
            games::spawn(4444, reach, games::BeamNg::default(), latest.clone()),
        ),
        (
            "Forza :9999",
            games::spawn(9999, reach, games::Forza, latest.clone()),
        ),
        (
            "ACC / LMU bridge :9998",
            games::spawn(
                shm::PORT,
                games::Reach::Local,
                shm::Shm::default(),
                latest.clone(),
            ),
        ),
        (
            "Assetto Corsa :9997",
            assetto_corsa::spawn(9997, latest.clone()),
        ),
    ] {
        if !ok {
            failures.push(name);
        }
    }

    let mut config = haptics::Config::default();
    let mut haptics = Haptics::default();
    let mut module: Option<Box<dyn serialport::SerialPort>> = None;
    let mut module_path = String::new();
    let mut reconnect = Instant::now() - Duration::from_secs(4);
    let mut status = Instant::now();
    let mut packet = Instant::now() - Duration::from_secs(3);
    let mut last: Option<Telemetry> = None;
    let mut error = String::new();
    loop {
        for _ in 0..8 {
            let Ok(cmd) = cmd_rx.try_recv() else {
                break;
            };
            match cmd {
                Command::Quit => {
                    if let Some(port) = module.as_mut() {
                        let _ = port.write_all(&haptics.stop_all().concat());
                        let _ = port.flush();
                    }
                    return Ok(());
                }
                Command::Haptics { config: next } if next.validate() => {
                    config = *next;
                    // Boxflat saves exactly what was accepted.
                    emit(&out_tx, json!({"haptics": config}));
                }
                Command::Haptics { .. } => {
                    emit(&out_tx, json!({"error": "Invalid pedal vibration settings"}))
                }
                Command::HapticTest { pedal, effect } => {
                    haptics.test(pedal, effect, Instant::now())
                }
            }
        }
        if let Some(update) = latest.take() {
            last = Some(update);
            packet = Instant::now();
        }
        if module.is_none() && reconnect.elapsed() > Duration::from_secs(3) {
            reconnect = Instant::now();
            module_path = devices::find_pedal_haptics().unwrap_or_default();
            if !module_path.is_empty() {
                match serialport::new(&module_path, 115_200)
                    .timeout(Duration::from_millis(50))
                    .open()
                {
                    // Clear anything a previous session left running.
                    Ok(mut port) => match port.write_all(&haptics.stop_all().concat()) {
                        Ok(()) => {
                            module = Some(port);
                            error.clear();
                        }
                        Err(e) => error = e.to_string(),
                    },
                    Err(e) => error = e.to_string(),
                }
            }
        }
        if let Some(port) = module.as_mut() {
            let live = last.as_ref().filter(|_| packet.elapsed() < haptics::STALE);
            let frames = haptics.tick(&config, live, Instant::now());
            let mut replies = [0; 256];
            // Acknowledgements and the module's debug log are not needed.
            let result = port.write_all(&frames.concat()).and_then(|_| {
                if port.bytes_to_read()? > 0 {
                    let _ = port.read(&mut replies)?;
                }
                Ok(())
            });
            if let Err(e) = result {
                error = e.to_string();
                module = None;
                haptics.reset();
            }
        }
        if status.elapsed() >= Duration::from_millis(100) {
            let active = packet.elapsed() < Duration::from_secs(2);
            emit(
                &out_tx,
                json!({"status": {
                    "connected": module.is_some(), "device": module_path, "error": error,
                    "game": if active { last.map(|u| u.game) } else { None },
                    "rpm": if active { last.map_or(0, |u| u.engine.rpm) } else { 0 },
                    "active": haptics.active(), "testing": haptics.testing(),
                    "unavailableListeners": failures,
                }}),
            );
            status = Instant::now();
        }
        thread::sleep(Duration::from_millis(2));
    }
}
