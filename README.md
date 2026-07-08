# AirSentinel

A low-cost, distributed, and portable air pollution mapping device built for a hardware hackathon and designed to make local air quality data easier to understand, collect, and visualize.

AirSentinel was awarded 1st place in the hardware hackathon and showcases a practical embedded system approach to environmental monitoring using an ESP32-C6 microcontroller, a MQ135 gas sensor, a TFT display, and a lightweight receiver dashboard.

## Why this project exists

Air pollution is often measured in a few fixed locations, which makes it hard to understand how conditions change across neighborhoods, classrooms, corridors, streets, and outdoor spaces. AirSentinel addresses this by providing a compact sensing node that can be placed anywhere and report readings in a simple, structured way.

This repository contains:
- the firmware for the sensing device,
- a Python-based receiver for collecting serial data,
- a CSV logging workflow for historical data,
- and a beginner-friendly project structure for hardware and software exploration.

## Project highlights

- Low-cost and portable air quality sensing node
- Distributed monitoring concept for multiple devices
- Real-time local display on an embedded screen
- Serial data collection and CSV storage
- Flask-based dashboard for simple visualization
- Built with bare-metal no_std Rust for the firmware
- MIT licensed and ready for open-source collaboration

## What the system measures

The device estimates air quality using a MQ135 gas sensor and converts the analog reading into a practical air quality indicator. The firmware calculates:
- raw ADC values,
- sensor voltage,
- sensor resistance,
- approximate PPM-equivalent concentration,
- AQI-style classification,
- and an alert state for high pollution.

## Hardware stack

The firmware is designed around the following components:
- ESP32-C6 microcontroller
- MQ135 gas sensor
- ILI9341 2.8-inch TFT display
- WS2812-style RGB LED status indicator
- USB serial connection for data collection

## Software stack

- Firmware: Rust with bare-metal no_std
- Build system: Cargo
- Receiver: Python 3 with Flask and pyserial
- Data storage: CSV

## Repository structure

```text
airsentinel/
├── src/
│   └── bin/
│       └── main.rs            # Embedded firmware for the sensing node
├── receiver.py               # Serial receiver and dashboard backend
├── Build.rs                  # Linker stub setup for the embedded target
├── Cargo.toml                # Rust project manifest
├── linkall.x                 # Linker script for the target platform
├── patches/                  # Local build patches if required
├── airsentinel_data.csv      # Sample data log
├── README.md                 # Project documentation
├── LICENSE                   # MIT license
└── .gitignore                # Repository hygiene rules
```

## How it works

1. The ESP32-C6 reads the MQ135 sensor through its ADC input.
2. The firmware processes the raw reading into a pollution estimate.
3. The device displays the result on the TFT screen in real time.
4. The serial output is captured by the Python receiver.
5. The receiver saves the data into CSV and exposes it through a local dashboard.

## Getting started

### Prerequisites

- Rust toolchain
- The ESP toolchain for the ESP32-C6 target
- Python 3
- A serial connection to the device

### Firmware build and flash

```bash
cargo build --release
cargo run --release
```

If you are using the ESP flashing workflow configured in the project, the target runner will handle the upload and serial monitor setup.

### Receiver dashboard

```bash
python3 receiver.py
```

Then open:

```text
http://localhost:5000
```

## Configuration notes

The project uses environment-style placeholders in the build configuration to avoid committing sensitive local values. Update the local configuration before flashing or running the receiver if your setup differs.

## Data and privacy

- Keep local network details, Wi-Fi credentials, and device-specific secrets out of version control.
- Use placeholder values in configuration files.
- The repository ignores local environment and temporary files.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

## Acknowledgement

This project was created as a practical solution for distributed environmental monitoring and was recognized with 1st place in a hardware hackathon.
