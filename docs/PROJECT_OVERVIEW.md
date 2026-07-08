# Project overview

AirSentinel is a hardware hackathon project that combines embedded firmware, sensor data processing, and a lightweight monitoring dashboard. Its goal is to make air pollution awareness more practical by allowing multiple portable sensing nodes to be deployed and compared in different locations.

## Core idea

Instead of depending on a single fixed station, the project uses a distributed sensing approach. Each device records local readings and sends them to a central receiver for logging and visualization.

## Main components

- Embedded sensing node running on an ESP32-C6
- MQ135 sensor for air quality estimation
- TFT display for local feedback
- Serial receiver script for data collection
- CSV output for simple storage and analysis

## Intended use

This project is suitable for:
- classroom demonstrations,
- hackathon presentations,
- small environmental monitoring experiments,
- and early-stage IoT prototyping.
