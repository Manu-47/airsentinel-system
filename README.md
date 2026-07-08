# AirSentinel

**AirSentinel** is a low-cost, distributed, portable air pollution mapping device built around embedded Rust. It was created for a hardware hackathon and won 1st place for its practical no_std bare-metal design, efficient sensor processing, and easy-to-use receiver dashboard.

## What makes AirSentinel special

- **Embedded Rust first**: The firmware is written in bare-metal `no_std` Rust for the ESP32-C6.
- **Distributed mapping**: Multiple portable nodes can collect pollution readings from different locations.
- **Realtime local feedback**: Each node displays live measurements on a TFT screen.
- **Clean telemetry**: Serial output is collected by a Python receiver and stored as CSV.
- **Hackathon winner**: Recognized for low cost, portability, and real-world utility.

## Why Rust and why no_std

Rust is the core technology of this project because it provides:
- memory safety without garbage collection,
- strong compile-time checks,
- lightweight runtime behavior,
- and excellent support for embedded hardware.

This project uses **bare-metal `no_std` Rust**, which means:
- no standard library is available,
- the firmware runs directly on the ESP32-C6 hardware,
- the code is deterministic and compact,
- and all hardware access is explicit and controlled.

### Embedded no_std Rust advantages

- safer handling of hardware registers and buffers,
- fewer runtime surprises than C/C++,
- fine-grained control over memory and CPU usage,
- smaller firmware size, and
- better long-term maintainability for embedded teams.

## What the firmware does

The embedded firmware in `src/bin/main.rs`:
- reads the MQ135 air quality sensor using the ESP32-C6 ADC,
- converts voltage readings into sensor resistance,
- estimates CO2-equivalent concentration in ppm,
- calculates an AQI-style pollution category,
- updates a local TFT display,
- and emits structured serial telemetry for remote collection.

## Hardware used

- ESP32-C6 microcontroller
- MQ135 air quality sensor
- ILI9341 2.8" TFT display
- WS2812-style RGB LED indicator
- USB serial connection for data capture

## Software used

- **Firmware**: Rust, `esp-hal`, `mipidsi`, `embedded-graphics`, `esp-println`
- **Build**: Cargo, custom linker script, bare-metal target config
- **Receiver**: Python 3, Flask, pyserial
- **Storage**: CSV logging for historical data

## Repository structure

```text
airsentinel/
├── src/
│   └── bin/
│       └── main.rs            # Bare-metal no_std firmware
├── receiver.py               # Serial receiver and dashboard backend
├── Build.rs                  # Linker stub setup for the embedded target
├── Cargo.toml                # Rust project manifest and dependency list
├── linkall.x                 # Target linker script for ESP32-C6
├── patches/                  # Local Cargo patch support if required
├── docs/                     # Project documentation and overview
├── LICENSE                   # MIT license
├── README.md                 # Project documentation
└── .gitignore                # Repository hygiene rules
```

## How it works

1. The ESP32-C6 firmware reads raw sensor values from MQ135.
2. The firmware converts raw ADC data into sensor voltage and resistance.
3. It estimates pollution level in ppm and maps it to AQI categories.
4. The TFT displays live pollution status at the node.
5. The Python receiver logs telemetry and serves a dashboard.

## Getting started

### Prerequisites

- Rust toolchain
- ESP32-C6 Rust target and toolchain
- Python 3
- Serial access to the device

### Build and flash firmware

```bash
cargo build --release
cargo run --release
```

This project uses a dedicated ESP32-C6 target runner to flash and monitor the device.

### Start the receiver dashboard

```bash
python3 receiver.py
```

Open the dashboard at:

```text
http://localhost:5000
```

## Why this architecture

Putting Rust at the center gives this project a strong embedded core and safe hardware control, while `receiver.py` provides a simple bridge to visualization and logging. The result is a system that is both reliable on-device and easy to extend off-device.

## Configuration notes

- `Cargo.toml` and `.cargo/config.toml` define the firmware dependencies and build environment.
- Environment values are placeholders to avoid committing secrets.
- Local builds should never expose Wi-Fi credentials or private network details in version control.

## License

Licensed under the MIT License. See [LICENSE](LICENSE) for details.

## Acknowledgements

This project was developed for a hardware hackathon and recognized with 1st place for its embedded Rust approach, practical pollution mapping solution, and user-friendly presentation.
