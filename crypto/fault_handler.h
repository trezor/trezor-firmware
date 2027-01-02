/**
 * Copyright (c) Trezor Company s.r.o.
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the "Software"),
 * to deal in the Software without restriction, including without limitation
 * the rights to use, copy, modify, merge, publish, distribute, sublicense,
 * and/or sell copies of the Software, and to permit persons to whom the
 * Software is furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
 * THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
 * OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
 * ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR
 * OTHER DEALINGS IN THE SOFTWARE.
 */

#ifndef __FAULT_HANDLER_H__
#define __FAULT_HANDLER_H__

/**
 * @brief Platform-provided fault injection handler.
 *
 * Called by trezor-crypto when an internal integrity or fault-injection check
 * fails (for example, the loop-completion check in consteq()).
 *
 * Every trezor-crypto integrator must provide an implementation of this
 * function; omitting it will cause a link-time undefined reference error.
 * Production implementations must halt, reset, or otherwise terminate
 * execution and must never return.
 *
 * Note: fault_handler_noop.c is provided strictly for non-production test
 * builds and must not be used in production firmware.
 *
 * @param msg Human-readable description of the detected fault condition.
 */
void tc_fault_handler(const char *msg);

#endif
