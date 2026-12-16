"""Prints the index of Mesa's software (llvmpipe) EGL device, for RAX_RENDER=cpu (launch.sh): run on RAX's simulator
Python with Mesa as the only EGL vendor (__EGL_VENDOR_LIBRARY_FILENAMES), MUJOCO_EGL_DEVICE_ID then selects it."""
import ctypes

EGL_EXTENSIONS = 0x3055

egl = ctypes.CDLL("libEGL.so.1")
egl.eglGetProcAddress.argtypes = [ctypes.c_char_p]
egl.eglGetProcAddress.restype = ctypes.c_void_p
query_devices = ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                 ctypes.POINTER(ctypes.c_int))(egl.eglGetProcAddress(b"eglQueryDevicesEXT"))
query_string = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int)(
    egl.eglGetProcAddress(b"eglQueryDeviceStringEXT"))
count = ctypes.c_int()
query_devices(0, None, ctypes.byref(count))
devices = (ctypes.c_void_p * count.value)()
query_devices(count.value, devices, ctypes.byref(count))
for index in range(count.value):
    if b"EGL_MESA_device_software" in (query_string(devices[index], EGL_EXTENSIONS) or b""):
        print(index)
        break
else:
    raise SystemExit("no Mesa software EGL device")
