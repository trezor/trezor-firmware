//! Tests of the ARM emulator's syscall handler, in
//! `projects/firmware/src/unix/arm_emu_syscall_test.c`.

unsafe extern "C" {
    fn arm_emu_syscall_test_extapp_limited() -> bool;
    fn arm_emu_syscall_test_exit_error_null() -> bool;
    fn arm_emu_syscall_test_sysevents_poll_read_only() -> bool;
    fn arm_emu_syscall_test_syslog_chunk() -> bool;
    fn arm_emu_syscall_test_ipc_send_null() -> bool;
    fn arm_emu_syscall_test_ipc_register_out_of_guest() -> bool;
    fn arm_emu_syscall_test_ipc_try_receive_read_only() -> bool;
    fn arm_emu_syscall_test_dma2d_dst_span() -> bool;
    fn arm_emu_syscall_test_dma2d_src_span() -> bool;
    fn arm_emu_syscall_test_storage_set_null() -> bool;
    fn arm_emu_syscall_test_firmware_hash_start_null() -> bool;
    fn arm_emu_syscall_test_boot_image_check() -> bool;
    fn arm_emu_syscall_test_ipc_free_message_token() -> bool;
    fn arm_emu_syscall_test_storage_setup_callback() -> bool;
    fn arm_emu_syscall_test_display_fill_off_screen() -> bool;
    fn arm_emu_syscall_test_display_copy_src_span() -> bool;
    fn arm_emu_syscall_test_display_fb_pages() -> bool;
}

#[test]
fn extapp_limited() {
    assert!(unsafe { arm_emu_syscall_test_extapp_limited() });
}

#[test]
fn exit_error_null() {
    assert!(unsafe { arm_emu_syscall_test_exit_error_null() });
}

#[test]
fn sysevents_poll_read_only() {
    assert!(unsafe { arm_emu_syscall_test_sysevents_poll_read_only() });
}

#[test]
fn syslog_chunk() {
    assert!(unsafe { arm_emu_syscall_test_syslog_chunk() });
}

#[test]
fn ipc_send_null() {
    assert!(unsafe { arm_emu_syscall_test_ipc_send_null() });
}

#[test]
fn ipc_register_out_of_guest() {
    assert!(unsafe { arm_emu_syscall_test_ipc_register_out_of_guest() });
}

#[test]
fn ipc_try_receive_read_only() {
    assert!(unsafe { arm_emu_syscall_test_ipc_try_receive_read_only() });
}

#[test]
fn dma2d_dst_span() {
    assert!(unsafe { arm_emu_syscall_test_dma2d_dst_span() });
}

#[test]
fn dma2d_src_span() {
    assert!(unsafe { arm_emu_syscall_test_dma2d_src_span() });
}

#[test]
fn storage_set_null() {
    assert!(unsafe { arm_emu_syscall_test_storage_set_null() });
}

#[test]
fn firmware_hash_start_null() {
    assert!(unsafe { arm_emu_syscall_test_firmware_hash_start_null() });
}

#[test]
fn boot_image_check() {
    assert!(unsafe { arm_emu_syscall_test_boot_image_check() });
}

#[test]
fn ipc_free_message_token() {
    assert!(unsafe { arm_emu_syscall_test_ipc_free_message_token() });
}

#[test]
fn storage_setup_callback() {
    assert!(unsafe { arm_emu_syscall_test_storage_setup_callback() });
}

#[test]
fn display_fill_off_screen() {
    assert!(unsafe { arm_emu_syscall_test_display_fill_off_screen() });
}

#[test]
fn display_copy_src_span() {
    assert!(unsafe { arm_emu_syscall_test_display_copy_src_span() });
}

#[test]
fn display_fb_pages() {
    assert!(unsafe { arm_emu_syscall_test_display_fb_pages() });
}
