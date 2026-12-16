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

/**
 * @file battery.h
 * @brief Fuel-gauge (battery state-of-charge) interface.
 *
 * Chemistry-neutral interface between the `managed` power-manager policy and a
 * concrete fuel-gauge implementation. The board selects an implementation via
 * `fuel_gauge = "io/fuel_gauge_..."`; the policy speaks only to this header and
 * never reaches into an implementation's directory. Current implementations:
 *   - `fuel_gauge/lifepo4/` - Extended Kalman Filter estimator for LiFePO4
 *     cells (the reference implementation; `P` below is its error covariance).
 *   - `fuel_gauge/alkaline/` - Kalman filter for alkaline primary cells on the
 *     SoC from a periodic dummy load pulse, the bootloader pulse weighing more
 *     than the application ones; no cell capacity is used (`P` is the
 *     variance of the SoC error).
 *   - `fuel_gauge/mock/`    - trivial stub for boards with no gauged battery
 *     (e.g. a latch board); reports a fixed healthy state.
 *
 * The estimator state that has to survive a reset is collected in
 * `bat_fg_recovery_data_t`, whose layout is chemistry specific. The policy
 * persists it to backup RAM and hands it back verbatim; apart from `soc`
 * (common to every layout) it never interprets its contents.
 *
 * ## Usage:
 * 1. Initialize the driver with `bat_init()`
 * 2. Set the initial fuel gauge state using one of two approaches:
 *    - **If SOC is already known** (e.g., from persistent storage): Use
 * `bat_fg_recovery()` (state from backup RAM) or `bat_fg_set_soc()` to
 * directly set the fuel gauge state and lock it for operation
 *    - **If SOC is unknown**: Feed several measurement samples using
 * `bat_fg_feed_sample()`, then call `bat_fg_initial_guess()` to estimate the
 * initial SOC based on the collected voltage, current, and temperature data
 * 3. Continuously update the fuel gauge with new measurements using
 * `bat_fg_update()`
 * 4. Retrieve the current SOC estimate using `bat_fg_get_state()`
 *
 * The driver maintains an internal battery model for voltage-to-SOC conversion
 * and uses temperature compensation for improved accuracy across operating
 * conditions.
 */

#pragma once

#include <trezor_rtl.h>

/** @brief Bat fuel gauge state structure */
typedef struct {
  float soc;          ///< State of charge estimate (0.0 to 1.0)
  float soc_latched;  ///< Latched SOC (the one that gets reported)
  float P;            ///< Error covariance
} bat_fg_state_t;

/**
 * @brief Fuel gauge state persisted in backup RAM across resets
 *
 * The layout is specific to the selected fuel gauge implementation. Every
 * layout starts with `soc`, the only member the policy reads directly.
 *
 * This structure is part of the versioned backup-RAM recovery format
 * (`PM_RECOVERY_DATA_VERSION`), so changing a layout requires a version bump.
 */
#if defined(USE_FUEL_GAUGE_LIFEPO4) || defined(USE_FUEL_GAUGE_MOCK)
// Current version of the power management recovery data structure
#define PM_RECOVERY_DATA_VERSION 0x0001

typedef struct {
  /** Fuel gauge state of charge <0, 1> */
  float soc;
  /** Fuel gauge covariance */
  float P;
} bat_fg_recovery_data_t;
#elif defined(USE_FUEL_GAUGE_ALKALINE)
// Current version of the power management recovery data structure
#define PM_RECOVERY_DATA_VERSION 0x0002

typedef struct {
  /** Fuel gauge state of charge <0, 1> */
  float soc;
  /** Initial voltage measurement [V] */
  float voltage_V;
  /** Initial current measurement [A] */
  float current_mA;
} bat_fg_recovery_data_t;
#else
#error "Unknown fuel gauge implementation"
#endif

/**
 * @brief Initialize the battery module
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_init(void);

/** @brief Deinitialize the battery module */
void bat_deinit(void);

/**
 * @brief Restore the fuel gauge state from recovery data
 *
 * Sets the fuel gauge state from data previously obtained with
 * `bat_fg_get_recovery_data()` (e.g. stored in backup RAM) and locks it.
 *
 * @param data Pointer to the recovery data
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_recovery(const bat_fg_recovery_data_t* data);

/**
 * @brief Get the fuel gauge state to be persisted across resets
 *
 * @param data Pointer to the recovery data structure to be filled
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_get_recovery_data(bat_fg_recovery_data_t* data);

/**
 * @brief Set the fuel gauge state to given SOC value
 *
 * This function will force set the fuel gauge SoC to given value and lock it.
 * May be used even if the fuel gauge was already locked.
 *
 **/
ts_t bat_fg_set_soc(float soc, float P);

/**
 * @brief Feed a new measurement sample to the unlocked fuel gauge.
 *
 * This function is used in case the fuel gauge was not yet initialized and
 * its state is unknown. To improve the state initial guess, user may use
 * this function to feed several samples first into the buffer, and then call
 * `bat_fg_initial_guess()` to compute the inital guess of the fuel gauge
 * state on larger set of samples.
 *
 * sampling buffer has size of `BAT_FG_SAMPLE_BUF_SIZE` and is build as circular
 * buffer, so after feeding more samples than the buffer size, only the most
 * recent samples are used for the initial guess estimation.
 *
 * @param voltage_V Measured battery voltage in volts
 * @param current_mA Measured battery current in mA (positive for discharge)
 * @param temp_C Battery temperature in Celsius
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_feed_sample(float voltage_V, float current_mA, float temp_C);

/**
 * @brief Make fuel gauge initial SOC guess based on the buffered samples.
 *
 * calling this funtion will process all the samples fed into the sampling
 * buffer with `bat_fg_feed_sample()` and compute the initial SOC guess
 * estimate. the fuel gauge state will be marked as locked after this call
 * and may be updated with `bat_fg_update()`.
 *
 */
ts_t bat_fg_initial_guess();

/**
 * @brief Check if the fuel gauge state is initialized and locked
 *
 * locked fuel gauge represents that fuel gauge state was correctly initialized
 * and may be updated based on the battery measuremets with `bat_fg_update()`.
 *
 * @return true if locked, false otherwise
 */
bool bat_fg_is_locked(void);

/**
 * @brief Get the current fuel gauge state
 *
 * @param data Pointer to the fuel gauge state structure to be filled.
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_get_state(bat_fg_state_t* data);

/**
 * @brief Update the fuel gauge EKD with the new measurement
 *
 * @param dt_ms Time delta since last update in milliseconds
 * @param voltage_V Measured battery voltage in volts
 * @param current_mA Measured battery current in mA (positive for discharge)
 * @param temp_C Battery temperature in Celsius
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_update(uint32_t dt_ms, float voltage_V, float current_mA,
                   float temp_C);

/**
 * @brief Compensate the fuel gauge SoC for constant charge/discharge over the
 * elapsed time period.
 *
 * This function adjust and returns the fuel gauge state of charge (SOC)
 * estimate with respect to the average battery current over a specified
 * elapsed time. Compenstation is useful if the battery has been
 * charging/discharging under static conditions without ability to update the
 * fuel gauge normally. (e.g., during system suspend or hibernation).
 *
 * @param soc Pointer to the fuel gauge state of charge (0.0 to 1.0) to be
 * compensated
 * @param elapsed_s Elapsed time period in seconds
 * @param avg_bat_current_mA Average battery current in mA (positive for
 * discharge)
 * @param avg_temp_C Average battery temperature in Celsius
 * @return TS_OK on success, error code otherwise
 */
ts_t bat_fg_compensate_soc(float* soc, uint32_t elapsed_s,
                           float avg_bat_current_mA, float avg_temp_C);

/**
 * @brief Evaluate the battery-critical (brownout) condition.
 *
 * Decides whether the battery is too depleted to keep the device running. The
 * set/clear rule (thresholds, hysteresis, which inputs are used) depends on the
 * cell chemistry and on the precision of its gauge, so each implementation
 * defines it; see `bat_eval_critical()` in `fuel_gauge/<impl>/battery.c`.
 * An implementation may ignore any of the measurement arguments.
 *
 * May change the fuel-gauge state (e.g. snap the SoC estimate to empty on
 * undervoltage). The caller handles the external-power (USB) override itself
 * and calls this only when USB is absent.
 *
 * @param currently_critical Result of the previous evaluation (for
 *        implementations with hysteresis)
 * @param voltage_V Latest battery voltage [V]
 * @param current_mA Latest battery current [mA] (positive for discharge)
 * @param temp_C Latest battery temperature [°C]
 * @param[out] battery_critical New critical state. Always written; set to
 *        `currently_critical` when the function returns false.
 * @return true if `*battery_critical` is a valid evaluation; false if the
 *         gauge cannot evaluate yet (e.g. its SoC is not yet locked by
 *         `bat_fg_initial_guess()`, `bat_fg_recovery()` or
 *         `bat_fg_set_soc()`). The caller must not act on the state until
 *         this returns true.
 */
bool bat_eval_critical(bool currently_critical, float voltage_V,
                       float current_mA, float temp_C, bool* battery_critical);

/**
 * @brief Fetch battery cycle count increment from the fuel gauge.
 *
 * Battery driver maintains an internal cycle counter based on the accumulated
 * current throughput. This function retrieves the number reflecting the number
 * of full charge-discharge cycles completed since the last fetch.
 *
 * calculation example:
 * cycle_count = sum(current_mA * dt_hours) / (2 *
 * battery_total_capacity_mah(@25C))
 *
 * @return Number of full charge-discharge cycles completed since last fetch
 */
float bat_fetch_cycle_increment(void);

/**
 * @brief Convert battery SOC to OCV according to the battery model at given
 * temperature point.
 *
 * @param soc State of charge (0.0 to 1.0)
 * @param temp_C Temperature in Celsius
 * @param discharging_mode true if discharging, false if charging
 * @return Open circuit voltage in volts
 */
float bat_soc_to_ocv(float soc, float temp_C, bool discharging_mode);

/**
 * @brief Convert measured battery voltage and current to OCV according to the
 * battery model at given temperature point.
 *
 * @param voltage_V Measured battery voltage in volts
 * @param current_mA Measured battery current in mA (positive for discharge)
 * @param temp_C Battery temperature in Celsius
 * @return Open circuit voltage in volts
 *
 */
float bat_meas_to_ocv(float voltage_V, float current_mA, float temp_C);
