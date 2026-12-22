"""Stamp shortcuts with the app's ID (System.AppUserModel.ID), used by register.ps1.

The running app tells Windows it is "YTDownloader.App". When the Start menu shortcut carries the
same ID, the taskbar takes its icon from the shortcut's .ico at exactly the size it needs (sharp at
any display scaling) instead of shrinking the window's icon, and pinning to the taskbar works.

Usage: python set_app_id.py <shortcut.lnk> [more.lnk ...]
"""

import ctypes
import sys
import uuid
from ctypes import wintypes

APP_ID = "YTDownloader.App"  # must match SetCurrentProcessExplicitAppUserModelID in the app


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        ctypes.memmove(ctypes.byref(self), uuid.UUID(text).bytes_le, 16)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("value", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


IID_IPropertyStore = GUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
PKEY_AppUserModel_ID = PROPERTYKEY(GUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)
GPS_READWRITE = 2
VT_LPWSTR = 31


def _method(obj, index, *argtypes):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtable[index])


def set_app_id(path, app_id=APP_ID):
    ole32, shell32 = ctypes.windll.ole32, ctypes.windll.shell32
    ole32.CoInitialize(None)
    store = ctypes.c_void_p()
    shell32.SHGetPropertyStoreFromParsingName.argtypes = [
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHGetPropertyStoreFromParsingName.restype = ctypes.HRESULT
    shell32.SHGetPropertyStoreFromParsingName(path, None, GPS_READWRITE, ctypes.byref(IID_IPropertyStore),
                                              ctypes.byref(store))
    text = ctypes.create_unicode_buffer(app_id)
    value = PROPVARIANT(vt=VT_LPWSTR, value=ctypes.cast(text, ctypes.c_void_p).value)
    try:
        # IPropertyStore vtable: 0-2 IUnknown, 3 GetCount, 4 GetAt, 5 GetValue, 6 SetValue, 7 Commit
        _method(store, 6, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(PKEY_AppUserModel_ID), ctypes.byref(value))
        _method(store, 7)(store)
    finally:
        _method(store, 2)(store)  # Release


def get_app_id(path):
    ole32, shell32 = ctypes.windll.ole32, ctypes.windll.shell32
    ole32.CoInitialize(None)
    store = ctypes.c_void_p()
    shell32.SHGetPropertyStoreFromParsingName(path, None, 0, ctypes.byref(IID_IPropertyStore), ctypes.byref(store))
    value = PROPVARIANT()
    try:
        _method(store, 5, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(PKEY_AppUserModel_ID), ctypes.byref(value))
        return ctypes.wstring_at(value.value) if value.vt == VT_LPWSTR and value.value else None
    finally:
        _method(store, 2)(store)


if __name__ == "__main__":
    for lnk in sys.argv[1:]:
        set_app_id(lnk)
        print(f"{lnk}: {get_app_id(lnk)}")
