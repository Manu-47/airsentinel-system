//! AirSentinel firmware
//!
//! A bare-metal no_std Rust application for an ESP32-C6 based air pollution
//! sensing node. The device reads a MQ135 sensor, converts the signal into an
//! air-quality estimate, displays the result on a TFT screen, and emits serial
//! telemetry for a receiver dashboard.
//!
//! Wiring summary:
//!   MQ135  AO  -> GPIO2   (ADC1_CH2, Attenuation::_11dB)
//!   MQ135  VCC -> 5V      <- must be 5V, not 3.3V
//!   MQ135  GND -> GND
//!   LCD    VCC -> 3.3V
//!   LCD    GND -> GND
//!   LCD    CS  -> GPIO4
//!   LCD    RST -> GPIO5
//!   LCD    DC  -> GPIO6
//!   LCD    MOSI -> GPIO7
//!   LCD    SCK -> GPIO10
//!   LCD    LED -> 3.3V
//!   RGB LED    -> GPIO8  (onboard WS2812, RMT)
//!
//! The firmware is intentionally written to stay compact and deterministic,
//! appropriate for embedded environments without a standard library.

#![no_std]
#![no_main]
extern crate alloc;

use core::fmt::Write;
use embedded_graphics::{
    mono_font::{
        ascii::{FONT_10X20, FONT_6X10, FONT_6X13, FONT_9X15_BOLD},
        MonoTextStyle,
    },
    pixelcolor::Rgb565,
    prelude::*,
    primitives::{Line, PrimitiveStyle, Rectangle},
    text::{Alignment, Text},
};
use esp_backtrace as _;
use esp_hal::{
    analog::adc::{Adc, AdcConfig, Attenuation},
    delay::Delay,
    gpio::{Level, Output, OutputConfig},
    main,
    rmt::{Channel, PulseCode, Rmt, Tx, TxChannelConfig, TxChannelCreator},
    spi::{
        master::{Config as SpiConfig, Spi},
        Mode as SpiMode,
    },
    time::Rate,
    Blocking,
};
use esp_println::{logger, println};
use heapless::String;
use mipidsi::{
    interface::SpiInterface,
    models::ILI9341Rgb565,
    options::{ColorInversion, Orientation, Rotation},
    Builder,
};

esp_bootloader_esp_idf::esp_app_desc!();

// ═══════════════════════════════════════════════════════════════════
//  Display orientation tuning
//  Adjust these values until the screen content is upright and readable.
//  Try: Deg0 → Deg90 → Deg180 → Deg270
//  If the display appears upside-down, set FLIP_V to true.
// ═══════════════════════════════════════════════════════════════════
const ROTATION: Rotation = Rotation::Deg270;
const FLIP_V: bool = true;
const INV_COL: bool = false;

// ═══════════════════════════════════════════════════════════════════
//  MQ135 calibration notes
//
//  R0  = sensor resistance in clean outdoor air (kΩ)
//  RL  = load resistor on the module PCB (typically 10 kΩ)
//  VREF = ADC reference voltage at 11dB attenuation (3100 mV)
//
//  To calibrate R0:
//    1. Place the sensor outdoors and allow it to warm up.
//    2. Read the serial output over several minutes and average the values.
//    3. Replace the placeholder value with the measured value.
// ═══════════════════════════════════════════════════════════════════
const R0: f32 = 18.5; // kOhm - your measured calibration value
const RL: f32 = 10.0; // kOhm - load resistor on module
const VREF: f32 = 3100.0; // mV  - ADC range at 11dB attenuation
const ADC_FS: f32 = 4095.0; // 12-bit max
const N: u32 = 64; // samples averaged per reading

const CRIT_PPM: f32 = 2000.0; // PPM threshold for critical alert
const CRIT_AQI: u32 = 150; // AQI threshold for critical alert

// LCD landscape dimensions
const W: i32 = 320;
const H: i32 = 240;

// ── Colour palette ────────────────────────────────────────────────
const BG: Rgb565 = Rgb565::new(0, 1, 1);
const HDR: Rgb565 = Rgb565::new(1, 3, 5);
const CARD: Rgb565 = Rgb565::new(1, 5, 7);
const C2: Rgb565 = Rgb565::new(2, 8, 10);
const LBL: Rgb565 = Rgb565::new(6, 16, 6);
const VAL: Rgb565 = Rgb565::new(22, 52, 22);
const WHT: Rgb565 = Rgb565::WHITE;
const DIV: Rgb565 = Rgb565::new(3, 8, 3);
const RED: Rgb565 = Rgb565::new(31, 0, 0);
const GOOD: Rgb565 = Rgb565::new(0, 50, 4);
const CMOD: Rgb565 = Rgb565::new(28, 44, 0);
const CUNH: Rgb565 = Rgb565::new(31, 22, 0);
const CVUN: Rgb565 = Rgb565::new(31, 4, 0);
const CHAZ: Rgb565 = Rgb565::new(20, 0, 22);

// WS2812 RMT timing (80 MHz → 12.5 ns/tick)
const T0H: u16 = 32;
const T0L: u16 = 68;
const T1H: u16 = 64;
const T1L: u16 = 36;

#[allow(dead_code)]
const WIFI_SSID: &str = env!("WIFI_SSID");
#[allow(dead_code)]
const WIFI_PASS: &str = env!("WIFI_PASSWORD");
#[allow(dead_code)]
const SRV_IP: &str = env!("COLLECTOR_IP");
#[allow(dead_code)]
const SRV_PORT: &str = env!("COLLECTOR_PORT");

// ── AQI category ─────────────────────────────────────────────────

#[derive(Clone, Copy, PartialEq)]
enum Cat {
    Good,
    Moderate,
    Unhealthy,
    VeryUnhealthy,
    Hazardous,
}

impl Cat {
    fn from(aqi: u32) -> Self {
        match aqi {
            0..=50 => Cat::Good,
            51..=100 => Cat::Moderate,
            101..=150 => Cat::Unhealthy,
            151..=200 => Cat::VeryUnhealthy,
            _ => Cat::Hazardous,
        }
    }
    fn color(self) -> Rgb565 {
        match self {
            Cat::Good => GOOD,
            Cat::Moderate => CMOD,
            Cat::Unhealthy => CUNH,
            Cat::VeryUnhealthy => CVUN,
            Cat::Hazardous => CHAZ,
        }
    }
    fn label(self) -> &'static str {
        match self {
            Cat::Good => "GOOD",
            Cat::Moderate => "MODERATE",
            Cat::Unhealthy => "UNHEALTHY",
            Cat::VeryUnhealthy => "V.UNHEALTHY",
            Cat::Hazardous => "HAZARDOUS",
        }
    }
    fn led(self) -> (u8, u8, u8) {
        // WS2812 GRB order
        match self {
            Cat::Good => (40, 0, 0),
            Cat::Moderate => (36, 44, 0),
            Cat::Unhealthy => (10, 44, 0),
            Cat::VeryUnhealthy => (0, 44, 0),
            Cat::Hazardous => (0, 28, 44),
        }
    }
}

// ── Sensor math ───────────────────────────────────────────────────
//
// Pipeline: raw ADC count → mV → Rs (kΩ) → PPM → AQI → category
//
// All functions are pure. If PPM is stuck, the INPUT (raw) must be stuck.
// Watch serial "raw=XXXX" to diagnose hardware issues.

fn raw_to_mv(raw: u16) -> f32 {
    // 12-bit ADC (0-4095) -> millivolts (0-3100 mV at 11dB)
    (raw as f32 / ADC_FS) * VREF
}

fn mv_to_rs(mv: f32) -> f32 {
    // Voltage divider: Rs = RL × (Vcc − Vout) / Vout
    // Guard: < 10 mV = sensor disconnected or heater off
    if mv < 10.0 {
        return 999.0;
    } // disconnected
    if mv > 3050.0 {
        return 0.1;
    } // saturated high
    RL * (VREF - mv) / mv
}

fn rs_to_ppm(rs: f32) -> f32 {
    // MQ135 CO2 curve (datasheet Fig.3 regression):
    //   PPM = 116.602 × (Rs/R0)^-2.769
    // Ratio clamped 0.01..100 to prevent math overflow,
    // while still allowing the full real-world sensor range.
    let ratio = (rs / R0).max(0.01_f32).min(100.0_f32);
    116.602_f32 * fast_pow(ratio, -2.769_f32)
}

fn ppm_to_aqi(ppm: f32) -> u32 {
    // Piecewise linear mapping (EPA CO2-equivalent breakpoints):
    //   400 ppm → AQI 0    (WHO clean air baseline)
    //   1000 ppm → AQI 100 (ASHRAE classroom limit)
    //   2000 ppm → AQI 200 (OSHA 8h exposure limit)
    //   5000 ppm → AQI 500 (immediately dangerous)
    let p = ppm.max(400.0_f32);
    let a = if p <= 1000.0 {
        (p - 400.0) / 6.0
    } else if p <= 2000.0 {
        100.0 + (p - 1000.0) / 10.0
    } else {
        200.0 + (p - 2000.0) / 10.0
    };
    (a as u32).min(500)
}

// ── no_std float math (no libm required) ─────────────────────────

fn fast_ln(x: f32) -> f32 {
    if x <= 0.0 {
        return -20.0;
    }
    let b = x.to_bits();
    let e = ((b >> 23) as i32) - 127;
    let m = f32::from_bits((b & 0x007F_FFFF) | 0x3F80_0000);
    let y = (m - 1.0) / (m + 1.0);
    2.0 * (y + y * y * y / 3.0 + y * y * y * y * y / 5.0) + (e as f32) * 0.693_147_2_f32
}

fn fast_exp(x: f32) -> f32 {
    let x = x.max(-87.0_f32).min(87.0_f32);
    let n = (x / 0.693_147_2_f32) as i32;
    let f = x - (n as f32) * 0.693_147_2_f32;
    let e = 1.0 + f * (1.0 + f * (0.5 + f * (1.0 / 6.0 + f / 24.0)));
    f32::from_bits(((n + 127) as u32) << 23) * e
}

fn fast_pow(x: f32, y: f32) -> f32 {
    fast_exp(y * fast_ln(x))
}

// ── WS2812 RGB LED via RMT ────────────────────────────────────────

fn led_set<'c>(ch: Channel<'c, Blocking, Tx>, g: u8, r: u8, b: u8) -> Channel<'c, Blocking, Tx> {
    let mut c = [PulseCode::default(); 25];
    for (i, &byte) in [g, r, b].iter().enumerate() {
        for bit in (0..8).rev() {
            c[i * 8 + (7 - bit)] = if (byte >> bit) & 1 == 1 {
                PulseCode::new(Level::High, T1H, Level::Low, T1L)
            } else {
                PulseCode::new(Level::High, T0H, Level::Low, T0L)
            };
        }
    }
    c[24] = PulseCode::new(Level::Low, 4000, Level::Low, 0);
    ch.transmit(&c).unwrap().wait().unwrap()
}

fn led_flash<'c>(mut ch: Channel<'c, Blocking, Tx>, d: &Delay, n: u8) -> Channel<'c, Blocking, Tx> {
    for _ in 0..n {
        ch = led_set(ch, 0, 50, 0);
        d.delay_millis(150);
        ch = led_set(ch, 0, 0, 0);
        d.delay_millis(150);
    }
    ch
}

// ── LCD drawing helpers ───────────────────────────────────────────

fn frect<D>(d: &mut D, x: i32, y: i32, w: i32, h: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Rectangle::new(Point::new(x, y), Size::new(w as u32, h as u32))
        .into_styled(PrimitiveStyle::with_fill(c))
        .draw(d)
        .ok();
}

fn hline<D>(d: &mut D, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Line::new(Point::new(0, y), Point::new(W, y))
        .into_styled(PrimitiveStyle::with_stroke(c, 1))
        .draw(d)
        .ok();
}

fn lbl<D>(d: &mut D, s: &str, x: i32, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Text::new(s, Point::new(x, y), MonoTextStyle::new(&FONT_6X10, c))
        .draw(d)
        .ok();
}

fn txt<D>(d: &mut D, s: &str, x: i32, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Text::new(s, Point::new(x, y), MonoTextStyle::new(&FONT_6X13, c))
        .draw(d)
        .ok();
}

fn txtc<D>(d: &mut D, s: &str, cx: i32, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Text::with_alignment(
        s,
        Point::new(cx, y),
        MonoTextStyle::new(&FONT_6X13, c),
        Alignment::Center,
    )
    .draw(d)
    .ok();
}

fn big<D>(d: &mut D, s: &str, cx: i32, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Text::with_alignment(
        s,
        Point::new(cx, y),
        MonoTextStyle::new(&FONT_10X20, c),
        Alignment::Center,
    )
    .draw(d)
    .ok();
}

fn bold<D>(d: &mut D, s: &str, cx: i32, y: i32, c: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    Text::with_alignment(
        s,
        Point::new(cx, y),
        MonoTextStyle::new(&FONT_9X15_BOLD, c),
        Alignment::Center,
    )
    .draw(d)
    .ok();
}

fn pbar<D>(d: &mut D, x: i32, y: i32, w: i32, h: i32, pct: u8, fill: Rgb565, track: Rgb565)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    frect(d, x, y, w, h, track);
    let fw = ((pct as i32 * w) / 100).max(2);
    frect(d, x, y, fw, h, fill);
}

// ── Boot / warm-up screen ─────────────────────────────────────────

fn draw_boot<D>(d: &mut D, secs: u8)
where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    frect(d, 0, 0, W, H, BG);
    frect(d, 0, 0, W, 28, HDR);
    bold(d, "AirSentinel", W / 2, 19, VAL);
    hline(d, 28, DIV);

    bold(d, "Sensor warming up", W / 2, 78, VAL);
    txtc(d, "MQ135 heater needs ~30s to stabilise", W / 2, 98, LBL);
    txtc(d, "Readings begin when counter reaches 0", W / 2, 114, LBL);

    let mut s: String<4> = String::new();
    write!(s, "{}", secs).ok();
    big(d, s.as_str(), W / 2, 158, GOOD);
    txtc(d, "seconds", W / 2, 176, LBL);

    let pct = ((30u8.saturating_sub(secs)) as u32 * 100 / 30) as u8;
    frect(d, 20, 198, W - 40, 10, C2);
    let fw = ((pct as i32 * (W - 40)) / 100).max(2);
    frect(d, 20, 198, fw, 10, GOOD);

    txtc(d, "ESP32-C6  |  RISC-V  |  no_std Rust", W / 2, 224, LBL);
}

// ── Live dashboard ────────────────────────────────────────────────
//
//  Layout (320×240 landscape):
//  ┌────────────────────────────────────────────────────────┐
//  │  AirSentinel                   #5  1m35s         h=28 │
//  ├──────────────────────┬─────────────────────────────────┤
//  │  CO2 CONCENTRATION   │  AQI INDEX              h=92   │
//  │    [ XXX ppm ]       │    [ XX ]                       │
//  │                      │    GOOD / MODERATE etc.          │
//  ├──────────────────────┴─────────────────────────────────┤
//  │  VOLTAGE  │  SENSOR Rs  │  ADC RAW              h=46  │
//  │  XXXX mV  │  XX.X kΩ   │  XXXX                        │
//  ├────────────────────────────────────────────────────────┤
//  │  AQI bar  ████░░░░░░  0─100─200─300─500        h=30   │
//  ├────────────────────────────────────────────────────────┤
//  │  GOOD │ MOD │ UNH │ V.UN │ HAZ                  h=22  │
//  └────────────────────────────────────────────────────────┘

fn draw_dash<D>(
    d: &mut D,
    raw: u16, // live ADC count 0–4095
    mv: f32,  // live voltage mV
    rs: f32,  // live sensor Rs kΩ
    ppm: f32, // live CO2-equivalent ppm
    aqi: u32, // live AQI 0–500
    cat: Cat,
    num: u32,
    up_s: u32,
    alrt: bool,
) where
    D: DrawTarget<Color = Rgb565>,
    D::Error: core::fmt::Debug,
{
    frect(d, 0, 0, W, H, BG);

    // Header
    frect(d, 0, 0, W, 28, if alrt { RED } else { HDR });
    if alrt {
        bold(d, "! ALERT: HIGH POLLUTION !", W / 2, 19, WHT);
    } else {
        bold(d, "AirSentinel", W / 2, 19, VAL);
    }
    let mut rn: String<20> = String::new();
    write!(rn, "#{} {}m{}s", num, up_s / 60, up_s % 60).ok();
    Text::with_alignment(
        rn.as_str(),
        Point::new(W - 4, 19),
        MonoTextStyle::new(&FONT_6X13, LBL),
        Alignment::Right,
    )
    .draw(d)
    .ok();
    hline(d, 28, DIV);
    frect(d, 0, 29, 3, H - 50, cat.color()); // left colour accent stripe

    // CO2 card (left half)
    frect(d, 4, 30, 153, 92, CARD);
    lbl(d, "CO2 CONCENTRATION", 8, 44, LBL);
    let mut ppm_s: String<10> = String::new();
    write!(ppm_s, "{:.0}", ppm).ok();
    big(d, ppm_s.as_str(), 80, 84, cat.color());
    txtc(d, "ppm", 80, 100, LBL);

    // AQI card (right half — filled with AQI colour)
    frect(d, 160, 30, 156, 92, cat.color());
    let dc = Rgb565::new(
        (cat.color().r().saturating_sub(10)) as u8,
        (cat.color().g().saturating_sub(15)) as u8,
        (cat.color().b().saturating_sub(10)) as u8,
    );
    lbl(d, "AQI INDEX", 164, 44, dc);
    let mut aqi_s: String<6> = String::new();
    write!(aqi_s, "{}", aqi).ok();
    big(d, aqi_s.as_str(), 238, 84, WHT);
    txtc(d, cat.label(), 238, 100, WHT);

    hline(d, 124, DIV);

    // Three metric cards
    let cw = (W - 8) / 3;

    frect(d, 4, 126, cw, 46, C2);
    lbl(d, "VOLTAGE", 8, 139, LBL);
    let mut mv_s: String<12> = String::new();
    write!(mv_s, "{:.0} mV", mv).ok();
    txt(d, mv_s.as_str(), 8, 155, VAL);

    frect(d, 6 + cw, 126, cw, 46, C2);
    lbl(d, "SENSOR Rs", 10 + cw, 139, LBL);
    let mut rs_s: String<12> = String::new();
    write!(rs_s, "{:.1} kO", rs.min(999.9)).ok();
    txt(d, rs_s.as_str(), 10 + cw, 155, VAL);

    frect(d, 8 + cw * 2, 126, cw, 46, C2);
    lbl(d, "ADC RAW", 12 + cw * 2, 139, LBL);
    let mut raw_s: String<8> = String::new();
    write!(raw_s, "{}", raw).ok();
    txt(d, raw_s.as_str(), 12 + cw * 2, 155, VAL);

    hline(d, 174, DIV);

    // AQI progress bar
    lbl(d, "AQI LEVEL", 4, 186, LBL);
    pbar(
        d,
        4,
        190,
        W - 8,
        8,
        ((aqi.min(500) * 100) / 500) as u8,
        cat.color(),
        C2,
    );
    lbl(d, "0", 4, 206, LBL);
    lbl(d, "100", (W - 8) / 5, 206, LBL);
    lbl(d, "200", 2 * (W - 8) / 5, 206, LBL);
    lbl(d, "300", 3 * (W - 8) / 5, 206, LBL);
    lbl(d, "500", W - 22, 206, LBL);

    // AQI colour scale
    let bands = [
        (GOOD, "GOOD", 50u32),
        (CMOD, "MOD", 100),
        (CUNH, "UNH", 150),
        (CVUN, "V.UN", 200),
        (CHAZ, "HAZ", 500),
    ];
    let bw = W / 5;
    let sy = H - 22;
    for (i, (col, name, max)) in bands.iter().enumerate() {
        let bx = i as i32 * bw;
        let active = aqi <= *max && (i == 0 || aqi > bands[i - 1].2);
        let fill = if active {
            *col
        } else {
            Rgb565::new(
                (col.r() / 3) as u8,
                (col.g() / 3) as u8,
                (col.b() / 3) as u8,
            )
        };
        frect(d, bx, sy, bw, 22, fill);
        txtc(
            d,
            name,
            bx + bw / 2,
            sy + 15,
            if active { WHT } else { LBL },
        );
        if active {
            frect(d, bx, sy, bw, 2, WHT);
        }
    }
}

// ─── Main ────────────────────────────────────────────────────────

#[main]
fn main() -> ! {
    esp_alloc::heap_allocator!(size: 64 * 1024);
    let p = esp_hal::init(esp_hal::Config::default());
    let mut d = Delay::new();

    // WS2812 RGB LED
    let rmt = Rmt::new(p.RMT, Rate::from_mhz(80)).unwrap();
    let mut led = rmt
        .channel0
        .configure_tx(p.GPIO8, TxChannelConfig::default())
        .unwrap();
    led = led_set(led, 0, 0, 20); // dim blue = booting

    // SPI for ILI9341
    let spi = Spi::new(
        p.SPI2,
        SpiConfig::default()
            .with_frequency(Rate::from_mhz(40))
            .with_mode(SpiMode::_0),
    )
    .unwrap()
    .with_mosi(p.GPIO7)
    .with_sck(p.GPIO10);

    let cs = Output::new(p.GPIO4, Level::High, OutputConfig::default());
    let rst = Output::new(p.GPIO5, Level::High, OutputConfig::default());
    let dc = Output::new(p.GPIO6, Level::Low, OutputConfig::default());
    let dev = embedded_hal_bus::spi::ExclusiveDevice::new_no_delay(spi, cs).unwrap();
    let mut buf = [0u8; 512];
    let di = SpiInterface::new(dev, dc, &mut buf);

    let orient = if FLIP_V {
        Orientation::new().rotate(ROTATION).flip_vertical()
    } else {
        Orientation::new().rotate(ROTATION)
    };
    let mut bld = Builder::new(ILI9341Rgb565, di)
        .reset_pin(rst)
        .orientation(orient);
    if INV_COL {
        bld = bld.invert_colors(ColorInversion::Inverted);
    }
    let mut display = bld.init(&mut d).unwrap();

    // ADC — GPIO2, MUST use _11dB for full 0–3.1V range
    let mut cfg = AdcConfig::new();
    let mut pin = cfg.enable_pin(p.GPIO2, Attenuation::_11dB);
    let mut adc = Adc::new(p.ADC1, cfg);

    // Enable log output over UART before writing any app messages
    logger::init_logger_from_env();

    // Boot log
    log::info!("=== AirSentinel v5 — boot ===");
    log::info!(
        "R0={:.2}kΩ  RL={:.1}kΩ  VREF={:.0}mV  N={}",
        R0,
        RL,
        VREF,
        N
    );

    // 30-second warm-up countdown
    for secs in (0u8..=30).rev() {
        draw_boot(&mut display, secs);
        led = led_set(led, 0, 0, 6 + (secs % 8));
        d.delay_millis(1000);
    }

    // Diagnostic read immediately after warm-up
    {
        let t: u16 = nb::block!(adc.read_oneshot(&mut pin)).unwrap_or(9999);
        log::info!("=== POST-WARMUP: raw={} mv={:.0}mV ===", t, raw_to_mv(t));
        if t < 100 {
            log::info!("WARNING: raw<100 — check MQ135 VCC is on 5V not 3.3V");
        } else if t > 4000 {
            log::info!("WARNING: raw>4000 — AOUT may be shorted high");
        } else {
            log::info!("ADC OK — sensor reading normally");
        }
    }

    let mut num: u32 = 0;
    let mut up_s: u32 = 30;
    let mut alerts: u8 = 0;

    loop {
        num += 1;
        up_s += 5;

        // Average N ADC samples
        let mut sum: u32 = 0;
        let mut ok_cnt: u32 = 0;
        for _ in 0..N {
            match nb::block!(adc.read_oneshot(&mut pin)) {
                Ok(v) => {
                    sum += v as u32;
                    ok_cnt += 1;
                }
                Err(_) => {}
            }
            d.delay_micros(100);
        }
        let avg: u16 = (sum / ok_cnt.max(1)) as u16;

        // Convert to physical values — all live, no caps
        let mv = raw_to_mv(avg);
        let rs = mv_to_rs(mv);
        let ppm = rs_to_ppm(rs); // fully live, no .min() cap
        let aqi = ppm_to_aqi(ppm);
        let cat = Cat::from(aqi);

        // Debounced alert (3 consecutive readings above threshold)
        let alert = if ppm > CRIT_PPM || aqi > CRIT_AQI {
            alerts = alerts.saturating_add(1);
            alerts >= 3
        } else {
            alerts = alerts.saturating_sub(1);
            false
        };

        // Structured serial log — receiver.py parses this exact format
        println!(
            "AIRSENTINEL|num={}|raw={}|ok={}/{}|mv={:.0}|rs={:.2}|ppm={:.1}|aqi={}|cat={}|up={}|alert={}",
            num, avg, ok_cnt, N, mv, rs, ppm, aqi, cat.label(), up_s,
            if alert { 1 } else { 0 }
        );

        // LED
        if alert {
            led = led_flash(led, &d, 3);
        } else {
            let (g, r, b) = cat.led();
            led = led_set(led, g, r, b);
        }

        // LCD
        draw_dash(&mut display, avg, mv, rs, ppm, aqi, cat, num, up_s, alert);

        d.delay_millis(4000);
    }
}
