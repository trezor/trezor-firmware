use xbuild::Result;

fn main() -> Result<()> {
    xbuild::build_and_link("prodtest", |lib| {
        lib.import_lib("io")?;

        lib.add_includes(["."]);

        lib.add_include("../../rust"); // Cyclic dependency

        lib.add_sources(["main.c", "commands.c", "console.c"]);

        if cfg!(feature = "emulator") {
            lib.add_source("emulator.c");
        } else {
            lib.add_source("header.S");

            if cfg!(feature = "secmon_header") {
                lib.add_source("secmon_header.S");
            }
        }

        lib.add_sources_in_dir(
            "cmd",
            [
                "common.c",
                "prodtest_boardloader.c",
                "prodtest_button.c",
                "prodtest_console.c",
                "prodtest_crc.c",
                "prodtest_display.c",
                "prodtest_prodtest.c",
                "prodtest_backup_ram.c",
                "prodtest_get_cpuid.c",
                "prodtest_haptic.c",
                "prodtest_help.c",
                "prodtest_hw_revision.c",
                "prodtest_manufacturing_lock.c",
                "prodtest_otp_batch.c",
                "prodtest_otp_variant.c",
                "prodtest_ping.c",
                "prodtest_reboot.c",
                "prodtest_rf_test.c",
                "prodtest_rgbled.c",
                "prodtest_sdcard.c",
                "prodtest_tamper.c",
                "prodtest_sbu.c",
                "prodtest_secure_channel.c",
                "prodtest_syslog.c",
                "prodtest_telemetry.c",
                "prodtest_touch.c",
                "prodtest_tropic.c",
                "prodtest_unit_test.c",
                "rf_test.c",
                "rf_test_stub.c",
                "secure_channel.c",
            ],
        );

        if cfg!(not(feature = "emulator")) {
            lib.add_sources_in_dir(
                "cmd",
                [
                    "prodtest_ble.c",
                    "prodtest_bootloader.c",
                    "prodtest_nfc.c",
                    "prodtest_nfc_backup.c",
                    "prodtest_rtc.c",
                    "prodtest_nrf.c",
                    "prodtest_optiga.c",
                    "prodtest_power_manager.c",
                    "prodtest_secrets.c",
                    "prodtest_wpc.c",
                    "rf_test_nrf.c",
                ],
            );

            lib.embed_binary(
                xbuild::vendor_header_path("../../models", "prodtest")?,
                "vendorheader",
            )?;
        }

        Ok(())
    })
}
