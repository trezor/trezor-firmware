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

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <io/usb.h>
#include <sec/random_delays.h>
#include <sys/irq.h>
#include <sys/sysevent_source.h>
#include <sys/systick.h>

#ifdef USE_POWER_MANAGER
#include <io/power_manager.h>
#endif

#include "usb_internal.h"

#define USB_MAX_CONFIG_DESC_SIZE 256
#define USB_MAX_STR_DESC_SIZE (USB_MAX_STR_SIZE * 2 + 2)

#if defined(USE_USB_FS)
#define USB_PHY_ID USB_PHY_FS_ID
#elif defined(USE_USB_HS) && defined(USE_USB_HS_IN_FS)
#define USB_PHY_ID USB_PHY_HS_ID
#elif defined(USE_USB_HS) && !defined(USE_USB_HS_IN_FS)
#define USB_PHY_ID USB_PHY_HS_ID
#else
#error Unable to determine proper USB_PHY_ID to use
#endif

typedef struct {
  char manufacturer[USB_MAX_STR_SIZE + 1];
  char product[USB_MAX_STR_SIZE + 1];
  char serial_number[USB_MAX_STR_SIZE + 1];
  char interface[USB_MAX_STR_SIZE + 1];
} usb_dev_string_table_t;

typedef struct {
  // USB class dispatch table
  const USBD_ClassTypeDef *class;
  // System handle associated with this interface
  syshandle_t handle;
  // Virtual method table for the system handle
  const syshandle_vmt_t *vmt;
  // Indicates whether the handle has been registered with the system
  bool handle_registered;
  // Internal state for USB class driver
  uint8_t state[USBD_CLASS_STATE_MAX_SIZE] __attribute__((aligned(8)));
} usb_iface_t;

// USB driver task local storage
typedef struct {
  usb_state_t state;
} usb_driver_tls_t;

typedef struct {
  // Set if the driver is initialized
  secbool initialized;
  // Handle to the USB device (lower layer driver)
  USBD_HandleTypeDef dev_handle;
  // Device descriptor
  usb_device_descriptor_t dev_desc;
  // Device string descriptors
  usb_dev_string_table_t str_table;
  // Interfaces of registered class drivers
  // (each class driver must add 1 or more interfaces)
  usb_iface_t ifaces[USBD_MAX_NUM_INTERFACES];
  // Buffer for configuration descriptor and additional descriptors
  // (interface, endpoint, ..) added by registered class drivers
  uint8_t desc_buffer[USB_MAX_CONFIG_DESC_SIZE] __attribute__((aligned(4)));
  // Configuration descriptor (located at the beginning of the desc_buffer)
  usb_config_descriptor_t *config_desc;
  // Temporary buffer for unicode strings
  uint8_t str_buf[USB_MAX_STR_DESC_SIZE] __attribute__((aligned(4)));

  secbool usb21_enabled;
  secbool usb21_landing;

#ifdef USE_USB_WINUSB_EXTRA_IFACE
  // ONE EXTRA INTERFACE ADVERTISED AS WINUSB-COMPATIBLE, beside the always-advertised interface 0.
  // Recorded when a class driver registers an interface asking for it, because the interface NUMBER
  // is what the Microsoft OS descriptors carry and it is not knowable at compile time: which of
  // debug, webauthn and vcp a build contains decides where anything after them lands.
  //
  // One is enough for now -- WARD is the only vendor-specific interface a host has to reach besides
  // the wire -- and one avoids a second array in a struct that is memset on init. If a second ever
  // needs it, this becomes a small list and `winusb_wcid` grows another section.
  secbool winusb_extra_iface_set;
  uint8_t winusb_extra_iface;
#endif

  // Time (in ticks) when we've seen the USB ready last time
  uint32_t ready_time;
  // Set to `sectrue` if the USB stack was ready sinced the last start
  secbool was_ready;
  // Old state configured
  bool was_configured;

  // Task local storage for USB driver
  usb_driver_tls_t tls[SYSTASK_MAX_TASKS];

} usb_driver_t;

// USB driver instance
static usb_driver_t g_usb_driver = {
    .initialized = secfalse,
};

// forward declarations of dispatch functions
static const USBD_ClassTypeDef usb_class;
static const USBD_DescriptorsTypeDef usb_descriptors;
static const syshandle_vmt_t g_usb_handle_vmt;

secbool usb_init(const usb_dev_info_t *dev_info) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized == sectrue) {
    // Already initialized
    return sectrue;
  }

  memset(drv, 0, sizeof(usb_driver_t));

  // enable/disable USB 2.1 features
  drv->usb21_enabled = dev_info->usb21_enabled;
  drv->usb21_landing = dev_info->usb21_landing;

  // Device descriptor
  drv->dev_desc.bLength = sizeof(usb_device_descriptor_t);
  drv->dev_desc.bDescriptorType = USB_DESC_TYPE_DEVICE;
  // USB 2.1 or USB 2.0
  drv->dev_desc.bcdUSB = (sectrue == drv->usb21_enabled) ? 0x0210 : 0x0200;
  drv->dev_desc.bDeviceClass = dev_info->device_class;
  drv->dev_desc.bDeviceSubClass = dev_info->device_subclass;
  drv->dev_desc.bDeviceProtocol = dev_info->device_protocol;
  drv->dev_desc.bMaxPacketSize0 = USB_MAX_EP0_SIZE;
  drv->dev_desc.idVendor = dev_info->vendor_id;
  drv->dev_desc.idProduct = dev_info->product_id;
  drv->dev_desc.bcdDevice = dev_info->release_num;
  // Index of manufacturer string
  drv->dev_desc.iManufacturer = USBD_IDX_MFC_STR;
  // Index of product string
  drv->dev_desc.iProduct = USBD_IDX_PRODUCT_STR;
  // Index of serial number string
  drv->dev_desc.iSerialNumber = USBD_IDX_SERIAL_STR;
  drv->dev_desc.bNumConfigurations = 1;

  // String table
  strncpy(drv->str_table.manufacturer, dev_info->manufacturer,
          USB_MAX_STR_SIZE);
  strncpy(drv->str_table.product, dev_info->product, USB_MAX_STR_SIZE);
  strncpy(drv->str_table.serial_number, dev_info->serial_number,
          USB_MAX_STR_SIZE);
  strncpy(drv->str_table.interface, dev_info->interface, USB_MAX_STR_SIZE);

  drv->config_desc = (usb_config_descriptor_t *)(drv->desc_buffer);

  // Configuration descriptor
  drv->config_desc->bLength = sizeof(usb_config_descriptor_t);
  drv->config_desc->bDescriptorType = USB_DESC_TYPE_CONFIGURATION;
  // will be updated later via usb_alloc_class_descriptors()
  drv->config_desc->wTotalLength = sizeof(usb_config_descriptor_t);
  // will be updated later via usb_set_iface_class()
  drv->config_desc->bNumInterfaces = 0;
  drv->config_desc->bConfigurationValue = 0x01;
  drv->config_desc->iConfiguration = 0;
  // 0x80 = bus powered; 0xC0 = self powered
  drv->config_desc->bmAttributes = 0x80;
  // Maximum Power Consumption in 2mA units
  drv->config_desc->bMaxPower = 0x32;

  // starting with this flag set, to avoid false warnings
  drv->initialized = sectrue;

  if (!syshandle_register(SYSHANDLE_USB, &g_usb_handle_vmt, drv)) {
    usb_deinit();
    return secfalse;
  }

  return sectrue;
}

void usb_deinit(void) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized != sectrue) {
    return;
  }

  syshandle_unregister(SYSHANDLE_USB);

  usb_stop();

  drv->initialized = secfalse;
}

secbool usb_start(const usb_start_params_t *params) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized != sectrue) {
    // The driver is not initialized
    return secfalse;
  }

  if (drv->dev_handle.dev_state != USBD_STATE_UNINITIALIZED) {
    // The driver has been started already
    if (params != NULL &&
        (drv->usb21_landing != params->usb21_landing ||
         strncmp(drv->str_table.serial_number, params->serial_number,
                 USB_MAX_STR_SIZE) != 0)) {
      // If the USB 2.1 landing or serial number has changed, we need to stop
      // and restart the driver.
      usb_stop();
    } else {
      // The driver is already started and the settings are the same.
      return sectrue;
    }
  }

  if (params != NULL) {
    drv->usb21_landing = params->usb21_landing;
    strncpy(drv->str_table.serial_number, params->serial_number,
            USB_MAX_STR_SIZE);
  }

  drv->was_ready = secfalse;

  if (USBD_OK != USBD_Init(&drv->dev_handle,
                           (USBD_DescriptorsTypeDef *)&usb_descriptors,
                           USB_PHY_ID)) {
    usb_stop();
    return secfalse;
  }

  if (USBD_OK !=
      USBD_RegisterClass(&drv->dev_handle, (USBD_ClassTypeDef *)&usb_class)) {
    usb_stop();
    return secfalse;
  }

  for (size_t i = 0; i < ARRAY_LENGTH(drv->ifaces); i++) {
    if (drv->ifaces[i].vmt != NULL) {
      if (!syshandle_register(drv->ifaces[i].handle, drv->ifaces[i].vmt,
                              drv->ifaces[i].state)) {
        usb_stop();
        return secfalse;
      }
      drv->ifaces[i].handle_registered = true;
    }
  }

  if (USBD_OK != USBD_Start(&drv->dev_handle)) {
    usb_stop();
    return secfalse;
  }

  return sectrue;
}

void usb_stop(void) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized != sectrue) {
    // The driver is not initialized
    return;
  }

  if (drv->dev_handle.dev_state == USBD_STATE_UNINITIALIZED) {
    // The driver is already stopped
    return;
  }

  USBD_DeInit(&drv->dev_handle);

  for (size_t i = 0; i < ARRAY_LENGTH(drv->ifaces); i++) {
    if (drv->ifaces[i].handle_registered) {
      syshandle_unregister(drv->ifaces[i].handle);
      drv->ifaces[i].handle_registered = false;
    }
  }

  // Set drv->dev_handle.dev_state to USBD_STATE_INITIALIZED
  memset(&drv->dev_handle, 0, sizeof(drv->dev_handle));
}

static secbool usb_configured(void) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized != sectrue) {
    // The driver is not initialized
    return secfalse;
  }

  const USBD_HandleTypeDef *pdev = &drv->dev_handle;

  if (pdev->dev_state == USBD_STATE_UNINITIALIZED) {
    // The driver has not been started yet
    return secfalse;
  }

#ifdef USE_POWER_MANAGER
  secbool powered_from_usb = secfalse;
#else
  secbool powered_from_usb = sectrue;
#endif

  secbool ready = secfalse;

  if (pdev->dev_state == USBD_STATE_CONFIGURED) {
    // USB is configured, ready to transfer data
    ready = sectrue;
    drv->was_configured = true;
  } else if (pdev->dev_state == USBD_STATE_SUSPENDED && drv->was_configured) {
    // USB is suspended, but was configured before
    //
    // Linux has autosuspend device after 2 seconds by default.
    // So a suspended device that was seen as configured is reported as
    // configured.

#ifdef USE_POWER_MANAGER
    pm_state_t state = {0};
    pm_status_t status = pm_get_state(&state);

    if (status == PM_OK && state.usb_connected) {
      ready = sectrue;
    }
#else
    ready = sectrue;
#endif

  } else if ((drv->was_ready == secfalse) && (powered_from_usb == sectrue)) {
    // First run after the startup with USB power
    drv->was_ready = sectrue;
    ready = sectrue;
  }

  uint32_t now = hal_ticks_ms();

  if (sectrue == powered_from_usb) {
    if (ready == sectrue) {
      irq_key_t irq_key = irq_lock();
      drv->ready_time = now;
      irq_unlock(irq_key);
    } else {
      // This is a workaround to handle the glitches in the USB connection,
      // especially for USB-powered-only devices. This should be
      // revisited and probably fixed elsewhere.

      irq_key_t irq_key = irq_lock();
      bool ready_recently = (int32_t)(now - drv->ready_time) < 2000;
      irq_unlock(irq_key);

      if ((drv->was_ready == sectrue) && ready_recently) {
        ready = sectrue;
      }
    }
  }

  drv->was_configured = sectrue == ready;

  return ready;
}

usb_event_t usb_get_event(void) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->initialized != sectrue) {
    // The driver is not initialized
    return USB_EVENT_NONE;
  }

  usb_state_t new_state;
  usb_get_state(&new_state);

  usb_driver_tls_t *tls = &drv->tls[systask_id(systask_active())];

  if (new_state.configured != tls->state.configured) {
    tls->state.configured = new_state.configured;
    return new_state.configured ? USB_EVENT_CONFIGURED : USB_EVENT_DECONFIGURED;
  }

  return USB_EVENT_NONE;
}

void usb_get_state(usb_state_t *state) {
  usb_state_t s = {0};
  s.configured = (usb_configured() == sectrue);
  *state = s;
}

// ==========================================================================
// Utility functions for USB class drivers
// ==========================================================================

void *usb_get_iface_state(uint8_t iface_num, const USBD_ClassTypeDef *class) {
  usb_driver_t *drv = &g_usb_driver;

  if (iface_num < USBD_MAX_NUM_INTERFACES) {
    usb_iface_t *iface = &drv->ifaces[iface_num];

    if (iface->class == class) {
      return &iface->state;
    }
  }

  // Invalid interface number or type
  return NULL;
}

void usb_set_iface_class(uint8_t iface_num, const USBD_ClassTypeDef *class,
                         syshandle_t handle, const syshandle_vmt_t *vmt) {
  usb_driver_t *drv = &g_usb_driver;

  if (iface_num < USBD_MAX_NUM_INTERFACES) {
    if (drv->ifaces[iface_num].class == NULL && class != NULL) {
      drv->config_desc->bNumInterfaces++;
    }

    drv->ifaces[iface_num].class = class;
    drv->ifaces[iface_num].handle = handle;
    drv->ifaces[iface_num].vmt = vmt;
  }
}

#ifdef USE_USB_WINUSB_EXTRA_IFACE
void usb_set_iface_winusb(uint8_t iface_num) {
  usb_driver_t *drv = &g_usb_driver;

  drv->winusb_extra_iface = iface_num;
  drv->winusb_extra_iface_set = sectrue;
}
#endif

USBD_HandleTypeDef *usb_get_dev_handle(void) {
  usb_driver_t *drv = &g_usb_driver;

  return &drv->dev_handle;
}

void *usb_alloc_class_descriptors(size_t desc_len) {
  usb_driver_t *drv = &g_usb_driver;

  if (drv->config_desc->wTotalLength + desc_len < USB_MAX_CONFIG_DESC_SIZE) {
    void *retval = &drv->desc_buffer[drv->config_desc->wTotalLength];
    drv->config_desc->wTotalLength += desc_len;
    return retval;
  } else {
    return NULL;  // Not enough space in the descriptor
  }
}

// ==========================================================================
// USB configuration (device & string descriptors)
// ==========================================================================

static uint8_t *usb_get_dev_descriptor(USBD_SpeedTypeDef speed,
                                       uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  *length = sizeof(drv->dev_desc);
  return (uint8_t *)(&drv->dev_desc);
}

static uint8_t *usb_get_langid_str_descriptor(USBD_SpeedTypeDef speed,
                                              uint16_t *length) {
  static const usb_langid_descriptor_t usb_langid_str_desc = {
      .bLength = USB_LEN_LANGID_STR_DESC,
      .bDescriptorType = USB_DESC_TYPE_STRING,
      .wData = USB_LANGID_ENGLISH_US,
  };
  *length = sizeof(usb_langid_str_desc);
  return UNCONST(&usb_langid_str_desc);
}

static uint8_t *usb_get_manufacturer_str_descriptor(USBD_SpeedTypeDef speed,
                                                    uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  USBD_GetString((uint8_t *)drv->str_table.manufacturer, drv->str_buf, length);
  return drv->str_buf;
}

static uint8_t *usb_get_product_str_descriptor(USBD_SpeedTypeDef speed,
                                               uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  USBD_GetString((uint8_t *)drv->str_table.product, drv->str_buf, length);
  return drv->str_buf;
}

static uint8_t *usb_get_serial_str_descriptor(USBD_SpeedTypeDef speed,
                                              uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  USBD_GetString((uint8_t *)drv->str_table.serial_number, drv->str_buf, length);
  return drv->str_buf;
}

static uint8_t *usb_get_configuration_str_descriptor(USBD_SpeedTypeDef speed,
                                                     uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  USBD_GetString((uint8_t *)"", drv->str_buf, length);
  return drv->str_buf;
}

static uint8_t *usb_get_interface_str_descriptor(USBD_SpeedTypeDef speed,
                                                 uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  USBD_GetString((uint8_t *)drv->str_table.interface, drv->str_buf, length);
  return drv->str_buf;
}

static uint8_t *usb_get_bos_descriptor(USBD_SpeedTypeDef speed,
                                       uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;
  // clang-format off
  if (sectrue == drv->usb21_enabled) {
    static uint8_t bos[] = {
        // usb_bos_descriptor {
        0x05,               // uint8_t  bLength
        USB_DESC_TYPE_BOS,  // uint8_t  bDescriptorType
        0x1d, 0x0,          // uint16_t wTotalLength
        0x01,               // uint8_t  bNumDeviceCaps
        // }
        // usb_device_capability_descriptor {
        0x18,                             // uint8_t  bLength
        USB_DESC_TYPE_DEVICE_CAPABILITY,  // uint8_t  bDescriptorType
        USB_DEVICE_CAPABILITY_PLATFORM,   // uint8_t  bDevCapabilityType
        0x00,                             // uint8_t  bReserved
        0x38, 0xb6, 0x08, 0x34, 0xa9, 0x09, 0xa0, 0x47, 0x8b, 0xfd, 0xa0, 0x76,
        0x88, 0x15, 0xb6, 0x65,   // uint128_t platformCompatibilityUUID
        0x00, 0x01,               // uint16_t bcdVersion
        USB_WEBUSB_VENDOR_CODE,   // uint8_t  bVendorCode
        USB_WEBUSB_LANDING_PAGE,  // uint8_t  iLandingPage
                                  // }
    };
    // clang-format on
    bos[28] = (sectrue == drv->usb21_landing) ? USB_WEBUSB_LANDING_PAGE : 0;
    *length = sizeof(bos);
    return UNCONST(bos);
  } else {
    *length = 0;
    return NULL;
  }
}

static const USBD_DescriptorsTypeDef usb_descriptors = {
    .GetDeviceDescriptor = usb_get_dev_descriptor,
    .GetLangIDStrDescriptor = usb_get_langid_str_descriptor,
    .GetManufacturerStrDescriptor = usb_get_manufacturer_str_descriptor,
    .GetProductStrDescriptor = usb_get_product_str_descriptor,
    .GetSerialStrDescriptor = usb_get_serial_str_descriptor,
    .GetConfigurationStrDescriptor = usb_get_configuration_str_descriptor,
    .GetInterfaceStrDescriptor = usb_get_interface_str_descriptor,
    .GetBOSDescriptor = usb_get_bos_descriptor,
};

// ==========================================================================
// USB class (interface dispatch, configuration descriptor)
// ==========================================================================

#define USB_WINUSB_VENDOR_CODE \
  '!'  // arbitrary, but must be equivalent to the last character in extra
       // string
#define USB_WINUSB_EXTRA_STRING                                                \
  'M', 0x00, 'S', 0x00, 'F', 0x00, 'T', 0x00, '1', 0x00, '0', 0x00, '0', 0x00, \
      USB_WINUSB_VENDOR_CODE, 0x00  // MSFT100!
#define USB_WINUSB_EXTRA_STRING_INDEX 0xEE
// Layout of the Microsoft OS 1.0 compatible-ID feature descriptor: a 16-byte header followed by
// one 24-byte section per advertised interface. Named because the reply is assembled from them.
#define USB_WINUSB_WCID_HEADER_LEN 16
#define USB_WINUSB_WCID_SECTION_LEN 24
#define USB_WINUSB_REQ_GET_COMPATIBLE_ID_FEATURE_DESCRIPTOR 0x04
#define USB_WINUSB_REQ_GET_EXTENDED_PROPERTIES_OS_FEATURE_DESCRIPTOR 0x05

static uint8_t usb_class_init(USBD_HandleTypeDef *dev, uint8_t cfg_idx) {
  usb_driver_t *drv = &g_usb_driver;

  for (int i = 0; i < USBD_MAX_NUM_INTERFACES; i++) {
    usb_iface_t *iface = &drv->ifaces[i];
    if (iface->class != NULL && iface->class->Init != NULL) {
      dev->pUserData = iface->state;
      iface->class->Init(dev, cfg_idx);
    }
  }

  dev->pUserData = NULL;

  return USBD_OK;
}

static uint8_t usb_class_deinit(USBD_HandleTypeDef *dev, uint8_t cfg_idx) {
  usb_driver_t *drv = &g_usb_driver;

  irq_key_t irq_key = irq_lock();

  for (int i = 0; i < USBD_MAX_NUM_INTERFACES; i++) {
    usb_iface_t *iface = &drv->ifaces[i];
    if (iface->class != NULL && iface->class->DeInit != NULL) {
      dev->pUserData = iface->state;
      iface->class->DeInit(dev, cfg_idx);
    }
  }

  dev->pUserData = NULL;

  irq_unlock(irq_key);

  return USBD_OK;
}

#define USB_WEBUSB_REQ_GET_URL 0x02
#define USB_WEBUSB_DESCRIPTOR_TYPE_URL 0x03
#define USB_WEBUSB_URL_SCHEME_HTTP 0
#define USB_WEBUSB_URL_SCHEME_HTTPS 1

static uint8_t usb_class_setup(USBD_HandleTypeDef *dev,
                               USBD_SetupReqTypedef *req) {
  usb_driver_t *drv = &g_usb_driver;

  if (((req->bmRequest & USB_REQ_TYPE_MASK) != USB_REQ_TYPE_CLASS) &&
      ((req->bmRequest & USB_REQ_TYPE_MASK) != USB_REQ_TYPE_STANDARD) &&
      ((req->bmRequest & USB_REQ_TYPE_MASK) != USB_REQ_TYPE_VENDOR)) {
    return USBD_OK;
  }

  if ((req->bmRequest & USB_REQ_TYPE_MASK) == USB_REQ_TYPE_VENDOR) {
    if ((req->bmRequest & USB_REQ_RECIPIENT_MASK) == USB_REQ_RECIPIENT_DEVICE) {
      if (sectrue == drv->usb21_enabled &&
          req->bRequest == USB_WEBUSB_VENDOR_CODE) {
        if (req->wIndex == USB_WEBUSB_REQ_GET_URL &&
            req->wValue == USB_WEBUSB_LANDING_PAGE) {
          static const char webusb_url[] = {
              3 + 15,                          // uint8_t bLength
              USB_WEBUSB_DESCRIPTOR_TYPE_URL,  // uint8_t bDescriptorType
              USB_WEBUSB_URL_SCHEME_HTTPS,     // uint8_t bScheme
              't',
              'r',
              'e',
              'z',
              'o',
              'r',
              '.',
              'i',
              'o',
              '/',
              's',
              't',
              'a',
              'r',
              't',  // char URL[]
          };
          wait_random();
          USBD_CtlSendData(dev, UNCONST(webusb_url),
                           MIN_8bits(req->wLength, sizeof(webusb_url)));
          return USBD_OK;
        } else {
          wait_random();
          USBD_CtlError(dev, req);
          return USBD_FAIL;
        }
      } else if (sectrue == drv->usb21_enabled &&
                 req->bRequest == USB_WINUSB_VENDOR_CODE) {
        if (req->wIndex ==
            USB_WINUSB_REQ_GET_COMPATIBLE_ID_FEATURE_DESCRIPTOR) {
#ifdef USE_USB_WINUSB_EXTRA_IFACE
          // clang-format off
          // WRITABLE, AND ONE SECTION LONGER, only in a build that has a second interface needing
          // WinUSB. The interface NUMBER cannot be a compile-time constant -- which of debug,
          // webauthn and vcp a build carries decides where anything after them lands -- so the
          // array has to be patched, and patching costs both flash for the initializer and RAM
          // for the copy. The bootloader is within a few hundred bytes of its flash budget and has
          // no such interface, so it keeps the const single-section array below.
          static uint8_t winusb_wcid[] = {
              // header
              0x40, 0x00, 0x00, 0x00,                    // dwLength
              0x00, 0x01,                                // bcdVersion
              0x04, 0x00,                                // wIndex
              0x02,                                      // bNumSections
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  // reserved
              // function: the wire interface, which every existing host expects here
              0x00,  // bInterfaceNumber
              0x01,  // reserved
              'W', 'I', 'N', 'U', 'S', 'B', 0x00, 0x00,  // compatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
              0x00,                                // subCompatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  // reserved
              // function: the extra interface. Trimmed off the reply until one registers, so this
              // build sends byte-for-byte what it sent before the section existed.
              0xFF,  // bInterfaceNumber - patched below
              0x01,  // reserved
              'W', 'I', 'N', 'U', 'S', 'B', 0x00, 0x00,  // compatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
              0x00,                                // subCompatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  // reserved
          };
          // clang-format on

          // Patched at reply time rather than at registration, the way the BOS landing page is, so
          // there is no ordering requirement between registering an interface and this array being
          // correct -- the driver state stays the single source of truth.
          uint8_t wcid_sections;
          if (sectrue == drv->winusb_extra_iface_set) {
            // bInterfaceNumber of the second section
            winusb_wcid[USB_WINUSB_WCID_HEADER_LEN +
                        USB_WINUSB_WCID_SECTION_LEN] = drv->winusb_extra_iface;
            wcid_sections = 2;
          } else {
            wcid_sections = 1;
          }
          const uint16_t wcid_len = USB_WINUSB_WCID_HEADER_LEN +
                                    wcid_sections * USB_WINUSB_WCID_SECTION_LEN;
          winusb_wcid[0] = wcid_len & 0xFF;  // dwLength
          winusb_wcid[1] = (wcid_len >> 8) & 0xFF;
          winusb_wcid[8] = wcid_sections;  // bNumSections
#else
          // clang-format off
          static const uint8_t winusb_wcid[] = {
              // header
              0x28, 0x00, 0x00, 0x00,                    // dwLength
              0x00, 0x01,                                // bcdVersion
              0x04, 0x00,                                // wIndex
              0x01,                                      // bNumSections
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  // reserved
              // functions
              0x00,  // bInterfaceNumber - only interface 0 needs WinUSB in this build
              0x01,  // reserved
              'W', 'I', 'N', 'U', 'S', 'B', 0x00, 0x00,  // compatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
              0x00,                                // subCompatibleId
              0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  // reserved
          };
          // clang-format on
          const uint16_t wcid_len = sizeof(winusb_wcid);
#endif
          wait_random();
          USBD_CtlSendData(dev, UNCONST(winusb_wcid),
                           MIN_8bits(req->wLength, wcid_len));
          return USBD_OK;
        } else {
          wait_random();
          USBD_CtlError(dev, req);
          return USBD_FAIL;
        }
      }
    }
    if ((req->bmRequest & USB_REQ_RECIPIENT_MASK) ==
        USB_REQ_RECIPIENT_INTERFACE) {
      if (sectrue == drv->usb21_enabled &&
          req->bRequest == USB_WINUSB_VENDOR_CODE) {
        // ANSWERED FOR EVERY INTERFACE WE ADVERTISE AS WINUSB, not just interface 0. Windows
        // asks per interface, so an interface named in the compatible-ID descriptor but refused
        // here binds winusb.sys and then has no DeviceInterfaceGUID for user space to open it by.
        // The GUID is deliberately the same for both: hosts locate the ward interface by its
        // descriptor identity (class/subclass/protocol FF/57/01), never by GUID, so a second one
        // would be a value nothing reads.
        const uint8_t req_iface = req->wValue & 0xFF;
#ifdef USE_USB_WINUSB_EXTRA_IFACE
        const bool winusb_iface =
            req_iface == 0 || (sectrue == drv->winusb_extra_iface_set &&
                               req_iface == drv->winusb_extra_iface);
#else
        const bool winusb_iface = req_iface == 0;
#endif
        if (req->wIndex ==
                USB_WINUSB_REQ_GET_EXTENDED_PROPERTIES_OS_FEATURE_DESCRIPTOR &&
            winusb_iface) {
          // clang-format off
          static const uint8_t winusb_guid[] = {
              // header
              0x92, 0x00, 0x00, 0x00,  // dwLength
              0x00, 0x01,              // bcdVersion
              0x05, 0x00,              // wIndex
              0x01, 0x00,              // wNumFeatures
              // features
              0x88, 0x00, 0x00, 0x00,  // dwLength
              0x07, 0x00, 0x00, 0x00,  // dwPropertyDataType
              0x2A, 0x00,              // wNameLength
              'D', 0x00, 'e', 0x00, 'v', 0x00, 'i', 0x00, 'c', 0x00, 'e', 0x00,
              'I', 0x00, 'n', 0x00, 't', 0x00, 'e', 0x00, 'r', 0x00, 'f', 0x00,
              'a', 0x00, 'c', 0x00, 'e', 0x00, 'G', 0x00, 'U', 0x00, 'I', 0x00,
              'D', 0x00, 's', 0x00, 0x00, 0x00,  // .name
              0x50, 0x00, 0x00, 0x00,            // dwPropertyDataLength
              '{', 0x00, 'c', 0x00, '6', 0x00, 'c', 0x00, '3', 0x00, '7', 0x00,
              '4', 0x00, 'a', 0x00, '6', 0x00, '-', 0x00, '2', 0x00, '2', 0x00,
              '8', 0x00, '5', 0x00, '-', 0x00, '4', 0x00, 'c', 0x00, 'b', 0x00,
              '8', 0x00, '-', 0x00, 'a', 0x00, 'b', 0x00, '4', 0x00, '3', 0x00,
              '-', 0x00, '1', 0x00, '7', 0x00, '6', 0x00, '4', 0x00, '7', 0x00,
              'c', 0x00, 'e', 0x00, 'a', 0x00, '5', 0x00, '0', 0x00, '3', 0x00,
              'd', 0x00, '}', 0x00, 0x00, 0x00, 0x00, 0x00,  // propertyData
          };
          // clang-format on
          wait_random();
          USBD_CtlSendData(dev, UNCONST(winusb_guid),
                           MIN_8bits(req->wLength, sizeof(winusb_guid)));
          return USBD_OK;
        } else {
          wait_random();
          USBD_CtlError(dev, req);
          return USBD_FAIL;
        }
      }
    }
  } else if ((req->bmRequest & USB_REQ_RECIPIENT_MASK) ==
             USB_REQ_RECIPIENT_INTERFACE) {
    if (req->wIndex >= USBD_MAX_NUM_INTERFACES) {
      wait_random();
      USBD_CtlError(dev, req);
      return USBD_FAIL;
    }

    usb_iface_t *iface = &drv->ifaces[req->wIndex];
    if (iface->class != NULL && iface->class->Setup != NULL) {
      dev->pUserData = iface->state;
      iface->class->Setup(dev, req);
      dev->pUserData = NULL;
    } else {
      wait_random();
      USBD_CtlError(dev, req);
      return USBD_FAIL;
    }
  }
  return USBD_OK;
}

static uint8_t usb_class_data_in(USBD_HandleTypeDef *dev, uint8_t ep_num) {
  usb_driver_t *drv = &g_usb_driver;

#ifdef RDI
  random_delays_refresh_rdi();
#endif

  for (int i = 0; i < USBD_MAX_NUM_INTERFACES; i++) {
    usb_iface_t *iface = &drv->ifaces[i];
    if (iface->class != NULL && iface->class->DataIn != NULL) {
      dev->pUserData = iface->state;
      iface->class->DataIn(dev, ep_num);
    }
  }

  dev->pUserData = NULL;

  return USBD_OK;
}

static uint8_t usb_class_data_out(USBD_HandleTypeDef *dev, uint8_t ep_num) {
  usb_driver_t *drv = &g_usb_driver;

#ifdef RDI
  random_delays_refresh_rdi();
#endif

  for (int i = 0; i < USBD_MAX_NUM_INTERFACES; i++) {
    usb_iface_t *iface = &drv->ifaces[i];
    if (iface->class != NULL && iface->class->DataOut != NULL) {
      dev->pUserData = iface->state;
      iface->class->DataOut(dev, ep_num);
    }
  }

  dev->pUserData = NULL;

  return USBD_OK;
}

static uint8_t usb_class_sof(USBD_HandleTypeDef *dev) {
  usb_driver_t *drv = &g_usb_driver;

  drv->ready_time = hal_ticks_ms();

  for (int i = 0; i < USBD_MAX_NUM_INTERFACES; i++) {
    usb_iface_t *iface = &drv->ifaces[i];
    if (iface->class != NULL && iface->class->SOF != NULL) {
      dev->pUserData = iface->state;
      iface->class->SOF(dev);
    }
  }

  dev->pUserData = NULL;

  return USBD_OK;
}

static uint8_t *usb_class_get_cfg_desc(uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  *length = drv->config_desc->wTotalLength;
  return drv->desc_buffer;
}

static uint8_t *usb_class_get_usrstr_desc(USBD_HandleTypeDef *dev,
                                          uint8_t index, uint16_t *length) {
  usb_driver_t *drv = &g_usb_driver;

  if (sectrue == drv->usb21_enabled && index == USB_WINUSB_EXTRA_STRING_INDEX) {
    static const uint8_t winusb_string_descriptor[] = {
        0x12,                    // bLength
        USB_DESC_TYPE_STRING,    // bDescriptorType
        USB_WINUSB_EXTRA_STRING  // wData
    };
    *length = sizeof(winusb_string_descriptor);
    return UNCONST(winusb_string_descriptor);
  } else {
    *length = 0;
    return NULL;
  }
}

static const USBD_ClassTypeDef usb_class = {
    .Init = usb_class_init,
    .DeInit = usb_class_deinit,
    .Setup = usb_class_setup,
    .EP0_TxSent = NULL,
    .EP0_RxReady = NULL,
    .DataIn = usb_class_data_in,
    .DataOut = usb_class_data_out,
    .SOF = usb_class_sof,
    .IsoINIncomplete = NULL,
    .IsoOUTIncomplete = NULL,
    .GetHSConfigDescriptor = usb_class_get_cfg_desc,
    .GetFSConfigDescriptor = usb_class_get_cfg_desc,
    .GetOtherSpeedConfigDescriptor = usb_class_get_cfg_desc,
    .GetDeviceQualifierDescriptor = NULL,
    .GetUsrStrDescriptor = usb_class_get_usrstr_desc,
};

static void on_task_created(void *context, systask_id_t task_id) {
  usb_driver_t *drv = (usb_driver_t *)context;
  usb_driver_tls_t *tls = &drv->tls[task_id];
  memset(tls, 0, sizeof(usb_driver_tls_t));
}

static void on_event_poll(void *context, bool read_awaited,
                          bool write_awaited) {
  UNUSED(context);
  UNUSED(write_awaited);

  if (read_awaited) {
    usb_state_t new_state;
    usb_get_state(&new_state);
    syshandle_signal_read_ready(SYSHANDLE_USB, &new_state);
  }
}

static bool on_check_read_ready(void *context, systask_id_t task_id,
                                void *param) {
  usb_driver_t *drv = (usb_driver_t *)context;
  usb_driver_tls_t *tls = &drv->tls[task_id];

  usb_state_t *new_state = (usb_state_t *)param;
  return (new_state->configured != tls->state.configured);
}

static const syshandle_vmt_t g_usb_handle_vmt = {
    .task_created = on_task_created,
    .task_killed = NULL,
    .check_read_ready = on_check_read_ready,
    .check_write_ready = NULL,
    .poll = on_event_poll,
};

#endif  // KERNEL_MODE
