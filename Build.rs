fn main() {
    println!("cargo:rerun-if-changed=build.rs");

    // Provide weak linker stubs so the ESP32-C6 target can be built without
    // enabling Wi-Fi or Bluetooth support. These placeholders are overridden
    // by the real implementations if the wireless stack is added later.
    let stubs = r#"
/* Wi-Fi and Bluetooth interrupt stubs required by the ESP32-C6 peripheral table */
PROVIDE(WIFI_MAC          = DefaultHandler);
PROVIDE(WIFI_MAC_NMI      = DefaultHandler);
PROVIDE(WIFI_PWR          = DefaultHandler);
PROVIDE(WIFI_BB           = DefaultHandler);
PROVIDE(BT_MAC            = DefaultHandler);
PROVIDE(BT_BB             = DefaultHandler);
PROVIDE(BT_BB_NMI         = DefaultHandler);
PROVIDE(RWBT              = DefaultHandler);
PROVIDE(RWBLE             = DefaultHandler);
PROVIDE(RWBT_NMI          = DefaultHandler);
PROVIDE(RWBLE_NMI         = DefaultHandler);
PROVIDE(I2C_MASTER        = DefaultHandler);
PROVIDE(APB_CTRL          = DefaultHandler);
PROVIDE(USB_DEVICE        = DefaultHandler);

/* Weak stack canary value to keep the linker happy on this no_std target */
PROVIDE(__stack_chk_guard = 0);
"#;

    let out = std::env::var("OUT_DIR").unwrap();
    let script = format!("{}/wifi_stubs.x", out);
    std::fs::write(&script, stubs).unwrap();
    println!("cargo:rustc-link-arg=-T{}", script);
}
