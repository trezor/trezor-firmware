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

// The system timer for host tests of slh_secure_bench's idle timeout: one
// timer, set and stopped as the firmware's (sys/time/stm32/systimer.c),
// fired by the test.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef void (*systimer_callback_t)(void *context);

typedef struct systimer {
  systimer_callback_t callback;
  void *context;
  uint32_t delay_ms;
  bool scheduled;
} systimer_t;

static systimer_t g_timer;

systimer_t *systimer_create(systimer_callback_t callback, void *context) {
  if (callback == NULL || g_timer.callback != NULL) return NULL;
  g_timer.callback = callback;
  g_timer.context = context;
  return &g_timer;
}

void systimer_set(systimer_t *timer, uint32_t delay_ms) {
  timer->delay_ms = delay_ms;
  timer->scheduled = true;
}

bool systimer_unset(systimer_t *timer) {
  bool was = timer->scheduled;
  timer->scheduled = false;
  return was;
}

// The delay the timer is set to, 0 if it is not.
uint32_t fake_systimer_pending(void) {
  return g_timer.scheduled ? g_timer.delay_ms : 0;
}

// Expires the timer as the system tick would: a one-shot is stopped, then
// its callback runs.
void fake_systimer_fire(void) {
  if (!g_timer.scheduled) return;
  g_timer.scheduled = false;
  g_timer.callback(g_timer.context);
}
