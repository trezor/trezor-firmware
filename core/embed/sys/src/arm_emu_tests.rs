//! Tests of the ARM emulator's guest, in `arm_emu/armguest_test.c`.

unsafe extern "C" {
    fn armguest_test_watchdog_stops_loop() -> bool;
    fn armguest_test_watchdog_yielding() -> bool;
    fn armguest_test_watchdog_not_yielding() -> bool;
    fn armguest_test_stack_aligned() -> bool;
    fn armguest_test_expose_read_only() -> bool;
    fn armguest_test_expose_writable() -> bool;
    fn armguest_test_h2g() -> bool;
    fn armguest_test_code_executable() -> bool;
    fn armguest_test_data_execute_never() -> bool;
    fn armguest_test_expose_execute_never() -> bool;
    fn armguest_test_is_code() -> bool;
    fn armguest_test_elf_valid() -> bool;
    fn armguest_test_elf_segment_out_of_file() -> bool;
    fn armguest_test_elf_address_wraps() -> bool;
}

#[test]
fn watchdog_stops_loop() {
    assert!(unsafe { armguest_test_watchdog_stops_loop() });
}

#[test]
fn watchdog_yielding() {
    assert!(unsafe { armguest_test_watchdog_yielding() });
}

#[test]
fn watchdog_not_yielding() {
    assert!(unsafe { armguest_test_watchdog_not_yielding() });
}

#[test]
fn stack_aligned() {
    assert!(unsafe { armguest_test_stack_aligned() });
}

#[test]
fn expose_read_only() {
    assert!(unsafe { armguest_test_expose_read_only() });
}

#[test]
fn expose_writable() {
    assert!(unsafe { armguest_test_expose_writable() });
}

#[test]
fn h2g() {
    assert!(unsafe { armguest_test_h2g() });
}

#[test]
fn code_executable() {
    assert!(unsafe { armguest_test_code_executable() });
}

#[test]
fn data_execute_never() {
    assert!(unsafe { armguest_test_data_execute_never() });
}

#[test]
fn expose_execute_never() {
    assert!(unsafe { armguest_test_expose_execute_never() });
}

#[test]
fn is_code() {
    assert!(unsafe { armguest_test_is_code() });
}

#[test]
fn elf_valid() {
    assert!(unsafe { armguest_test_elf_valid() });
}

#[test]
fn elf_segment_out_of_file() {
    assert!(unsafe { armguest_test_elf_segment_out_of_file() });
}

#[test]
fn elf_address_wraps() {
    assert!(unsafe { armguest_test_elf_address_wraps() });
}
