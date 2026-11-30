/*
 * This file is part of the Trezor project, https://trezor.io/
 *
 * Copyright (c) SatoshiLabs
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#pragma once

#include <trezor_types.h>

/**
 * @file pmic.h
 * @brief Core PMIC driver interface.
 *
 * Init/measure/suspend/ship-mode - the surface every PMIC driver implements
 * (npm1300, npm2100, power latch, ...).
 *
 * The charger / buck-regulator surface (charging control, current limits,
 * buck mode) lives in `pmic/pmic_charger.h` and is implemented only by
 * charger-capable PMICs. See that header.
 */

/**
 * @brief PMIC measurement report.
 *
 * Filled by the driver and passed to the caller via pmic_measure() /
 * pmic_measure_sync().
 */
typedef struct {
  /** Battery voltage [V] */
  float vbat;
  /** System voltage [V] */
  float vsys;
  /**
   * Battery current [mA]
   * - positive value means discharging
   * - negative value means charging
   *
   * Drivers without battery current measurement (npm2100) report 0.
   */
  float ibat;
  /**
   * NTC temperature [°C]
   *
   * Drivers without NTC measurement (npm2100) report same value as die_temp.
   */
  float ntc_temp;
  /** Die temperature [°C] */
  float die_temp;

  /**
   * @name Charger-specific fields
   *
   * Populated only by charger-capable PMICs (npm1300); other drivers leave
   * them zero, except for #ntc_disconnected. (A future cleanup may split these
   * into a separate report; kept inline for now to avoid churning every
   * consumer.)
   * @{
   */

  /** IBAT_MEAS_STATUS register value (for debugging purposes, see the
   * datasheet) */
  uint8_t ibat_meas_status;
  /** BCHGCHARGESTATUS register value (for debugging purposes, see the
   * datasheet) */
  uint8_t charge_status;
  /** BCHGERRREASON register value (for debugging purposes, see the
   * datasheet) */
  uint8_t charge_err;
  /** BCHGERRSENSOR register value (for debugging purposes, see the
   * datasheet) */
  uint8_t charge_sensor_err;
  /** BUCKSTATUS register value (for debugging purposes, see the datasheet) */
  uint8_t buck_status;
  /** USBCDETECTSTATUS register value (for debugging purposes, see the
   * datasheet) */
  uint8_t usb_status;
  /** NTC disconnected flag, set when #ntc_temp is out of the valid range. */
  bool ntc_disconnected;
  /** Battery disconnected flag, set when #vbat is below the valid minimum */
  bool battery_disconnected;
  /** Constant-Current charging phase (decoded from charge_status bit 3) */
  bool cc_phase;
  /** Constant-Voltage charging phase (decoded from charge_status bit 4) */
  bool cv_phase;

  /** @} */
} pmic_report_t;

/**
 * @brief Callback invoked when an asynchronous measurement completes.
 *
 * Called from an interrupt context. The pending measurement is cleared before
 * the callback is invoked, so a new measurement may be started from within
 * the callback.
 *
 * @param context User context passed to pmic_measure().
 * @param report  Measurement result, valid only for the duration of the call.
 */
typedef void (*pmic_report_callback_t)(void* context, pmic_report_t* report);

/**
 * @brief Initializes the PMIC driver.
 *
 * @return `true` on success or if the driver is already initialized,
 *         `false` otherwise.
 */
bool pmic_init(void);

/**
 * @brief Deinitializes the PMIC driver.
 */
void pmic_deinit(void);

/**
 * @brief Suspends driver activity so the CPU can enter low-power mode.
 *
 * The driver finishes all pending operations (including a measurement in
 * progress) before it enters the suspended state, so suspending may take
 * some time. The caller may check the status by pmic_is_suspended().
 *
 * Requests issued while the driver is suspended are deferred until
 * pmic_resume() is called.
 *
 * @return `false` if the driver is not initialized, `true` otherwise.
 */
bool pmic_suspend(void);

/**
 * @brief Resumes the driver operation after it has been suspended.
 *
 * Requests deferred during the suspension are processed.
 *
 * @return `false` if the driver is not initialized, `true` otherwise.
 */
bool pmic_resume(void);

/**
 * @brief Checks whether the driver is suspended.
 *
 * @return `true` if the driver is suspended, `false` if it is not suspended
 *         (or suspension is still in progress) or the driver is not
 *         initialized.
 */
bool pmic_is_suspended(void);

/**
 * @brief Gets the cause of the last restart.
 *
 * @return Raw value of the PMIC-specific restart cause register latched
 *         during pmic_init() (see the datasheet), or 0xFF if the driver is not
 *         initialized.
 */
uint8_t pmic_restart_cause(void);

/**
 * @brief Switches the device to ship mode.
 *
 * In the ship mode, the CPU is powered off, and only the VBAT domain remains
 * active. The device can be woken by pressing the power button, triggering
 * a full boot sequence.
 *
 * Ship mode can only be entered if the device is not connected to a USB or
 * wireless charger. If the device is charging, the function returns `true`,
 * and the device state remains unchanged.
 *
 * The function only schedules the request. The device is powered off after
 * all other pending driver operations are finished (typically within a few
 * milliseconds; while the driver is suspended, the request is deferred until
 * pmic_resume()).
 *
 * @return `false` if the driver is not initialized, `true` otherwise.
 */
bool pmic_enter_shipmode(void);

/**
 * @brief Starts the asynchronous measurement.
 *
 * The measurement is started as soon as possible and typically finishes
 * within ~100 ms. The result is reported using the callback. Only one
 * measurement can be in progress at a time.
 *
 * Passing a NULL @p callback does not start a new measurement; it detaches
 * the callback of the measurement in progress (if any), so its result is
 * discarded.
 *
 * @param callback Function called with the measurement report.
 * @param context  User context passed to @p callback.
 * @return `false` if the measurement cannot be started (e.g. because the
 *         previous measurement is still in progress or the driver is not
 *         initialized), `true` otherwise.
 */
bool pmic_measure(pmic_report_callback_t callback, void* context);

/**
 * @brief Synchronous version of the pmic_measure() function.
 *
 * Use only for testing purposes, as it blocks the execution until the
 * measurement is done. Must not be called from an interrupt context or with
 * interrupts disabled, as the measurement completes in an interrupt.
 *
 * @param[out] report Structure the measurement result is stored to.
 * @return `true` if the measurement was successful and the report is stored
 *         in @p report, `false` otherwise.
 */
bool pmic_measure_sync(pmic_report_t* report);

// Charging control, current limits and buck-regulator mode are part of the
// charger extension - see pmic/pmic_charger.h.
