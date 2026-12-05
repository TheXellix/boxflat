//! Finds the MOZA pedal haptic module. Only this USB ID is opened, so the
//! engine never touches the wheelbase or any port Boxflat manages.
//! Adapted from omarchy-moza (GPL-3.0).

pub const VENDOR: u16 = 0x346e;
pub const PEDAL_HAPTICS: u16 = 0x002f;

/// Pedal haptic modules plugged straight into the computer, by USB ID.
pub fn find_pedal_haptics() -> Option<String> {
    let mut ports: Vec<_> = serialport::available_ports()
        .ok()?
        .into_iter()
        .filter(|port| {
            matches!(&port.port_type, serialport::SerialPortType::UsbPort(usb)
                if usb.vid == VENDOR && usb.pid == PEDAL_HAPTICS)
        })
        .map(|port| port.port_name)
        .collect();
    ports.sort();
    ports.into_iter().next()
}
