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
#ifdef KERNEL_MODE

#include <io/notify.h>
#include <io/pmic.h>
#include <sec/backup_ram.h>
#include <sys/irq.h>
#include <sys/systick.h>
#include <trezor_rtl.h>

#ifdef USE_TELEMETRY
#include <sec/telemetry.h>
#endif

#include "../fuel_gauge/battery.h"
#include "../wireless/stwlc38/stwlc38.h"
#include "power_manager_internal.h"

#ifdef USE_CHARGER
// Charging control is only reachable from the charger-gated code below.
#include "../pmic/pmic_charger.h"
#endif

#ifdef PM_ENABLE_TEMP_CONTROL
static void pm_temperature_controller(pm_driver_t* drv);
#endif

static void pm_parse_power_source_state(pm_driver_t* drv);

#ifdef PM_ENABLE_TEMP_CONTROL

// Temperature controller LUT
static const struct {
  float max_temp;
  float current_limit_factor;
} temp_bands[] = {
    {PM_TEMP_CONTROL_BAND_1_MAX_TEMP, 1.0f},
    {PM_TEMP_CONTROL_BAND_2_MAX_TEMP, 0.7f},
    {PM_TEMP_CONTROL_BAND_3_MAX_TEMP, 0.5f},
    {PM_TEMP_CONTROL_BAND_4_MAX_TEMP, 0.3f},
};

#endif

void pm_monitor_power_sources(void) {
  // Periodically called timer to request PMIC measurements. PMIC will call
  // pm_pmic_data_ready() callback when the measurements are ready.
  pmic_measure(pm_pmic_data_ready, NULL);
}

// pmic measurement callback
void pm_pmic_data_ready(void* context, pmic_report_t* report) {
  pm_driver_t* drv = &g_pm;

  // Store measurement timestamp
  if (drv->pmic_last_update_us == 0) {
    drv->pmic_sampling_period_ms = PM_TIMER_PERIOD_MS;
  } else {
    // Calculate the time since the last PMIC update
    drv->pmic_sampling_period_ms =
        (systick_us() - drv->pmic_last_update_us) / 1000;
  }
  drv->pmic_last_update_us = systick_us();
  // Copy pmic data
  memcpy(&drv->pmic_data, report, sizeof(pmic_report_t));

  // Get wireless charger data
#ifdef USE_WIRELESS_CHARGER
  stwlc38_get_report(&drv->wireless_data);
#endif

#ifdef USE_TELEMETRY
  // Update telemetry with the current battery temperature
  if (!drv->pmic_data.ntc_disconnected) {
    telemetry_update_battery_temp(drv->pmic_data.ntc_temp);
  }
#endif

  // detect battery disconnection
  drv->battery_disconnected =
      (drv->pmic_data.vbat < PM_BATTERY_DISCONNECTED_THR_V) ||
      (drv->battery_disconnected &&
       drv->pmic_data.vbat < PM_BATTERY_DISCONNECTED_REC_V);

  pm_parse_power_source_state(drv);

  // Run battery charging controller
  pm_charging_controller(drv);

  drv->battery_ocv = bat_meas_to_ocv(drv->pmic_data.vbat, drv->pmic_data.ibat,
                                     drv->pmic_data.ntc_temp);

  if (!bat_fg_is_locked()) {
    // Fuel gauge not locked yet, battery SoC not available, just sample the
    // battery data into the circular buffer.
    bat_fg_feed_sample(drv->pmic_data.vbat, drv->pmic_data.ibat,
                       drv->pmic_data.ntc_temp);

  } else {
    bat_fg_state_t fg_state;

    if (drv->woke_up_from_suspend) {
#ifdef USE_RTC

      // Use known battery self-discharge rate to compensate the fuel gauge
      // estimation during the suspend period. Since this period may be very
      // long and the battery temperature may vary, use the average ambient
      // temperature.

      bat_fg_get_state(&fg_state);
      bat_fg_compensate_soc(&fg_state.soc, drv->time_in_suspend_s,
                            PM_SELF_DISG_RATE_SUSPEND_MA, 25.0f);

      // TODO: Currently in suspend mode we use single self-discharge rate
      // but in practice the discharge rate may change in case some components
      // remains active. Since the device is very likely to stay in suspend
      // mode for limited time, for now we decided to neglect this. but in
      // the future we may want to distinguish between different suspend modes
      // and use different self-discharge rates.
      bat_fg_set_soc(fg_state.soc, fg_state.P);

#endif  // USE_RTC

      // clear the flag
      drv->woke_up_from_suspend = false;

    } else {
      bat_fg_update(drv->pmic_sampling_period_ms, drv->pmic_data.vbat,
                    drv->pmic_data.ibat, drv->pmic_data.ntc_temp);
    }

    // Charging completed flag from PMIC controller
    if (drv->pmic_data.charge_status & 0x2) {
      // Force fuel gauge to 100%, keep the covariance
      drv->fully_charged = true;
      bat_fg_get_state(&fg_state);
      bat_fg_set_soc(1.0f, fg_state.P);
    } else {
      if (drv->pmic_data.ibat > 0) {
        drv->fully_charged = false;
      }
    }

    // Ceil the float soc to user-friendly integer
    bat_fg_get_state(&fg_state);
    drv->soc_ceiled = (uint8_t)(fg_state.soc_latched * 100 + 0.999f);

    // Check battery voltage for low threshold
    if (drv->soc_ceiled <= PM_BATTERY_LOW_THRESHOLD_SOC && !drv->battery_low) {
      drv->battery_low = true;
    } else if (drv->soc_ceiled > PM_BATTERY_LOW_THRESHOLD_SOC &&
               drv->battery_low) {
      drv->battery_low = false;
    }

    // Process state machine with updated battery and power source information
    pm_process_state_machine();

    pm_store_data_to_backup_ram();

    if (drv->suspending) {
#ifdef USE_RTC
      // Schedule auto-hibernation rtc event
      pm_schedule_rtc_wakeup();
#endif
      drv->suspending = false;
      drv->suspended = true;
    }

    drv->state_machine_stabilized = true;
  }
}

#ifndef USE_CHARGER
// No charger on this PMIC (e.g. power latch): the charging controller is a
// no-op. The public charging API (pm_charging_enable/disable/set_max_current,
// pm_set_soc_target) still exists but returns PM_REQUEST_REJECTED, and the
// state machine never enters PM_STATE_CHARGING because usb/wireless are never
// reported connected.
void pm_charging_controller(pm_driver_t* drv) { (void)drv; }
#else
void pm_charging_controller(pm_driver_t* drv) {
  if (drv->charging_enabled == false) {
    // Charging is disabled
    if (drv->i_chg_target_ma != 0) {
      drv->i_chg_target_ma = 0;
    } else {
      // No action required
      return;
    }
  } else if (drv->usb_connected) {
    drv->i_chg_target_ma = PM_BATTERY_CHARGING_CURRENT_MAX;

  } else if (drv->wireless_connected) {
    drv->i_chg_target_ma = PM_BATTERY_CHARGING_CURRENT_MAX;

  } else {
    // Charging enabled but no external power source, clear charging target
    drv->i_chg_target_ma = 0;
  }

  // charging current software limit
  if (drv->i_chg_target_ma > drv->i_chg_max_limit_ma) {
    drv->i_chg_target_ma = drv->i_chg_max_limit_ma;
  }

#ifdef PM_ENABLE_TEMP_CONTROL
  pm_temperature_controller(drv);
#endif

  if (drv->pmic_data.ntc_disconnected) {
    drv->i_chg_target_ma = 0;
  }

  if (drv->soc_target == 100) {
    drv->soc_target_reached = false;
  } else if (fabsf((-drv->pmic_data.ibat) - (float)drv->i_chg_target_ma) <=
             20.0f) {
    // Translate SoC target to charging voltage via battery model
    float target_ocv_voltage_v = bat_soc_to_ocv(drv->soc_target / 100.0f,
                                                drv->pmic_data.ntc_temp, false);

    float battery_ocv_v = bat_meas_to_ocv(
        drv->pmic_data.vbat, drv->pmic_data.ibat, drv->pmic_data.ntc_temp);

    drv->target_battery_ocv_v_tau =
        (drv->target_battery_ocv_v_tau * 0.95f) +
        (battery_ocv_v * 0.05f);  // Exponential smoothing

    if (drv->target_battery_ocv_v_tau > target_ocv_voltage_v) {
      // current voltage is within tight bounds of target voltage,
      // we may also force SoC estimate to target value.
      if (drv->target_battery_ocv_v_tau < target_ocv_voltage_v + 0.15f) {
        bat_fg_state_t fg_state;
        bat_fg_get_state(&fg_state);
        bat_fg_set_soc((drv->soc_target / 100.0f) - 0.0001f, fg_state.P);
      }

      drv->soc_target_reached = true;
    }
  } else if (drv->soc_ceiled < drv->soc_target) {
    drv->soc_target_reached = false;
  }

  if (drv->soc_target_reached) {
    drv->i_chg_target_ma = 0;
  }

  // Set charging target
  if (drv->i_chg_target_ma != pmic_get_charging_limit()) {
    // Set charging current limit
    pmic_set_charging_limit(drv->i_chg_target_ma);
  }

  if (drv->i_chg_target_ma == 0) {
    pmic_set_charging(false);
  } else {
    // Clear and release charger if it has any errors
    if (drv->pmic_data.charge_err || drv->pmic_data.charge_sensor_err) {
      pmic_clear_charger_errors();
    }

    pmic_set_charging(true);
  }
}
#endif  // USE_CHARGER

#ifdef PM_ENABLE_TEMP_CONTROL

static void pm_temperature_controller(pm_driver_t* drv) {
  if (ticks_expired(drv->temp_control_timeout)) {
    uint16_t i_chg_temp_limit_ma = 0;

    i_chg_temp_limit_ma = 0;  // Default to safety limit
    for (size_t i = 0; i < sizeof(temp_bands) / sizeof(temp_bands[0]); ++i) {
      if (drv->pmic_data.ntc_temp < temp_bands[i].max_temp) {
        i_chg_temp_limit_ma = (uint16_t)(PM_BATTERY_CHARGING_CURRENT_MAX *
                                         temp_bands[i].current_limit_factor);
        break;
      }
    }

    // If the temperature limit has changed, update the limit and reset the
    // debounce timer
    if (drv->i_chg_temp_limit_ma != i_chg_temp_limit_ma) {
      drv->i_chg_temp_limit_ma = i_chg_temp_limit_ma;
      drv->temp_control_timeout = ticks_timeout(PM_TEMP_CONTROL_IDLE_PERIOD_MS);
    }
  }

  if (drv->i_chg_target_ma > drv->i_chg_temp_limit_ma) {
    // Limit the charging current by temperature controller
    drv->i_chg_target_ma = drv->i_chg_temp_limit_ma;
    drv->temp_control_active = true;
  } else {
    drv->temp_control_active = false;
  }
}

#endif

static void pm_parse_power_source_state(pm_driver_t* drv) {
  // Check USB power source status
  if (drv->pmic_data.usb_status != 0x0) {
    if (!drv->usb_connected) {
      drv->usb_connected = true;
      notify_send(NOTIFY_POWER_STATUS_CHANGE);
    }
  } else {
    if (drv->usb_connected) {
      drv->usb_connected = false;
      notify_send(NOTIFY_POWER_STATUS_CHANGE);
    }
  }

  // Check wireless charger status
  if (drv->wireless_data.vout_ready) {
    if (!drv->wireless_connected) {
      drv->wireless_connected = true;
      notify_send(NOTIFY_POWER_STATUS_CHANGE);
    }
  } else {
    if (drv->wireless_connected) {
      drv->wireless_connected = false;
      notify_send(NOTIFY_POWER_STATUS_CHANGE);
    }
  }

  // Battery-critical (brownout) evaluation.
  //
  // Brownout is a safety concern and is kept out of the fuel-gauge precision
  // budget: USB present means we are externally powered, so never
  // brownout-critical; otherwise the decision (including hysteresis and the
  // set/clear thresholds) is delegated to the chemistry-specific gauge, which
  // knows what its cell and precision can actually support. See
  // bat_eval_critical().
  if (drv->usb_connected) {
    drv->battery_critical = false;
    drv->battery_critical_ready = true;
  } else {
    drv->battery_critical_ready = bat_eval_critical(
        drv->battery_critical, drv->pmic_data.vbat, drv->pmic_data.ibat,
        drv->pmic_data.ntc_temp, &drv->battery_critical);
  }
}

#endif
